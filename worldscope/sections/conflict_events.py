"""Conflict incidents by theater, from GDELT's keyless event files.

Fills the hole ACLED left when its credentials stopped working: a geocoded
conflict layer for every theater in ``theaters.yaml``, refreshed from files
anyone can download. See ``lib/gdelt_events.py`` for what the data is and is
not. The filters here were tuned against a day of live data, where the noise
was almost entirely (a) cities outside any conflict, (b) capitals, where a
government being named is coded as fighting, and (c) neutral-toned articles.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import Section, UpstreamHTTPError
from .. import theaters
from ..lib import gdelt_events

# Occupation and blockade codes are dominated by figurative uses.
CODES = {code: label for code, label in gdelt_events.VIOLENT_CODES.items()
         if code not in ("191", "192")}
# At a capital only these are believed: a strike or bombing is an event at a
# place; "fighting in Moscow" is a sentence about the Russian government.
STRIKE_PREFIXES = ("183", "194", "195")
MAX_TONE = -2.0          # GDELT average tone; reports of violence run well below
MIN_OUTLETS = 2
MAX_ITEMS = 400

GEO_URL = "https://www.openstreetmap.org/?mlat={lat:.4f}&mlon={lon:.4f}#map=9/{lat:.4f}/{lon:.4f}"


def select(incidents: list[gdelt_events.Incident]) -> list[tuple[gdelt_events.Incident, theaters.Theater]]:
    """Incidents inside a theater that pass the capital and tone rules."""
    kept = []
    for inc in incidents:
        theater = theaters.locate(inc.lat, inc.lon)
        if theater is None:
            continue
        if inc.rows and inc.tone_sum / inc.rows > MAX_TONE:
            continue
        if theater.is_capital(inc.place) and not inc.code.startswith(STRIKE_PREFIXES):
            continue
        kept.append((inc, theater))
    return kept


class ConflictEventsSection(Section):
    id = "conflict_events"
    title = "Conflict incidents by theater (machine-coded from news, GDELT)"
    emoji = "💥"

    source_id = "gdelt-events"
    source_name = "GDELT Events 2.0 (English and translated)"
    source_url = "https://www.gdeltproject.org/data.html#rawdatafiles"
    source_tier = "aggregator"
    source_license = "GDELT: free for any use with attribution"

    PULL_TIMEOUT_S = 150

    def pull(self) -> list[dict]:
        try:
            batch = gdelt_events.recent_incidents(24, codes=CODES, min_outlets=MIN_OUTLETS)
        except gdelt_events.GdeltEventsUnavailable as exc:
            raise UpstreamHTTPError(str(exc)) from exc
        today = datetime.now(timezone.utc).date().isoformat()
        items = []
        for inc, theater in select(batch.incidents)[:MAX_ITEMS]:
            actors = ", ".join(inc.top_actors)
            languages = "English and translated press" if inc.translated else "English press"
            items.append({
                "id": f"gdelt-incident-{inc.key}",
                "date": inc.day or today,
                "title": f"[{theater.name}] {inc.kind.capitalize()} reported at {inc.place}",
                "url": inc.urls[0],
                "summary": (f"{inc.outlets} outlets ({languages}); actors named: "
                            f"{actors or 'none'}. Machine-coded from news reports, "
                            "not a verified event record."),
                "theater": theater.id,
                "kind": inc.kind,
                "cameo": inc.code,
                "place": inc.place,
                "country": inc.country,
                "latitude": inc.lat,
                "longitude": inc.lon,
                "outlets": inc.outlets,
                "source_urls": inc.urls,
                "map_url": GEO_URL.format(lat=inc.lat, lon=inc.lon),
            })
        return items

    def to_raw_record(self, item: dict, *, today_iso: str) -> dict:
        record = super().to_raw_record(item, today_iso=today_iso)
        extra = dict(record.get("extra") or {})
        for key in ("theater", "kind", "cameo", "place", "country", "latitude",
                    "longitude", "outlets", "source_urls"):
            extra[key] = item.get(key)
        record["extra"] = extra
        return record
