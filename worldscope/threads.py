"""Story threads: one identity for a story across days.

``stories.py`` clusters each day on its own and its story ids include the
date, so the same story is a stranger every morning: nothing could say "day
six of this", and no assessment could be attached to a story and revisited.

A thread is a story that keeps its id. Each day's stories are matched to open
threads by shared entities and headline words; a match extends the thread, a
miss starts a new one. The registry is a JSON file in the lake so the
research routine can read it and git shows its history.

    lake/threads/threads.json
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

REGISTRY = Path(__file__).resolve().parent.parent / "lake" / "threads" / "threads.json"
SCHEMA = 1
MATCH_THRESHOLD = 0.34     # Jaccard of entity+word signatures
MIN_SHARED = 3             # or this many shared signature terms outright
ACTIVE_DAYS = 3            # seen within: active
DORMANT_DAYS = 14          # seen within: dormant (can be revived); after: closed
KEEP_CLOSED_DAYS = 60
HISTORY_DAYS = 60

_WORD_RE = re.compile(r"[a-z][a-z'-]{3,}")
_STOP = frozenset("""about after again against also amid among another around because before
being between could during first from have into just like more most much news over said says
since some still than that their them then there these they this those through under until
update very what when where which while will with without would years your report reports
week today latest live video watch""".split())


def signature(headline: str, entities: list[str]) -> set[str]:
    """The terms a story is recognised by: its entities and headline words."""
    terms = {e.strip().lower() for e in entities if e and e.strip()}
    terms |= {w for w in _WORD_RE.findall((headline or "").lower()) if w not in _STOP}
    return terms


def similarity(a: set[str], b: set[str]) -> tuple[float, int]:
    if not a or not b:
        return 0.0, 0
    shared = len(a & b)
    return shared / len(a | b), shared


def load(path: Optional[Path] = None) -> dict:
    path = path or REGISTRY
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("threads"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"schema": SCHEMA, "updated": None, "threads": []}


def status_on(thread: dict, today: date) -> str:
    age = (today - date.fromisoformat(thread["last_seen"])).days
    if age <= ACTIVE_DAYS:
        return "active"
    return "dormant" if age <= DORMANT_DAYS else "closed"


def _new_id(today: date, headline: str, terms: set[str]) -> str:
    handle = "|".join(sorted(terms)[:12]) or headline
    return "t-" + hashlib.sha1(f"{today.isoformat()}|{handle}".encode("utf-8")).hexdigest()[:12]


def update(stories: list[dict], today: date, *, path: Optional[Path] = None,
           write: bool = True) -> dict:
    """Fold today's stories into the registry.

    ``stories`` are dicts as written to ``top_stories.json``. Returns
    ``{"registry": ..., "assignments": {story_id: thread_id}, "new": [...]}``.
    Running it twice for the same day changes nothing the second time.
    """
    path = path or REGISTRY
    registry = load(path)
    threads = registry["threads"]
    day = today.isoformat()
    open_threads = [t for t in threads if status_on(t, today) != "closed"]
    taken: set[str] = set()
    assignments: dict[str, str] = {}
    new_ids: list[str] = []

    # Strongest stories choose first, so a big story is not displaced from its
    # thread by a small one that happens to share words.
    for story in sorted(stories, key=lambda s: -float(s.get("score") or 0)):
        terms = signature(story.get("headline", ""), story.get("top_entities") or [])
        best, best_score = None, 0.0
        for thread in open_threads:
            if thread["id"] in taken:
                continue
            score, shared = similarity(terms, set(thread["terms"]))
            if (score >= MATCH_THRESHOLD or shared >= MIN_SHARED) and score > best_score:
                best, best_score = thread, score
        if best is None:
            best = {"id": _new_id(today, story.get("headline", ""), terms),
                    "title": story.get("headline", "")[:200], "first_seen": day,
                    "last_seen": day, "terms": sorted(terms), "history": {},
                    "theaters": []}
            threads.append(best)
            open_threads.append(best)
            new_ids.append(best["id"])
        taken.add(best["id"])
        assignments[str(story.get("id"))] = best["id"]
        best["last_seen"] = day
        # The signature drifts with the story but stays bounded.
        merged = set(best["terms"]) | terms
        best["terms"] = sorted(merged)[:60]
        best["latest_title"] = story.get("headline", "")[:200]
        best["latest_url"] = story.get("representative_url") or ""
        best["history"][day] = {
            "outlets": int(story.get("n_outlets") or 0),
            "sections": int(story.get("n_sections") or 0),
            "records": int(story.get("n_records") or 0),
            "languages": int(story.get("n_languages") or 0),
            "story_id": str(story.get("id")),
        }

    cutoff_closed = (today - timedelta(days=KEEP_CLOSED_DAYS)).isoformat()
    cutoff_history = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    kept = []
    for thread in threads:
        if thread["last_seen"] < cutoff_closed:
            continue
        thread["history"] = {d: v for d, v in thread["history"].items() if d >= cutoff_history}
        thread["days_seen"] = len(thread["history"])
        thread["status"] = status_on(thread, today)
        kept.append(thread)
    kept.sort(key=lambda t: (t["last_seen"], t["days_seen"]), reverse=True)
    registry.update(schema=SCHEMA, updated=day, threads=kept)
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(registry, ensure_ascii=False, indent=1, sort_keys=True),
                        encoding="utf-8")
    return {"registry": registry, "assignments": assignments, "new": new_ids}


def trajectory(thread: dict, today: date, days: int = 7) -> list[int]:
    """Outlets per day for the last ``days`` days, oldest first; 0 where unseen."""
    return [int(thread["history"].get((today - timedelta(days=back)).isoformat(), {})
                .get("outlets", 0)) for back in range(days - 1, -1, -1)]


def describe(thread: dict, today: date) -> str:
    """One line a person can read: how long, how big, which way it is going."""
    first = date.fromisoformat(thread["first_seen"])
    span = (today - first).days + 1
    series = trajectory(thread, today)
    now, before = series[-1], max(series[:-1] or [0])
    if span == 1:
        trend = "new today"
    elif now > before:
        trend = "at its widest coverage yet this week"
    elif now == 0:
        trend = "not reported today"
    elif now * 2 <= before:
        trend = "fading"
    else:
        trend = "steady"
    return f"day {span}, seen on {thread.get('days_seen', 1)} days, {now} outlets today, {trend}"
