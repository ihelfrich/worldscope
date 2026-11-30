"""Decide what the research desk should look at today.

Deterministic: no model, no network. It reads what the pipeline already
computed and the desk's own open commitments, and writes a ranked list of
candidates to ``research/candidates/<date>.json``. The routine reads that
list, chooses a few, investigates and updates ``research/``.

Order of priority, and why:

1. forecasts past their date        a call the desk made and has not settled
2. questions due for a check        commitments the desk set for itself
3. theaters far above their norm    measured against the place's own 28 days
4. contradicted claims              sources disagree; someone is wrong
5. new threads with wide coverage   a story that did not exist yesterday
6. threads still widening           day N and bigger than ever
7. surges in the radar              vocabulary far above its baseline
8. claims flagged for follow-up     the claim engine sets this flag and nothing
                                    read it; it is noisy, so it ranks last and
                                    needs two sections
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from typing import Optional

from . import research_grading, research_state, threads as threads_module
from . import theaters as theaters_module

REPO = Path(__file__).resolve().parent.parent
LAKE_DB = REPO / "lake" / "db" / "worldscope.sqlite"
LAKE_META = REPO / "lake" / "sections" / "_meta"
MAX_CANDIDATES = 30
KEEP_FILES = 21
NEW_THREAD_MIN_OUTLETS = 3
BUILDING_MIN_DAYS = 3
RADAR_MIN_Z = 4.0
PER_KIND = {"new_thread": 6, "building_thread": 5, "radar_surge": 4,
            "contradicted_claim": 4, "followup_claim": 4}


def _theater_for_text(text: str) -> str:
    hits = theaters_module.for_text(text or "")
    return hits[0].id if hits else "global"


def _candidate(kind: str, priority: int, title: str, prompt: str, *, theater: str = "global",
               ref: Optional[str] = None, evidence: Optional[list[dict]] = None,
               detail: Optional[str] = None) -> dict:
    return {"kind": kind, "priority": priority, "title": title[:200], "prompt": prompt,
            "theater": theater, "ref": ref, "detail": detail,
            "evidence": [e for e in (evidence or []) if e.get("url")][:5]}


def from_forecasts(forecasts: list[dict], today: date) -> list[dict]:
    return [_candidate(
        "forecast_due", 1, f["statement"],
        f"Resolve forecast {f['id']} (made {f.get('made')} at {f.get('probability')}, due "
        f"{f.get('resolve_by')}). Criteria: {f.get('resolution_criteria')}. Record the "
        "outcome with its basis, then say in lessons.md what the miss or hit teaches.",
        ref=f["id"], theater=_theater_for_text(f.get("statement", "")))
        for f in research_grading.due(forecasts, today)]


def from_questions(questions: list[dict], today: date) -> list[dict]:
    out = []
    for q in questions:
        if q.get("status") not in ("open", "active"):
            continue
        if str(q.get("next_check") or "9999") > today.isoformat():
            continue
        leading = max(q.get("hypotheses") or [{}], key=lambda h: h.get("probability", 0))
        out.append(_candidate(
            "question_due", 2, q.get("question", ""),
            f"Revisit question {q['id']} (last updated {q.get('updated')}). Leading hypothesis "
            f"at {leading.get('probability')}: {leading.get('statement')}. What has changed "
            "since? Move the probabilities, or say why they stand.",
            ref=q["id"], theater=q.get("theater") or "global"))
    return out


def from_theaters(summary: Optional[dict]) -> list[dict]:
    out = []
    for theater in (summary or {}).get("theaters", []):
        for flag in theater.get("flags") or []:
            out.append(_candidate(
                "theater_anomaly", 3, f"{theater['name']}: {flag}",
                f"{theater['name']} is well above its own 28-day norm: {flag}. Is this a "
                "real change on the ground, a reporting artefact, or seasonal? Check the "
                "incidents and local reporting on the theater page before judging.",
                theater=theater["id"], ref=theater["id"]))
    return out


def from_claims(today: date, db: Optional[Path] = None) -> list[dict]:
    db = db or LAKE_DB
    if not Path(db).exists():
        return []
    out = []
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = conn.execute(
            "SELECT id, claim_text, status, requires_followup, n_sources, n_sections "
            "FROM claims WHERE substr(last_seen, 1, 10) = ? "
            "AND (status = 'contradicted' OR (requires_followup = 1 AND n_sections >= 2)) "
            "ORDER BY n_sections DESC, n_sources DESC", (today.isoformat(),)).fetchall()
        conn.close()
    except sqlite3.Error:
        return []
    counts = {"contradicted_claim": 0, "followup_claim": 0}
    for cid, text, status, _flag, n_sources, n_sections in rows:
        kind = "contradicted_claim" if status == "contradicted" else "followup_claim"
        if counts[kind] >= PER_KIND[kind]:
            continue
        counts[kind] += 1
        if kind == "contradicted_claim":
            prompt = (f"Sources contradict each other on: {text}. Find the primary source, "
                      "establish which account holds, and say what the wrong one got wrong.")
        else:
            prompt = (f"The claim engine flagged this for follow-up ({n_sources} sources, "
                      f"{n_sections} sections): {text}. Confirm or refute it from a primary source.")
        theater = _theater_for_text(text or "")
        # "Contradicted" is a denial-word match and fires on celebrity deaths
        # and sport; it is only worth the desk's time inside a theater.
        if theater == "global":
            counts[kind] -= 1
            continue
        out.append(_candidate(kind, 4 if kind == "contradicted_claim" else 9, text or "",
                              prompt, theater=theater, ref=cid))
    return out


def from_threads(registry: dict, today: date, covered: set[str]) -> list[dict]:
    day = today.isoformat()
    fresh, building = [], []
    for thread in registry.get("threads", []):
        if thread["id"] in covered or thread.get("last_seen") != day:
            continue
        now = thread.get("history", {}).get(day, {})
        outlets = int(now.get("outlets", 0))
        evidence = [{"title": thread.get("latest_title", ""), "url": thread.get("latest_url", "")}]
        title = thread.get("latest_title") or thread.get("title", "")
        theater = _theater_for_text(title + " " + " ".join(thread.get("terms", [])))
        if thread.get("first_seen") == day and outlets >= NEW_THREAD_MIN_OUTLETS:
            fresh.append((outlets, _candidate(
                "new_thread", 6, title,
                f"New today, reported by {outlets} outlets: {title}. What happened, who "
                "says so, what is still unknown, and what would it mean if it continues?",
                theater=theater, ref=thread["id"], evidence=evidence)))
        elif thread.get("days_seen", 1) >= BUILDING_MIN_DAYS:
            series = threads_module.trajectory(thread, today)
            if series[-1] >= max(series[:-1] or [0]) and series[-1] >= NEW_THREAD_MIN_OUTLETS:
                building.append((outlets, _candidate(
                    "building_thread", 7, title,
                    f"{threads_module.describe(thread, today).capitalize()}: {title}. Why is "
                    "coverage still widening? State where this is heading and make a dated call.",
                    theater=theater, ref=thread["id"], evidence=evidence,
                    detail="outlets per day, last 7: " + ", ".join(map(str, series)))))
    # Stories inside a theater first, then by breadth of coverage.
    def order(pair):
        return (pair[1]["theater"] == "global", -pair[0])
    fresh.sort(key=order)
    building.sort(key=order)
    return ([c for _, c in fresh[:PER_KIND["new_thread"]]]
            + [c for _, c in building[:PER_KIND["building_thread"]]])


def from_radar(today: date, meta_root: Optional[Path] = None) -> list[dict]:
    path = (meta_root or LAKE_META) / today.isoformat() / "research_radar.json"
    try:
        developments = json.loads(path.read_text(encoding="utf-8")).get("developments", [])
    except (OSError, ValueError):
        return []
    out = []
    for dev in sorted(developments, key=lambda d: -float(d.get("z_score") or 0)):
        if float(dev.get("z_score") or 0) < RADAR_MIN_Z or int(dev.get("n_sections") or 0) < 2:
            continue
        evidence = [{"title": e.get("title", ""), "url": e.get("url", "")}
                    for e in dev.get("evidence") or []]
        out.append(_candidate(
            "radar_surge", 8, dev.get("description") or dev.get("label", ""),
            f"{dev.get('description')} What single development explains it? If it is "
            "several unrelated stories sharing a word, say so and drop it.",
            theater=_theater_for_text(dev.get("label", "")), ref=dev.get("key"),
            evidence=evidence))
        if len(out) >= PER_KIND["radar_surge"]:
            break
    return out


def build(today: date, *, out_dir: Path | str = "dist", research_root: Optional[Path] = None,
          registry_path: Optional[Path] = None, db: Optional[Path] = None,
          meta_root: Optional[Path] = None, write: bool = True) -> dict:
    root = research_root or research_state.ROOT
    questions = research_state.load_questions(root)
    forecasts = research_state.load_forecasts(root)
    registry = threads_module.load(registry_path)
    try:
        summary = json.loads((Path(out_dir) / "theaters" / "theaters.json").read_text("utf-8"))
    except (OSError, ValueError):
        summary = None
    covered = {tid for q in questions if q.get("status") in ("open", "active")
               for tid in q.get("thread_ids") or []}

    candidates = (from_forecasts(forecasts, today) + from_questions(questions, today)
                  + from_theaters(summary) + from_claims(today, db)
                  + from_threads(registry, today, covered) + from_radar(today, meta_root))
    candidates.sort(key=lambda c: c["priority"])
    candidates = candidates[:MAX_CANDIDATES]
    for rank, candidate in enumerate(candidates, start=1):
        candidate["rank"] = rank
    agenda = {
        "date": today.isoformat(),
        "candidates": candidates,
        "state": {
            "live_questions": sum(q.get("status") in ("open", "active") for q in questions),
            "open_forecasts": sum(f.get("resolution") is None for f in forecasts),
            "track_record": research_grading.track_record(forecasts, today),
        },
    }
    if write:
        folder = root / "candidates"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{today.isoformat()}.json").write_text(
            json.dumps(agenda, ensure_ascii=False, indent=1), encoding="utf-8")
        for old in sorted(folder.glob("*.json"))[:-KEEP_FILES]:
            old.unlink()
    return agenda
