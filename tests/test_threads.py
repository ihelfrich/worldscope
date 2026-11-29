"""Story threads keep one identity across days."""
from __future__ import annotations

from datetime import date, timedelta

from worldscope import threads

D1 = date(2026, 11, 27)


def _story(sid, headline, entities, outlets=5, score=3.0):
    return {"id": sid, "headline": headline, "top_entities": entities, "n_outlets": outlets,
            "n_sections": 2, "n_records": outlets * 2, "n_languages": 1, "score": score,
            "representative_url": f"https://x.example/{sid}"}


def test_the_same_story_keeps_its_thread_as_its_headline_changes(tmp_path):
    path = tmp_path / "threads.json"
    day1 = threads.update([_story("a1", "Sudan accuses South Sudan of backing RSF",
                                  ["sudan", "south sudan", "rsf"])], D1, path=path)
    tid = day1["assignments"]["a1"]
    assert day1["new"] == [tid]

    day2 = threads.update([
        _story("b1", "South Sudan rejects Sudan claim it armed RSF fighters",
               ["sudan", "south sudan", "rsf", "juba"], outlets=9),
        _story("b2", "Karachi building collapse death toll rises to 16",
               ["karachi", "pakistan"]),
    ], D1 + timedelta(days=1), path=path)
    assert day2["assignments"]["b1"] == tid          # different story id, same thread
    assert day2["assignments"]["b2"] != tid and len(day2["new"]) == 1

    thread = next(t for t in day2["registry"]["threads"] if t["id"] == tid)
    assert thread["first_seen"] == "2026-11-27" and thread["days_seen"] == 2
    assert thread["latest_title"].startswith("South Sudan rejects")
    assert threads.trajectory(thread, D1 + timedelta(days=1), days=3) == [0, 5, 9]
    assert "day 2" in threads.describe(thread, D1 + timedelta(days=1))


def test_rerunning_a_day_changes_nothing(tmp_path):
    path = tmp_path / "threads.json"
    stories = [_story("a1", "Sudan accuses South Sudan of backing RSF", ["sudan", "rsf"])]
    first = threads.update(stories, D1, path=path)
    written = path.read_text()
    again = threads.update(stories, D1, path=path)
    assert again["new"] == [] and again["assignments"] == first["assignments"]
    assert len(again["registry"]["threads"]) == 1
    assert path.read_text() == written


def test_two_stories_on_one_day_never_share_a_thread(tmp_path):
    path = tmp_path / "threads.json"
    threads.update([_story("a1", "Israel coalition talks collapse", ["israel", "netanyahu", "eisenkot"])],
                   D1, path=path)
    result = threads.update([
        _story("b1", "Israel coalition talks: Netanyahu and Eisenkot fail", ["israel", "netanyahu", "eisenkot"], score=5),
        _story("b2", "Israel Netanyahu Eisenkot minority government plan", ["israel", "netanyahu", "eisenkot"], score=2),
    ], D1 + timedelta(days=1), path=path)
    assert result["assignments"]["b1"] != result["assignments"]["b2"]


def test_threads_go_dormant_then_closed_and_old_ones_are_dropped(tmp_path):
    path = tmp_path / "threads.json"
    made = threads.update([_story("a1", "Quiet story about Armenia border", ["armenia", "border"])],
                          D1, path=path)
    tid = made["assignments"]["a1"]
    later = threads.update([], D1 + timedelta(days=10), path=path)
    assert later["registry"]["threads"][0]["status"] == "dormant"
    # A dormant thread is revived by a matching story; a closed one is not.
    revived = threads.update([_story("c1", "Armenia border story returns", ["armenia", "border"])],
                             D1 + timedelta(days=12), path=path)
    assert revived["assignments"]["c1"] == tid
    closed = threads.update([], D1 + timedelta(days=40), path=path)
    assert closed["registry"]["threads"][0]["status"] == "closed"
    fresh = threads.update([_story("d1", "Armenia border story again", ["armenia", "border"])],
                           D1 + timedelta(days=41), path=path)
    assert fresh["assignments"]["d1"] != tid
    gone = threads.update([], D1 + timedelta(days=200), path=path)
    assert gone["registry"]["threads"] == []
