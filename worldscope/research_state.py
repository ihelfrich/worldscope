"""The research desk's persistent state, and the rules it must obey.

Everything the service believes and is still working out lives in plain files
under ``research/`` so the composing routine can read them, git shows how they
changed, and a pull request that edits them can be checked mechanically:

    research/questions.json          open questions with competing hypotheses
    research/forecasts.jsonl         dated, falsifiable calls and how they resolved
    research/assessments/<id>.md     standing judgment per theater, with a change log
    research/notes/<question>/<date>.md   what was found on a given day
    research/lessons.md              what earlier calls got wrong

This module is standard library only and has no package-relative imports:
the pull-request lander loads it by path from a sparse checkout.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "research"
SCHEMA = 1
QUESTION_STATUSES = ("open", "active", "answered", "retired")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,60}$")
MAX_QUESTIONS = 200
MAX_OPEN_QUESTIONS = 40
MAX_HYPOTHESES = 6
MIN_PROBABILITY, MAX_PROBABILITY = 0.01, 0.99
MAX_FORECAST_HORIZON_DAYS = 400

QUESTIONS_PATH = "research/questions.json"
FORECASTS_PATH = "research/forecasts.jsonl"
LESSONS_PATH = "research/lessons.md"
NOTE_RE = re.compile(r"^research/notes/([a-z0-9][a-z0-9-]{2,60})/(\d{4}-\d{2}-\d{2})\.md$")
ASSESSMENT_RE = re.compile(r"^research/assessments/([a-z0-9_]{2,40})\.md$")
CHANGE_LOG_HEADING = "## Change log"


def _is_date(value) -> bool:
    try:
        date.fromisoformat(str(value))
        return True
    except ValueError:
        return False


def _text(value, low: int, high: int) -> bool:
    return isinstance(value, str) and low <= len(value.strip()) <= high


# --------------------------------------------------------------------------- #
# Questions
# --------------------------------------------------------------------------- #

def validate_questions(data, *, theaters: set[str] | None = None) -> list[str]:
    """Problems with a parsed questions.json; empty when it is valid."""
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
        return ["questions.json must be an object with a 'questions' list"]
    questions = data["questions"]
    problems: list[str] = []
    if len(questions) > MAX_QUESTIONS:
        problems.append(f"{len(questions)} questions (limit {MAX_QUESTIONS})")
    seen: set[str] = set()
    live = 0
    for i, q in enumerate(questions):
        where = f"question {i}"
        if not isinstance(q, dict):
            problems.append(f"{where}: not an object")
            continue
        qid = q.get("id")
        if not isinstance(qid, str) or not ID_RE.match(qid):
            problems.append(f"{where}: id must match {ID_RE.pattern}")
            continue
        where = f"question {qid}"
        if qid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(qid)
        if not _text(q.get("question"), 15, 400) or not q["question"].strip().endswith("?"):
            problems.append(f"{where}: 'question' must be a 15-400 character question ending in '?'")
        status = q.get("status")
        if status not in QUESTION_STATUSES:
            problems.append(f"{where}: status must be one of {', '.join(QUESTION_STATUSES)}")
        if status in ("open", "active"):
            live += 1
        theater = q.get("theater")
        if theaters is not None and theater not in theaters and theater != "global":
            problems.append(f"{where}: unknown theater {theater!r}")
        for field in ("opened", "updated"):
            if not _is_date(q.get(field)):
                problems.append(f"{where}: '{field}' must be a date")
        if _is_date(q.get("opened")) and _is_date(q.get("updated")) and q["updated"] < q["opened"]:
            problems.append(f"{where}: updated before opened")
        if q.get("next_check") is not None and not _is_date(q.get("next_check")):
            problems.append(f"{where}: 'next_check' must be a date or null")
        if status in ("open", "active") and q.get("next_check") is None:
            problems.append(f"{where}: a live question needs a next_check date")
        if status == "answered" and not _text(q.get("answer"), 20, 2000):
            problems.append(f"{where}: an answered question needs an 'answer'")
        hyps = q.get("hypotheses")
        if not isinstance(hyps, list) or not (2 <= len(hyps) <= MAX_HYPOTHESES):
            problems.append(f"{where}: needs 2-{MAX_HYPOTHESES} competing hypotheses")
            continue
        total = 0.0
        for h in hyps:
            if (not isinstance(h, dict) or not _text(h.get("statement"), 10, 400)
                    or not isinstance(h.get("probability"), (int, float))
                    or isinstance(h.get("probability"), bool)
                    or not (0.0 <= h["probability"] <= 1.0)):
                problems.append(f"{where}: each hypothesis needs a statement and a probability 0-1")
                break
            total += float(h["probability"])
        else:
            if total > 1.0 + 1e-6:
                problems.append(f"{where}: hypothesis probabilities sum to {total:.2f} (over 1)")
    if live > MAX_OPEN_QUESTIONS:
        problems.append(f"{live} live questions (limit {MAX_OPEN_QUESTIONS}); retire some")
    return problems


# --------------------------------------------------------------------------- #
# Forecasts
# --------------------------------------------------------------------------- #

def parse_forecasts(text: str) -> tuple[list[dict], list[str]]:
    forecasts, problems = [], []
    for n, line in enumerate((text or "").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            problems.append(f"forecasts line {n}: not JSON")
            continue
        if not isinstance(row, dict):
            problems.append(f"forecasts line {n}: not an object")
            continue
        forecasts.append(row)
    return forecasts, problems


def validate_forecasts(forecasts: list[dict], *, question_ids: set[str] | None = None) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for f in forecasts:
        fid = f.get("id")
        if not isinstance(fid, str) or not ID_RE.match(fid):
            problems.append(f"forecast id must match {ID_RE.pattern}: {fid!r}")
            continue
        where = f"forecast {fid}"
        if fid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(fid)
        if not _text(f.get("statement"), 20, 400):
            problems.append(f"{where}: 'statement' must be 20-400 characters")
        if not _text(f.get("resolution_criteria"), 20, 600):
            problems.append(f"{where}: needs 'resolution_criteria' saying what would settle it")
        p = f.get("probability")
        if (not isinstance(p, (int, float)) or isinstance(p, bool)
                or not (MIN_PROBABILITY <= p <= MAX_PROBABILITY)):
            problems.append(f"{where}: probability must be {MIN_PROBABILITY}-{MAX_PROBABILITY}")
        if not _is_date(f.get("made")) or not _is_date(f.get("resolve_by")):
            problems.append(f"{where}: 'made' and 'resolve_by' must be dates")
        else:
            horizon = (date.fromisoformat(f["resolve_by"]) - date.fromisoformat(f["made"])).days
            if not (1 <= horizon <= MAX_FORECAST_HORIZON_DAYS):
                problems.append(f"{where}: resolve_by must be 1-{MAX_FORECAST_HORIZON_DAYS} days after made")
        qid = f.get("question_id")
        if qid is not None and question_ids is not None and qid not in question_ids:
            problems.append(f"{where}: unknown question_id {qid!r}")
        res = f.get("resolution")
        if res is not None:
            if (not isinstance(res, dict) or not isinstance(res.get("outcome"), bool)
                    or not _is_date(res.get("resolved_on")) or not _text(res.get("basis"), 20, 800)):
                problems.append(f"{where}: resolution needs outcome (true/false), resolved_on and basis")
            elif _is_date(f.get("made")) and res["resolved_on"] < f["made"]:
                problems.append(f"{where}: resolved before it was made")
    return problems


FROZEN_FIELDS = ("statement", "probability", "made", "resolve_by", "resolution_criteria",
                 "question_id")


def check_forecast_history(old: list[dict], new: list[dict]) -> list[str]:
    """A forecast, once made, is a record: it may be resolved, never rewritten.

    Without this a model could quietly edit a probability after the fact and
    the track record would mean nothing.
    """
    problems: list[str] = []
    new_by_id = {f.get("id"): f for f in new}
    for before in old:
        fid = before.get("id")
        after = new_by_id.get(fid)
        if after is None:
            problems.append(f"forecast {fid}: removed")
            continue
        for field in FROZEN_FIELDS:
            if before.get(field) != after.get(field):
                problems.append(f"forecast {fid}: '{field}' changed after it was made")
        if before.get("resolution") is not None and before.get("resolution") != after.get("resolution"):
            problems.append(f"forecast {fid}: resolution changed after it was recorded")
    return problems


# --------------------------------------------------------------------------- #
# Markdown files
# --------------------------------------------------------------------------- #

def validate_assessment(text: str) -> list[str]:
    problems = []
    if not text.lstrip().startswith("# "):
        problems.append("assessment must open with a '# ' title")
    if CHANGE_LOG_HEADING not in text:
        problems.append(f"assessment must keep a '{CHANGE_LOG_HEADING}' section")
    if len(text) > 40_000:
        problems.append("assessment is over 40,000 characters; condense it")
    return problems


def check_change_log_grew(old: str, new: str) -> list[str]:
    """Editing a standing judgment without logging why defeats the point."""
    def log(text: str) -> str:
        return text.split(CHANGE_LOG_HEADING, 1)[1] if CHANGE_LOG_HEADING in text else ""
    def body(text: str) -> str:
        return text.split(CHANGE_LOG_HEADING, 1)[0]
    if body(old).strip() != body(new).strip() and len(log(new).strip()) <= len(log(old).strip()):
        return ["assessment changed without a new change-log entry"]
    if log(old).strip() and log(old).strip() not in log(new):
        return ["earlier change-log entries were edited or removed"]
    return []


# --------------------------------------------------------------------------- #
# Loading (for the pipeline; the lander parses API content itself)
# --------------------------------------------------------------------------- #

def load_questions(root: Path | None = None) -> list[dict]:
    path = (root or ROOT) / "questions.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [q for q in data.get("questions", []) if isinstance(q, dict)] if isinstance(data, dict) else []


def load_forecasts(root: Path | None = None) -> list[dict]:
    path = (root or ROOT) / "forecasts.jsonl"
    try:
        return parse_forecasts(path.read_text(encoding="utf-8"))[0]
    except OSError:
        return []
