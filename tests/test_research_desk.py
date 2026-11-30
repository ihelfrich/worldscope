"""The research loop: state rules, agenda, grading, landing checks, pages."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from worldscope import (research_agenda, research_grading, research_pages, research_state,
                        theaters, threads)

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 11, 29)

_spec = importlib.util.spec_from_file_location("vbp_research", ROOT / "tools" / "validate_brief_pr.py")
vbp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vbp)


def _question(**over):
    q = {"id": "q-sudan-rsf-supply", "theater": "sudan", "status": "active",
         "question": "Is South Sudan a material supply route for the RSF?",
         "opened": "2026-11-27", "updated": "2026-11-29", "next_check": "2026-12-03",
         "thread_ids": ["t-abc"],
         "hypotheses": [{"id": "h1", "statement": "Yes, with state tolerance", "probability": 0.35},
                        {"id": "h2", "statement": "Smuggling without state role", "probability": 0.45},
                        {"id": "h3", "statement": "The accusation is diplomatic leverage", "probability": 0.2}]}
    q.update(over)
    return q


def _forecast(**over):
    f = {"id": "f-2026-11-29-juba-talks", "question_id": "q-sudan-rsf-supply",
         "statement": "Sudan and South Sudan hold a ministerial meeting on border security",
         "probability": 0.3, "made": "2026-11-29", "resolve_by": "2026-12-20",
         "resolution_criteria": "A meeting at foreign- or defence-minister level is reported by SUNA or Eye Radio",
         "resolution": None}
    f.update(over)
    return f


# ---- state rules ---------------------------------------------------------------

def test_the_seeded_state_and_theaters_are_valid():
    data = json.loads((ROOT / "research" / "questions.json").read_text())
    ids = {t.id for t in theaters.load()}
    assert research_state.validate_questions(data, theaters=ids) == []
    forecasts, bad = research_state.parse_forecasts((ROOT / "research" / "forecasts.jsonl").read_text())
    assert bad == [] and research_state.validate_forecasts(forecasts) == []


def test_a_good_question_passes_and_each_broken_rule_is_named():
    ids = {t.id for t in theaters.load()}
    ok = {"questions": [_question()]}
    assert research_state.validate_questions(ok, theaters=ids) == []

    def problems(**over):
        return " ".join(research_state.validate_questions({"questions": [_question(**over)]}, theaters=ids))

    assert "ending in '?'" in problems(question="South Sudan supplies the RSF.")
    assert "next_check" in problems(next_check=None)
    assert "unknown theater" in problems(theater="atlantis")
    assert "competing hypotheses" in problems(hypotheses=[{"statement": "Only one view here", "probability": 0.9}])
    over = [{"statement": "First alternative view", "probability": 0.7},
            {"statement": "Second alternative view", "probability": 0.6}]
    assert "over 1" in problems(hypotheses=over)
    assert "needs an 'answer'" in problems(status="answered")
    assert "duplicate id" in " ".join(research_state.validate_questions(
        {"questions": [_question(), _question()]}, theaters=ids))


def test_forecast_rules():
    assert research_state.validate_forecasts([_forecast()], question_ids={"q-sudan-rsf-supply"}) == []

    def problems(**over):
        return " ".join(research_state.validate_forecasts([_forecast(**over)], question_ids={"q-sudan-rsf-supply"}))

    assert "probability" in problems(probability=1.0)
    assert "probability" in problems(probability=True)
    assert "resolve_by" in problems(resolve_by="2026-11-29")
    assert "resolution_criteria" in problems(resolution_criteria="tbd")
    assert "unknown question_id" in problems(question_id="q-nope-nope")
    assert "resolution needs" in problems(resolution={"outcome": "yes"})
    good = {"outcome": True, "resolved_on": "2026-12-10", "basis": "Eye Radio reported the Juba meeting on 9 December"}
    assert problems(resolution=good) == ""


def test_a_forecast_can_be_resolved_once_and_never_rewritten():
    made = _forecast()
    resolved = _forecast(resolution={"outcome": False, "resolved_on": "2026-12-21",
                                     "basis": "No such meeting was reported by the deadline"})
    assert research_state.check_forecast_history([made], [resolved]) == []
    assert research_state.check_forecast_history([made], [made, _forecast(id="f-2026-11-30-other-call")]) == []
    assert "probability" in " ".join(research_state.check_forecast_history([made], [_forecast(probability=0.9)]))
    assert "statement" in " ".join(research_state.check_forecast_history(
        [made], [_forecast(statement="Sudan and South Sudan hold any meeting at all, of any kind")]))
    assert "removed" in " ".join(research_state.check_forecast_history([made], []))
    flipped = _forecast(resolution={"outcome": True, "resolved_on": "2026-12-21",
                                    "basis": "On reflection it did happen after all, sort of"})
    assert "resolution changed" in " ".join(research_state.check_forecast_history([resolved], [flipped]))


def test_an_assessment_must_log_why_it_changed():
    old = "# Sudan\n\n## Current assessment\nStalemate.\n\n## Change log\n- 2026-11-27: opened\n"
    logged = old.replace("Stalemate.", "RSF gaining.") + "- 2026-11-29: El Fasher fell; revised\n"
    silent = old.replace("Stalemate.", "RSF gaining.")
    rewritten = "# Sudan\n\n## Current assessment\nRSF gaining.\n\n## Change log\n- 2026-11-29: always said so\n- x\n"
    assert research_state.validate_assessment(old) == []
    assert research_state.check_change_log_grew(old, logged) == []
    assert research_state.check_change_log_grew(old, silent) == ["assessment changed without a new change-log entry"]
    assert research_state.check_change_log_grew(old, rewritten) == ["earlier change-log entries were edited or removed"]
    assert "Change log" in " ".join(research_state.validate_assessment("# Sudan\n\nJust prose."))


# ---- grading ---------------------------------------------------------------------

def _resolved(p, outcome, n):
    return _forecast(id=f"f-2026-10-01-call-{n}", probability=p, made="2026-10-01", resolve_by="2026-10-20",
                     resolution={"outcome": outcome, "resolved_on": "2026-10-20",
                                 "basis": "settled by the published communique"})


def test_track_record_scores_resolved_calls_and_lists_overdue_ones():
    forecasts = [_resolved(0.9, True, 1), _resolved(0.8, True, 2), _resolved(0.2, False, 3),
                 _resolved(0.7, False, 4),
                 _forecast(id="f-2026-11-01-late-one", made="2026-11-01", resolve_by="2026-11-20"),
                 _forecast()]
    record = research_grading.track_record(forecasts, TODAY)
    assert (record["total"], record["resolved"], record["open"], record["overdue"]) == (6, 4, 2, 1)
    assert record["brier"] == pytest.approx((0.01 + 0.04 + 0.04 + 0.49) / 4)
    assert record["hits"] == 3 and record["base_rate"] == 0.5
    assert [b["band"] for b in record["bands"]] == ["20-40%", "60-80%", "80-100%"]
    assert [f["id"] for f in research_grading.due(forecasts, TODAY)] == ["f-2026-11-01-late-one"]
    assert "too few" in research_grading.verdict(record)
    assert "no track record" in research_grading.verdict(research_grading.track_record([], TODAY))


# ---- agenda ------------------------------------------------------------------------

def _story(sid, headline, entities, outlets):
    return {"id": sid, "headline": headline, "top_entities": entities, "n_outlets": outlets,
            "n_sections": 2, "n_records": 9, "n_languages": 1, "score": outlets,
            "representative_url": f"https://x.example/{sid}"}


def test_agenda_ranks_the_desks_own_commitments_first(tmp_path):
    research = tmp_path / "research"
    research.mkdir()
    (research / "questions.json").write_text(json.dumps({"questions": [
        _question(next_check="2026-11-29"),
        _question(id="q-not-due-yet", next_check="2026-12-30", thread_ids=[])]}))
    (research / "forecasts.jsonl").write_text(
        json.dumps(_forecast(id="f-2026-11-01-late-one", made="2026-11-01", resolve_by="2026-11-20")) + "\n")
    registry = tmp_path / "threads.json"
    threads.update([_story("s1", "Sudan accuses South Sudan of backing RSF", ["sudan", "rsf"], 6),
                    _story("s2", "Karachi building collapse toll rises", ["karachi", "pakistan"], 5),
                    _story("s3", "Minor local item", ["somewhere"], 1)], TODAY, path=registry)
    covered = threads.load(registry)["threads"]
    sudan_thread = next(t for t in covered if "sudan" in t["terms"])["id"]
    data = json.loads((research / "questions.json").read_text())
    data["questions"][0]["thread_ids"] = [sudan_thread]
    (research / "questions.json").write_text(json.dumps(data))

    out = tmp_path / "dist"
    (out / "theaters").mkdir(parents=True)
    (out / "theaters" / "theaters.json").write_text(json.dumps({"theaters": [
        {"id": "sahel", "name": "Sahel", "flags": ["9 conflict incidents today against a 28-day median of 2"]},
        {"id": "korea", "name": "Korea", "flags": []}]}))
    db = tmp_path / "lake.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE claims (id TEXT, claim_text TEXT, status TEXT, requires_followup INT, "
                 "n_sources INT, n_sections INT, last_seen TEXT)")
    conn.executemany("INSERT INTO claims VALUES (?,?,?,?,?,?,?)", [
        ("c1", "Houthi and Saudi accounts of the Jazan strike differ", "contradicted", 0, 6, 3, "2026-11-29T08:00:00Z"),
        ("c4", "Singer's death reported, then denied by family", "contradicted", 0, 9, 4, "2026-11-29T08:00:00Z"),
        ("c2", "Lottery results for Sunday", "single_source", 1, 1, 1, "2026-11-29T08:00:00Z"),
        ("c3", "Old contradiction", "contradicted", 0, 4, 2, "2026-11-20T08:00:00Z")])
    conn.commit()
    conn.close()

    agenda = research_agenda.build(TODAY, out_dir=out, research_root=research,
                                   registry_path=registry, db=db, meta_root=tmp_path / "none")
    kinds = [c["kind"] for c in agenda["candidates"]]
    assert kinds == ["forecast_due", "question_due", "theater_anomaly", "contradicted_claim", "new_thread"]
    assert [c["rank"] for c in agenda["candidates"]] == [1, 2, 3, 4, 5]
    new_thread = agenda["candidates"][-1]
    # the Sudan thread already belongs to a live question; the one-outlet item is too thin
    assert "Karachi" in new_thread["title"] and new_thread["theater"] == "south_asia"
    assert agenda["candidates"][2]["theater"] == "sahel"
    assert agenda["state"]["live_questions"] == 2
    assert (research / "candidates" / "2026-11-29.json").exists()


# ---- landing a research change -----------------------------------------------------

BRIEF = ("# Morning brief - Sunday 29 November 2026\n\n" + "word " * 3000
         + " [source](https://example.org/item)" * 12)


def _files(*pairs):
    return [{"filename": name, "status": status} for name, status in pairs]


def test_a_brief_with_valid_research_state_merges():
    head = {"research/questions.json": json.dumps({"questions": [_question()]}),
            "research/forecasts.jsonl": json.dumps(_forecast()) + "\n",
            "research/notes/q-sudan-rsf-supply/2026-11-29.md": "finding " * 60,
            "research/assessments/sudan.md": "# Sudan\n\n## Current assessment\nx\n\n## Change log\n- 2026-11-29: opened\n"}
    files = _files(("briefings/2026-11-29.md", "added"), ("research/questions.json", "modified"),
                   ("research/forecasts.jsonl", "modified"),
                   ("research/notes/q-sudan-rsf-supply/2026-11-29.md", "added"),
                   ("research/assessments/sudan.md", "added"))
    assert vbp.classify(files, BRIEF, TODAY, research_head=head,
                        research_base={"research/forecasts.jsonl": ""})[0] == "merge"
    only = vbp.classify(files[1:], None, TODAY, research_head=head,
                        research_base={"research/forecasts.jsonl": ""})
    assert only == ("merge", "research update: 4 files")


@pytest.mark.parametrize("files,head,base,expect", [
    # a forecast's probability edited after the fact
    (_files(("research/forecasts.jsonl", "modified")),
     {"research/forecasts.jsonl": json.dumps(_forecast(probability=0.9))},
     {"research/forecasts.jsonl": json.dumps(_forecast())}, "changed after it was made"),
    # an earlier note rewritten
    (_files(("research/notes/q-sudan-rsf-supply/2026-11-27.md", "modified")),
     {"research/notes/q-sudan-rsf-supply/2026-11-27.md": "finding " * 60}, {}, "cannot be edited"),
    # a forecast pointing at a question that does not exist
    (_files(("research/questions.json", "modified"), ("research/forecasts.jsonl", "modified")),
     {"research/questions.json": json.dumps({"questions": []}),
      "research/forecasts.jsonl": json.dumps(_forecast())}, {}, "unknown question_id"),
    # anything else under research/
    (_files(("research/run.sh", "added")), {"research/run.sh": "rm -rf /"}, {}, "not a research file"),
    # a deleted file
    (_files(("research/lessons.md", "removed")), {}, {}, "not removed"),
    # broken JSON
    (_files(("research/questions.json", "modified")), {"research/questions.json": "{"}, {}, "not JSON"),
])
def test_research_changes_that_break_the_rules_wait_for_a_person(files, head, base, expect):
    verdict, reason = vbp.classify(files, None, TODAY, research_head=head, research_base=base)
    assert verdict == "ignore" and expect in reason


def test_research_files_do_not_let_other_files_ride_along():
    head = {"research/questions.json": json.dumps({"questions": []})}
    files = _files(("research/questions.json", "modified"), ("tools/validate_brief_pr.py", "modified"))
    assert vbp.classify(files, None, TODAY, research_head=head)[0] == "ignore"


def test_the_lander_reads_the_rules_from_main_not_from_the_pull_request():
    body = (ROOT / ".github" / "workflows" / "auto-merge-briefs.yml").read_text()
    assert "worldscope/research_state.py" in body and "ref: main" in body
    source = (ROOT / "worldscope" / "research_state.py").read_text()
    assert "from ." not in source and "import yaml" not in source     # loadable standing alone


# ---- pages ---------------------------------------------------------------------------

def test_research_pages_render_state_and_escape_it(tmp_path):
    research = tmp_path / "research"
    (research / "assessments").mkdir(parents=True)
    (research / "candidates").mkdir()
    hostile = "<img src=x onerror=alert(1)>"
    (research / "questions.json").write_text(json.dumps({"questions": [
        _question(question=f"Is {hostile} a supply route for the RSF in Darfur?")]}))
    (research / "forecasts.jsonl").write_text(json.dumps(_forecast()) + "\n")
    (research / "assessments" / "sudan.md").write_text(
        f"# Sudan\n\n## Current assessment\n{hostile}\n\n## Change log\n- 2026-11-29: opened\n")
    (research / "candidates" / "2026-11-29.json").write_text(json.dumps({"candidates": [
        {"kind": "new_thread", "theater": "sudan", "title": "A story",
         "evidence": [{"url": "javascript:alert(1)"}]}]}))
    registry = tmp_path / "threads.json"
    threads.update([_story("s1", "Sudan accuses South Sudan of backing RSF", ["sudan", "rsf"], 6)],
                   TODAY, path=registry)

    stats = research_pages.build(tmp_path / "dist", TODAY, research_root=research, registry_path=registry)
    assert stats == {"questions": 1, "live": 1, "forecasts": 1, "assessments": 1, "threads": 1}
    index = (tmp_path / "dist" / "research" / "index.html").read_text()
    assessment = (tmp_path / "dist" / "research" / "assessments" / "sudan.html").read_text()
    threads_page = (tmp_path / "dist" / "threads" / "index.html").read_text()
    for page in (index, assessment):
        assert hostile not in page and "javascript:alert" not in page
    assert "No forecast has resolved yet" in index and "Sudan and South Sudan" in index
    assert "45%" in index and "Sudan accuses South Sudan" in threads_page
