"""GDELT Events 2.0 bulk files: geocoded, machine-coded political violence.

ACLED is the right source for conflict events and stays the preferred one,
but it needs an account and has been unavailable to this pipeline since
2026-06-02. GDELT publishes, every 15 minutes and with no key, one file of
events coded from English news and one coded from machine-translated news in
65 other languages. Each row is one (actor, action, place) triple with a CAMEO
action code, coordinates and the article it came from.

The coding is automatic and noisy: a car crash can be coded as "use of
military force". Two things make it usable:

- only specific violent codes are kept, never the generic catch-alls
  (CAMEO 180 and 190), and only rows located at a city or province;
- rows are merged into incidents by place and day, and an incident is kept
  only when several different outlets produced it.

What comes out is "several outlets reported violence of this kind at this
place", not a verified event with a fatality count.
"""
from __future__ import annotations

import io
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests

BASE = "https://data.gdeltproject.org/gdeltv2"
UA = "worldscope/0.1 (+https://github.com/ihelfrich/worldscope)"

# CAMEO event codes kept, with the label shown to readers.
VIOLENT_CODES = {
    "183": "bombing", "1831": "suicide bombing", "1832": "vehicle bombing",
    "1833": "roadside bombing", "1834": "location bombing",
    "185": "assassination attempt", "186": "assassination",
    "191": "blockade", "192": "occupation of territory",
    "193": "small-arms fighting", "194": "artillery or tank fire",
    "195": "air strike", "1951": "air strike", "1952": "drone strike",
    "196": "ceasefire violation",
    "200": "mass violence", "201": "mass expulsion", "202": "mass killing",
    "203": "ethnic cleansing", "204": "weapons of mass destruction",
}
PROTEST_CODES = {
    "141": "demonstration", "143": "strike or boycott", "144": "blockade protest",
    "145": "violent protest or riot",
}
# ActionGeo_Type: 3 US city, 4 world city, 5 world province. Country-level
# rows (1) and US-state rows (2) only say where the article is about.
PRECISE_GEO = {"3", "4", "5"}

_lock = threading.Lock()
_cache: dict[tuple, "EventBatch"] = {}


class GdeltEventsUnavailable(Exception):
    """No event file could be downloaded."""


@dataclass
class Incident:
    """Reports of one kind of violence at one place on one day."""
    day: str                     # YYYY-MM-DD
    kind: str                    # label of the most frequent code
    code: str
    place: str
    country: str                 # FIPS 10-4 code
    lat: float
    lon: float
    domains: set[str] = field(default_factory=set)
    urls: list[str] = field(default_factory=list)
    actors: dict[str, int] = field(default_factory=dict)
    rows: int = 0
    translated: bool = False     # at least one report came from non-English news
    tone_sum: float = 0.0

    @property
    def outlets(self) -> int:
        return len(self.domains)

    @property
    def key(self) -> str:
        return f"{self.day}|{self.lat:.2f}|{self.lon:.2f}|{self.code[:2]}"

    @property
    def top_actors(self) -> list[str]:
        ranked = sorted(self.actors.items(), key=lambda kv: -kv[1])
        return [name for name, _ in ranked[:3]]


@dataclass
class EventBatch:
    incidents: list[Incident]
    files_ok: int
    files_tried: int
    rows_kept: int
    errors: list[str] = field(default_factory=list)


def parse_row(line: str, codes: dict[str, str]) -> dict | None:
    """One export row as a dict, or None when it is not a kept, located event."""
    f = line.split("\t")
    if len(f) < 61:
        return None
    code = f[26]
    if code not in codes or f[51] not in PRECISE_GEO:
        return None
    try:
        lat, lon = float(f[56]), float(f[57])
        day = datetime.strptime(f[1], "%Y%m%d").date().isoformat()
    except ValueError:
        return None
    url = f[60].strip()
    if not url.startswith("http"):
        return None
    try:
        tone = float(f[34])
    except ValueError:
        tone = 0.0
    return {
        "day": day, "code": code, "kind": codes[code],
        "place": f[52].strip(), "country": f[53].strip(),
        "lat": lat, "lon": lon, "url": url,
        "domain": (urlparse(url).netloc or "").lower().removeprefix("www."),
        "actors": [a.strip().title() for a in (f[6], f[16]) if a.strip()],
        "tone": tone,
    }


def _slots(now: datetime, hours: float, step_min: int) -> list[str]:
    t = now.replace(second=0, microsecond=0)
    t -= timedelta(minutes=t.minute % 15 + 15)   # newest file surely published
    out = []
    while t > now - timedelta(hours=hours):
        out.append(t.strftime("%Y%m%d%H%M%S"))
        t -= timedelta(minutes=step_min)
    return out


def _download(stamp: str, translated: bool, timeout: float) -> list[str]:
    name = f"{stamp}.translation.export.CSV.zip" if translated else f"{stamp}.export.CSV.zip"
    resp = requests.get(f"{BASE}/{name}", headers={"User-Agent": UA}, timeout=timeout)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
        return z.read(z.namelist()[0]).decode("utf-8", "replace").splitlines()


def merge(rows: list[tuple[dict, bool]], *, min_outlets: int,
          since: str | None = None) -> list[Incident]:
    """Merge rows into incidents and keep those ``min_outlets`` outlets reported.

    Rows merge when they share a day, a violence family (the first two digits
    of the code) and a place to about a kilometre. ``since`` drops incidents
    dated earlier: articles often restate events from days or years before.
    """
    grouped: dict[str, Incident] = {}
    code_counts: dict[str, dict[str, int]] = {}
    for row, translated in rows:
        if since and row["day"] < since:
            continue
        key = f"{row['day']}|{row['lat']:.2f}|{row['lon']:.2f}|{row['code'][:2]}"
        inc = grouped.get(key)
        if inc is None:
            inc = grouped[key] = Incident(
                day=row["day"], kind=row["kind"], code=row["code"], place=row["place"],
                country=row["country"], lat=row["lat"], lon=row["lon"])
            code_counts[key] = {}
        inc.rows += 1
        inc.tone_sum += row["tone"]
        inc.translated = inc.translated or translated
        if row["domain"] not in inc.domains:
            inc.domains.add(row["domain"])
            if len(inc.urls) < 5:
                inc.urls.append(row["url"])
        for actor in row["actors"]:
            inc.actors[actor] = inc.actors.get(actor, 0) + 1
        counts = code_counts[key]
        counts[row["code"]] = counts.get(row["code"], 0) + 1
    out = []
    for key, inc in grouped.items():
        if inc.outlets < min_outlets:
            continue
        inc.code = max(code_counts[key].items(), key=lambda kv: kv[1])[0]
        inc.kind = (VIOLENT_CODES | PROTEST_CODES).get(inc.code, inc.kind)
        out.append(inc)
    out.sort(key=lambda i: (i.outlets, i.rows), reverse=True)
    return out


def recent_incidents(hours: float = 24, *, codes: dict[str, str] | None = None,
                     min_outlets: int = 3, max_age_days: int = 2,
                     now: datetime | None = None, timeout: float = 40.0,
                     workers: int = 6, step_min: int = 15) -> EventBatch:
    """Incidents from the last ``hours`` of English and translated event files."""
    codes = codes or VIOLENT_CODES
    now = now or datetime.now(timezone.utc)
    key = (int(hours * 60), now.strftime("%Y%m%d%H"), tuple(sorted(codes)), min_outlets)
    with _lock:
        if key in _cache:
            return _cache[key]
    jobs = [(stamp, translated) for stamp in _slots(now, hours, step_min)
            for translated in (False, True)]
    errors: list[str] = []
    rows: list[tuple[dict, bool]] = []
    ok = 0

    def fetch(job):
        stamp, translated = job
        try:
            return translated, _download(stamp, translated, timeout)
        except Exception as exc:   # a late or missing file is normal
            errors.append(f"{stamp}{'.translation' if translated else ''}: {str(exc)[:80]}")
            return None

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gdeltevents") as pool:
        for result in pool.map(fetch, jobs):
            if result is None:
                continue
            ok += 1
            translated, lines = result
            for line in lines:
                row = parse_row(line, codes)
                if row is not None:
                    rows.append((row, translated))
    if ok == 0:
        raise GdeltEventsUnavailable(
            f"no event file downloaded ({len(jobs)} tried; {errors[0] if errors else 'unknown'})")
    since = (now - timedelta(days=max_age_days)).date().isoformat()
    batch = EventBatch(merge(rows, min_outlets=min_outlets, since=since),
                       ok, len(jobs), len(rows), errors)
    with _lock:
        _cache[key] = batch
    return batch


def clear_cache() -> None:
    with _lock:
        _cache.clear()
