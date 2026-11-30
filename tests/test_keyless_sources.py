"""Keyless replacements for sources that depended on an account or a retired feed."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

import pytest
import requests

from worldscope import theaters
from worldscope.lib import gdelt_events as ge
from worldscope.sections import UpstreamHTTPError, conflict_events, outbreaks

NOW = datetime(2026, 11, 29, 23, 40, tzinfo=timezone.utc)


def _row(code="195", place="Odesa, Odes'ka Oblast, Ukraine", country="UP", lat=46.47,
         lon=30.73, url="https://a.example/x", geo_type="4", day="20261129",
         actor1="RUSSIA", actor2="UKRAINE", tone="-6.0"):
    f = [""] * 61
    f[1], f[6], f[16], f[26], f[34] = day, actor1, actor2, code, tone
    f[51], f[52], f[53], f[56], f[57], f[60] = geo_type, place, country, str(lat), str(lon), url
    return "\t".join(f)


def _parsed(**kw):
    return ge.parse_row(_row(**kw), ge.VIOLENT_CODES)


# ---- parsing and merging ------------------------------------------------------

def test_generic_codes_and_country_level_rows_are_not_events():
    assert _parsed() is not None
    assert _parsed(code="190") is None          # generic "use of force": car crashes
    assert _parsed(code="180") is None
    assert _parsed(code="040") is None          # a consultation
    assert _parsed(geo_type="1") is None        # located only to a country
    assert _parsed(url="") is None


def test_rows_merge_by_place_day_and_family_and_need_several_outlets():
    rows = [(_parsed(url=f"https://outlet{i}.example/a"), i == 2) for i in range(3)]
    rows.append((_parsed(url="https://outlet0.example/b"), False))       # same outlet again
    rows.append((_parsed(lat=50.0, lon=36.2, place="Kharkiv, Ukraine",
                         url="https://solo.example/a"), False))          # one outlet only
    incidents = ge.merge(rows, min_outlets=2)
    assert len(incidents) == 1
    inc = incidents[0]
    assert (inc.outlets, inc.rows, inc.kind, inc.translated) == (3, 4, "air strike", True)
    assert inc.top_actors[:2] == ["Russia", "Ukraine"]
    assert len(inc.urls) == 3


def test_old_events_restated_in_todays_news_are_dropped():
    rows = [(_parsed(day="20251214", url=f"https://o{i}.example/a"), False) for i in range(4)]
    assert ge.merge(rows, min_outlets=2, since="2026-11-27") == []


def _zip(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("events.CSV", "\n".join(lines))
    return buf.getvalue()


class _Resp:
    def __init__(self, content=b"", status=200):
        self.content, self.status_code = content, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


def test_recent_incidents_reads_english_and_translated_files(monkeypatch):
    ge.clear_cache()
    seen = []

    def fake_get(url, **kwargs):
        seen.append(url)
        translated = ".translation." in url
        host = "tr" if translated else "en"
        return _Resp(_zip([_row(url=f"https://{host}.example/{len(seen)}")]))

    monkeypatch.setattr(ge.requests, "get", fake_get)
    batch = ge.recent_incidents(1, now=NOW, min_outlets=2)
    assert any(".translation.export" in u for u in seen) and any("0.export" in u for u in seen)
    assert batch.files_ok == batch.files_tried == len(seen)
    assert len(batch.incidents) == 1 and batch.incidents[0].translated
    ge.clear_cache()


def test_no_file_at_all_is_an_outage_not_a_quiet_day(monkeypatch):
    ge.clear_cache()
    monkeypatch.setattr(ge.requests, "get", lambda *a, **k: _Resp(status=503))
    with pytest.raises(ge.GdeltEventsUnavailable):
        ge.recent_incidents(1, now=NOW)
    section = conflict_events.ConflictEventsSection.__new__(conflict_events.ConflictEventsSection)
    with pytest.raises(UpstreamHTTPError):
        section.pull()
    ge.clear_cache()


# ---- theater rules --------------------------------------------------------------

def _incident(place, lat, lon, code="193", tone=-6.0):
    return ge.Incident(day="2026-11-29", kind=ge.VIOLENT_CODES[code], code=code, place=place,
                       country="", lat=lat, lon=lon, domains={"a", "b"}, urls=["https://a/x"],
                       rows=2, tone_sum=tone * 2)


def test_selection_keeps_theater_incidents_and_drops_the_known_noise():
    kept = conflict_events.select([
        _incident("Nablus, West Bank", 32.22, 35.25),                    # in theater
        _incident("Hollywood, California, United States", 34.1, -118.3),  # no theater
        _incident("Moscow, Moskva, Russia", 50.5, 36.0),                  # capital, fighting
        _incident("Kiev, Ukraine (general), Ukraine", 50.45, 30.52, code="195"),  # capital, strike
        _incident("Odesa, Ukraine", 46.47, 30.73, tone=-0.5),             # neutral tone
    ])
    assert [(inc.place.split(",")[0], theater.id) for inc, theater in kept] == [
        ("Nablus", "levant"), ("Kiev", "ukraine")]


def test_occupation_and_blockade_codes_are_not_used():
    assert "191" not in conflict_events.CODES and "192" not in conflict_events.CODES
    assert "195" in conflict_events.CODES


# ---- theaters config ------------------------------------------------------------

def test_theaters_file_is_valid_and_covers_the_named_gaps():
    ids = {t.id for t in theaters.load()}
    assert {"ukraine", "levant", "sudan", "sahel", "horn", "great_lakes", "myanmar",
            "taiwan_scs", "korea", "south_asia", "caucasus", "caribbean_andes"} <= ids
    for t in theaters.load():
        west, south, east, north = t.bbox
        assert -180 <= west < east <= 180 and -90 <= south < north <= 90, t.id
        assert t.keywords and t.countries, t.id


def test_locate_prefers_the_smaller_box_where_theaters_overlap():
    assert theaters.locate(15.5, 32.5).id == "sudan"          # Khartoum
    assert theaters.locate(-1.68, 29.22).id == "great_lakes"  # Goma
    assert theaters.locate(48.85, 2.35) is None               # Paris
    assert theaters.locate(15.35, 44.2).id == "red_sea"       # Sanaa, inside two boxes


# ---- outbreaks --------------------------------------------------------------------

FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Cholera outbreak declared in Blue Nile</title><link>https://x.example/1</link></item>
<item><title>Agency hosts annual conference</title><link>https://x.example/2</link></item>
</channel></rss>"""


def test_outbreaks_filters_agency_feeds_and_survives_dead_ones(monkeypatch):
    def fake_get(url, **kwargs):
        if "africacdc" in url:
            return _Resp(FEED)
        return _Resp(status=404)
    monkeypatch.setattr(outbreaks.requests, "get", fake_get)
    section = outbreaks.OutbreaksSection.__new__(outbreaks.OutbreaksSection)
    items = section.pull()
    assert [it["title"] for it in items] == ["[Africa CDC] Cholera outbreak declared in Blue Nile"]


def test_outbreaks_fails_loud_when_every_feed_is_down(monkeypatch):
    monkeypatch.setattr(outbreaks.requests, "get", lambda *a, **k: _Resp(status=500))
    section = outbreaks.OutbreaksSection.__new__(outbreaks.OutbreaksSection)
    with pytest.raises(UpstreamHTTPError):
        section.pull()


# ---- theater news ---------------------------------------------------------------

def test_feed_registry_is_valid_and_points_at_real_theaters():
    from worldscope.sections import theater_news
    feeds = theater_news.load_feeds()
    known = {t.id for t in theaters.load()} | {"global"}
    assert len(feeds) >= 50
    assert {f["theater"] for f in feeds} <= known
    assert len({f["url"] for f in feeds}) == len(feeds)
    assert all(f["url"].startswith("https://") and len(f["lang"]) in (2, 3) for f in feeds)
    # the gaps the review named each have at least one outlet
    assert {"sudan", "sahel", "horn", "great_lakes", "myanmar", "caucasus"} <= {
        f["theater"] for f in feeds}


def test_theater_news_keeps_recent_items_and_never_fakes_a_translation(monkeypatch):
    from email.utils import formatdate
    from worldscope.sections import theater_news
    now = 1_795_000_000
    feed_xml = (
        "<?xml version='1.0'?><rss version='2.0'><channel><title>t</title>"
        f"<item><title>Fresh</title><link>https://x.example/1</link><pubDate>{formatdate(now - 3600)}</pubDate></item>"
        f"<item><title>Stale</title><link>https://x.example/2</link><pubDate>{formatdate(now - 9 * 86400)}</pubDate></item>"
        "</channel></rss>").encode()
    monkeypatch.setattr(theater_news.requests, "get", lambda *a, **k: _Resp(feed_xml))
    feed = {"theater": "sudan", "label": "Example", "lang": "ar", "url": "https://x.example/rss"}
    items, problem = theater_news.fetch_feed(feed, now=now)
    assert problem is None and [it["title"] for it in items] == ["Fresh"]

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(theater_news, "load_feeds", lambda: [feed])
    monkeypatch.setattr(theater_news.time, "time", lambda: now)
    section = theater_news.TheaterNewsSection.__new__(theater_news.TheaterNewsSection)
    pulled = section.pull()
    assert pulled[0]["untranslated"] is True and "title_en" not in pulled[0]

    monkeypatch.setattr(theater_news.requests, "get", lambda *a, **k: _Resp(status=503))
    with pytest.raises(UpstreamHTTPError):
        section.pull()
