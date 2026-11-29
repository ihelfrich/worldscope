"""Theater rollups: counts, baselines, and pages that escape what they print."""
from __future__ import annotations

import json
from datetime import date, timedelta

from worldscope import theater_pages as tp
from worldscope import theaters

DAY = date(2026, 11, 29)
SUDAN = theaters.by_id("sudan")
LEVANT = theaters.by_id("levant")


def _write(root, section, day, records):
    folder = root / section / day.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "raw.jsonl").write_text(
        "\n".join(json.dumps(r) for r in records) + ("\n" if records else ""), encoding="utf-8")


def _incident(n, theater="levant", outlets=3, day=DAY):
    return {"id": f"i{n}-{day}", "record_date": day.isoformat(), "section_id": "conflict_events",
            "source_id": "gdelt-events", "original_url": f"https://a.example/{n}",
            "original_text": "[x] Air strike reported at Nablus — 3 outlets",
            "extra": {"theater": theater, "kind": "air strike", "place": "Nablus, West Bank",
                      "latitude": 32.2, "longitude": 35.2, "outlets": outlets}}


def _fire_summary(theater, detections):
    return {"id": f"z-{theater.id}", "section_id": "firms", "source_id": "firms",
            "original_text": "zone total", "extra": {
                "zone": theater.name, "zone_summary": True, "detections": detections}}


def test_baseline_needs_history_and_days_without_a_file_are_not_zeros():
    assert tp.baseline(40, [1, 2, 3], ratio=2, floor=4)["verdict"] == "no baseline yet"
    above = tp.baseline(40, [10] * 10, ratio=2, floor=4)
    assert above["flag"] and above["median"] == 10 and above["ratio"] == 4.0
    assert not tp.baseline(3, [1] * 10, ratio=2, floor=4)["flag"]       # under the floor
    assert tp.baseline(12, [10] * 10, ratio=2, floor=4)["verdict"] == "within its 28-day norm"
    assert tp.baseline(2, [10] * 10, ratio=2, floor=4)["verdict"] == "below its 28-day norm"


def test_rollup_counts_each_stream_for_its_own_theater(tmp_path):
    _write(tmp_path, "conflict_events", DAY, [_incident(1), _incident(2), _incident(3, "sudan")])
    _write(tmp_path, "firms", DAY, [
        _fire_summary(LEVANT, 58),
        {"id": "f1", "section_id": "firms", "original_url": "https://f.example/1",
         "extra": {"zone": LEVANT.name, "latitude": 33.0, "longitude": 36.0, "frp": 40,
                   "detections": 3}}])
    _write(tmp_path, "theater_news", DAY, [
        {"id": "n1", "original_url": "https://n.example/1", "original_lang": "ar",
         "original_text": "عنوان — ", "extra": {"theater": "levant", "source_label": "Enab",
                                                "untranslated": True}},
        {"id": "n2", "original_url": "https://n.example/2", "original_text": "x — ",
         "extra": {"theater": "sudan", "source_label": "Dabanga"}}])
    _write(tmp_path, "reliefweb", DAY, [
        {"id": "r1", "original_url": "https://r.example/1",
         "original_text": "Syria: Health cluster update — Report"},
        {"id": "r2", "original_url": "https://r.example/2",
         "original_text": "Bolivia: Drought — Report"}])
    _write(tmp_path, "foreign_news", DAY, [
        {"id": "p1", "original_url": "https://p.example/1",
         "original_text": "[Global] Hezbollah and Israel trade fire — x"},
        {"id": "p2", "original_url": "https://p.example/2",
         "original_text": "[feed error] Something: Timeout — x", "extra": {"_error": True}}])

    data = tp.rollup(LEVANT, DAY, tmp_path)
    assert data["counts"] == {"incidents_today": 2, "incidents_recent": 2,
                              "fire_detections": 58, "local_reports": 1,
                              "humanitarian": 1, "press": 1}
    assert data["incidents"][0]["title"] == "Air strike reported at Nablus, West Bank"
    assert data["local"][0]["untranslated"] is True
    assert data["fires"][0]["frp"] == 40
    assert data["baselines"]["fires"]["verdict"] == "no baseline yet"
    assert tp.rollup(SUDAN, DAY, tmp_path)["counts"]["fire_detections"] is None


def test_a_day_far_above_the_places_own_norm_is_flagged(tmp_path):
    for back in range(1, 11):
        d = DAY - timedelta(days=back)
        _write(tmp_path, "conflict_events", d, [_incident(1, day=d)])
        _write(tmp_path, "firms", d, [_fire_summary(LEVANT, 20)])
    _write(tmp_path, "conflict_events", DAY, [_incident(n) for n in range(6)])
    _write(tmp_path, "firms", DAY, [_fire_summary(LEVANT, 400)])
    data = tp.rollup(LEVANT, DAY, tmp_path)
    assert len(data["flags"]) == 2
    assert "6 conflict incidents" in data["flags"][0] and "400 fire detections" in data["flags"][1]
    assert data["counts"]["incidents_recent"] == 8      # today plus two earlier days


def test_pages_escape_feed_text_and_only_link_http(tmp_path):
    hostile = '<script>alert(1)</script>'
    _write(tmp_path, "theater_news", DAY, [
        {"id": "n1", "original_url": "javascript:alert(1)", "original_text": f"{hostile} — ",
         "extra": {"theater": "levant", "source_label": hostile}}])
    summary = tp.build(tmp_path / "dist", DAY, tmp_path)
    page = (tmp_path / "dist" / "theaters" / "levant" / "index.html").read_text(encoding="utf-8")
    assert hostile not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "javascript:alert" not in page
    assert len(summary["theaters"]) == len(theaters.load())
    assert (tmp_path / "dist" / "theaters" / "index.html").exists()
    assert json.loads((tmp_path / "dist" / "theaters" / "theaters.json").read_text())["date"] == "2026-11-29"
