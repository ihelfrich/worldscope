"""The static search index."""
from __future__ import annotations

import json
from datetime import date, timedelta

from worldscope import search_index

DAY = date(2026, 11, 29)


def _write(root, section, day, records):
    folder = root / section / day.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "raw.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _rec(n, text, **extra):
    return {"id": str(n), "original_url": f"https://x.example/{n}", "original_text": f"{text} — lede",
            "original_lang": extra.pop("lang", "en"), "source_id": "src", "extra": extra}


def test_index_keeps_readable_rows_and_tags_them(tmp_path):
    lake = tmp_path / "lake"
    _write(lake, "theater_news", DAY, [
        _rec(1, "عنوان أصلي", lang="ar", theater="sudan", source_label="Dabanga",
             title_en="RSF shells El Fasher market"),
        _rec(2, "[feed error] Dabanga: Timeout", _error=True),
        _rec(3, "short"),
    ])
    _write(lake, "foreign_news", DAY, [
        _rec(4, "[Global] Hezbollah and Israel trade fire across the border"),
        {"id": "5", "original_url": "javascript:alert(1)", "original_text": "A perfectly long headline — x"},
    ])
    _write(lake, "zz_aggregator", DAY, [_rec(1, "Duplicate link to the same article as number one")])
    _write(lake, "firms", DAY, [_rec(6, "[Sudan] Fire cluster at 13.7, 25.3 (27 detections)")])
    _write(lake, "conflict_events", DAY, [_rec(7, "[Sudan] Air strike reported at Nyala", theater="sudan")])
    _write(lake, "foreign_news", DAY - timedelta(days=1), [_rec(8, "Yesterday's long enough headline")])
    _write(lake, "foreign_news", DAY - timedelta(days=40), [_rec(9, "Far too old to be indexed here")])

    manifest = search_index.build(tmp_path / "dist", DAY, root=lake)
    assert [d["date"] for d in manifest["days"]] == ["2026-11-29", "2026-11-28"]
    rows = json.loads((tmp_path / "dist" / "search" / "days" / "2026-11-29.json").read_text())
    by_url = {r[1]: r for r in rows}
    assert set(by_url) == {"https://x.example/1", "https://x.example/4", "https://x.example/7"}
    assert by_url["https://x.example/1"] == ["RSF shells El Fasher market", "https://x.example/1",
                                            "theater_news", "Dabanga", "ar", "sudan"]
    assert by_url["https://x.example/4"][5] == "levant"         # tagged from the headline
    assert manifest["languages"] == ["ar", "en"] and manifest["total"] == 4
    assert "sudan" in manifest["theaters"]


def test_days_that_leave_the_window_are_removed(tmp_path):
    lake = tmp_path / "lake"
    _write(lake, "foreign_news", DAY, [_rec(1, "A headline that is long enough")])
    search_index.build(tmp_path / "dist", DAY, root=lake)
    later = DAY + timedelta(days=30)
    _write(lake, "foreign_news", later, [_rec(2, "Another headline that is long enough")])
    search_index.build(tmp_path / "dist", later, root=lake)
    assert [p.name for p in (tmp_path / "dist" / "search" / "days").iterdir()] == ["2026-12-29.json"]
