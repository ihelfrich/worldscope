#!/usr/bin/env python3
"""Decide what to do with a routine pull request that carries a brief.

The claude.ai desk-officer routine can only push a ``claude/*`` branch, so its
briefs arrived as pull requests that nobody merged (58 were open by
2026-11-11). auto-merge-briefs.yml runs this on each such pull request and
acts on the verdict:

  merge   every file is newly added and belongs to exactly one daily brief
          (briefings/<date>.md plus its PNGs and events GeoJSON) or one weekly
          brief (weekly_briefings/<week>.md plus PNGs), and the Markdown looks
          like a real brief
          It may also carry research-desk state (research/**), which is
          checked against the rules in worldscope/research_state.py: forecasts
          are never rewritten, assessments log their changes. A pull request
          with only valid research state merges too.
  close   the pull request only records SOURCE_NOT_READY
  ignore  anything else; a person decides

This file is run from the base branch. It never executes anything from the
pull request: file names and contents are read through the API as data.
Standard library only.
"""
from __future__ import annotations

import argparse
import base64
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import sys
from urllib import error, parse, request

DAILY_MD = re.compile(r"^briefings/(\d{4}-\d{2}-\d{2})\.md$")
DAILY_ASSET = re.compile(r"^briefings/(\d{4}-\d{2}-\d{2})-[a-z0-9_]{1,60}\.(png|geojson)$")
WEEKLY_MD = re.compile(r"^weekly_briefings/(\d{4}-W\d{2})\.md$")
WEEKLY_ASSET = re.compile(r"^weekly_briefings/(\d{4}-W\d{2})-[a-z0-9_]{1,60}\.png$")
NOT_READY = re.compile(r"^status/source_not_ready_\d{4}-\d{2}-\d{2}\.txt$")

RESEARCH_PREFIX = "research/"
MAX_RESEARCH_FILES = 20
MAX_RESEARCH_BYTES = 400_000


def _research_rules():
    """worldscope/research_state.py, loaded by path (standard library only)."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "worldscope", "research_state.py")
    spec = importlib.util.spec_from_file_location("research_state", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_research(files: list[dict], head: dict[str, str], base: dict[str, str]) -> list[str]:
    """Problems with the research/** files of a pull request; empty when valid.

    ``head`` and ``base`` map path to text on the pull request and on the base
    branch (absent from ``base`` when the file is new).
    """
    rules = _research_rules()
    problems: list[str] = []
    if len(files) > MAX_RESEARCH_FILES:
        return [f"{len(files)} research files (limit {MAX_RESEARCH_FILES})"]
    question_ids = None
    for f in files:
        name, status = str(f.get("filename", "")), f.get("status")
        text = head.get(name)
        if status not in ("added", "modified"):
            problems.append(f"{name}: research files may be added or modified, not {status}")
            continue
        if text is None:
            problems.append(f"{name}: content unavailable")
            continue
        if len(text.encode("utf-8")) > MAX_RESEARCH_BYTES:
            problems.append(f"{name}: implausibly large")
            continue
        if name == rules.QUESTIONS_PATH:
            try:
                data = json.loads(text)
            except ValueError:
                problems.append(f"{name}: not JSON")
                continue
            found = rules.validate_questions(data)
            problems += found
            if not found:
                question_ids = {q["id"] for q in data["questions"]}
        elif name == rules.FORECASTS_PATH:
            new, bad = rules.parse_forecasts(text)
            old, _ = rules.parse_forecasts(base.get(name, ""))
            problems += bad + rules.validate_forecasts(new) + rules.check_forecast_history(old, new)
        elif rules.ASSESSMENT_RE.match(name):
            problems += [f"{name}: {p}" for p in rules.validate_assessment(text)]
            if name in base:
                problems += [f"{name}: {p}" for p in rules.check_change_log_grew(base[name], text)]
        elif rules.NOTE_RE.match(name):
            if status != "added":
                problems.append(f"{name}: a dated note is a record and cannot be edited")
            elif len(text.split()) < 40:
                problems.append(f"{name}: note is too short to be a finding")
        elif name == rules.LESSONS_PATH:
            if name in base and base[name].strip() and not text.startswith(base[name].rstrip()[:200]):
                problems.append(f"{name}: earlier lessons were rewritten")
        else:
            problems.append(f"{name}: not a research file the desk may write")
    # Forecasts may point only at questions that exist in this same change.
    if question_ids is not None and rules.FORECASTS_PATH in head:
        new, _ = rules.parse_forecasts(head[rules.FORECASTS_PATH])
        problems += [p for p in rules.validate_forecasts(new, question_ids=question_ids)
                     if "unknown question_id" in p]
    return problems


MAX_FILES = 24
MAX_MD_BYTES = 600_000
DAILY_MIN_WORDS = 2500
# The editorial spec requires an inline primary-source link on every major
# claim. Routine briefs with no links at all have arrived (2026-11-16,
# 2026-11-20); an unsourced brief waits for a person.
DAILY_MIN_LINKS = 10
LINK = re.compile(r"\]\(https?://")
WEEKLY_MIN_WORDS = 800
MAX_AGE_DAYS = 2


def _titled(text: str, phrase: str) -> bool:
    """A level-one heading naming the product within the first lines.

    Lenient on purpose: routine briefs have opened with a DATA NOTE
    blockquote before the title, and have capitalised it both ways.
    """
    for line in text.splitlines()[:20]:
        if line.startswith("# ") and phrase in line.lower():
            return True
    return False


def classify(files: list[dict], markdown: str | None, today: date, *,
             research_head: dict[str, str] | None = None,
             research_base: dict[str, str] | None = None) -> tuple[str, str]:
    """Return (verdict, reason) for the changed files of one pull request."""
    if not files:
        return "ignore", "no files"
    research = [f for f in files if str(f.get("filename", "")).startswith(RESEARCH_PREFIX)]
    if research:
        problems = check_research(research, research_head or {}, research_base or {})
        if problems:
            return "ignore", "research state: " + "; ".join(problems[:4])
        files = [f for f in files if f not in research]
        if not files:
            return "merge", f"research update: {len(research)} files"
    names = [str(f.get("filename", "")) for f in files]
    if any(f.get("status") != "added" for f in files):
        return "ignore", "changes or removes existing files"
    if all(NOT_READY.match(n) for n in names):
        return "close", "only records SOURCE_NOT_READY"
    if len(names) > MAX_FILES:
        return "ignore", f"{len(names)} files (limit {MAX_FILES})"

    daily = [m.group(1) for n in names if (m := DAILY_MD.match(n))]
    weekly = [m.group(1) for n in names if (m := WEEKLY_MD.match(n))]
    if len(daily) + len(weekly) != 1:
        return "ignore", "does not carry exactly one brief"

    if daily:
        stamp = daily[0]
        for n in names:
            m = DAILY_MD.match(n) or DAILY_ASSET.match(n)
            if not m or m.group(1) != stamp:
                return "ignore", f"unexpected file for a daily brief: {n}"
        try:
            day = date.fromisoformat(stamp)
        except ValueError:
            return "ignore", f"invalid date {stamp}"
        if not (today - timedelta(days=MAX_AGE_DAYS) <= day <= today + timedelta(days=1)):
            return "ignore", f"brief date {stamp} is not current"
        phrase, floor, min_links = "morning brief", DAILY_MIN_WORDS, DAILY_MIN_LINKS
    else:
        stamp = weekly[0]
        for n in names:
            m = WEEKLY_MD.match(n) or WEEKLY_ASSET.match(n)
            if not m or m.group(1) != stamp:
                return "ignore", f"unexpected file for a weekly brief: {n}"
        year, week = int(stamp[:4]), int(stamp[6:])
        current = today.isocalendar()
        previous = (today - timedelta(days=7)).isocalendar()
        if (year, week) not in {(current[0], current[1]), (previous[0], previous[1])}:
            return "ignore", f"brief week {stamp} is not current"
        phrase, floor, min_links = "weekly brief", WEEKLY_MIN_WORDS, 0

    if markdown is None:
        return "ignore", "brief text unavailable"
    if len(markdown.encode("utf-8")) > MAX_MD_BYTES:
        return "ignore", "brief is implausibly large"
    words = len(markdown.split())
    if words < floor:
        return "ignore", f"brief too short ({words} words, floor {floor})"
    if not _titled(markdown, phrase):
        return "ignore", f"no '# ... {phrase}' title"
    links = len(LINK.findall(markdown))
    if links < min_links:
        return "ignore", f"only {links} source links (floor {min_links})"
    return "merge", f"{stamp}: {words} words, {len(names)} files"


def _api(path: str, token: str):
    req = request.Request(
        "https://api.github.com" + path,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "worldscope-brief-pr"})
    with request.urlopen(req, timeout=30) as response:
        return json.loads(response.read())


def _content(repo: str, path: str, ref: str, token: str) -> str | None:
    """Text of a file at a commit, or None when it cannot be read."""
    try:
        blob = _api(f"/repos/{repo}/contents/{parse.quote(path)}?ref={parse.quote(ref)}", token)
    except error.URLError:
        return None
    if isinstance(blob, dict) and blob.get("encoding") == "base64" and blob.get("content") is not None:
        return base64.b64decode(blob["content"]).decode("utf-8", "replace")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--pr", type=int, required=True)
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        print("::error::GH_TOKEN and a valid --repo are required")
        return 1
    try:
        pull = _api(f"/repos/{args.repo}/pulls/{args.pr}", token)
        files = _api(f"/repos/{args.repo}/pulls/{args.pr}/files?per_page=100", token)
        markdown = None
        brief = [f["filename"] for f in files
                 if DAILY_MD.match(f["filename"]) or WEEKLY_MD.match(f["filename"])]
        if len(brief) == 1 and len(files) < 100:
            head = pull["head"]["sha"]
            blob = _api(f"/repos/{args.repo}/contents/{parse.quote(brief[0])}"
                        f"?ref={parse.quote(head)}", token)
            if blob.get("encoding") == "base64" and blob.get("content"):
                markdown = base64.b64decode(blob["content"]).decode("utf-8", "replace")
        if len(files) >= 100:
            verdict, reason = "ignore", "100 or more files"
        else:
            head_sha, base_sha = pull["head"]["sha"], pull["base"]["sha"]
            research_head: dict[str, str] = {}
            research_base: dict[str, str] = {}
            research = [f for f in files if f["filename"].startswith(RESEARCH_PREFIX)]
            for f in research[:MAX_RESEARCH_FILES]:
                text = _content(args.repo, f["filename"], head_sha, token)
                if text is not None:
                    research_head[f["filename"]] = text
                if f.get("status") == "modified":
                    before = _content(args.repo, f["filename"], base_sha, token)
                    if before is not None:
                        research_base[f["filename"]] = before
            verdict, reason = classify(files, markdown,
                                       datetime.now(timezone.utc).date(),
                                       research_head=research_head,
                                       research_base=research_base)
    except (error.URLError, KeyError, ValueError, TypeError) as exc:
        print(f"::error::could not inspect pull request: {exc}")
        return 1
    print(f"verdict={verdict}")
    print(f"reason={reason}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"verdict={verdict}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
