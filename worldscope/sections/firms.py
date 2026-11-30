"""
firms.py — NASA FIRMS VIIRS active-fire detections filtered to
conflict-adjacent and infrastructure-adjacent bounding boxes.

FIRMS exposes near-real-time (~3h latency) active-fire pixels from
the VIIRS instrument on Suomi NPP and NOAA-20/21. We don't want every
brushfire in the world; we want the small set that matters for
geopolitical reasoning:

  - Front-line zones (Ukraine east, Gaza/Lebanon border, Sudan, DRC east)
  - Strategic infrastructure (Russian refineries west of the Urals,
    Iranian oil terminals, Saudi/UAE oil patch, Strait of Hormuz)
  - Choke points (Suez, Bab-el-Mandeb, Hormuz, Malacca)
  - Korean DMZ

We query the FIRMS area-CSV endpoint per box, last 1-2 days, VIIRS only
(higher resolution than MODIS). Each detection becomes one item with
lat/lon/brightness/confidence/satellite + the named zone it fell in.

Requires FIRMS_MAP_KEY env. Register at
https://firms.modaps.eosdis.nasa.gov/api/map_key/
"""
from __future__ import annotations

import csv
import io
import os
import time
from datetime import datetime, timezone
from typing import Any

import requests

from . import Section, UpstreamAuthError, UpstreamHTTPError
from .. import theaters

# Bounding boxes: (name, west, south, east, north). FIRMS expects
# west,south,east,north as the area string.
ZONES: list[tuple[str, float, float, float, float]] = [
    ("Ukraine front (east+south)", 35.0, 46.0, 41.5, 51.5),
    ("Gaza + southern Lebanon", 34.2, 31.2, 36.0, 34.0),
    ("Syria",                   35.5, 32.0, 42.5, 37.5),
    ("Iraq",                    38.5, 29.0, 48.8, 37.5),
    ("Yemen + Red Sea",         42.0, 12.0, 53.5, 19.0),
    ("Iran oil terminals (south)", 47.0, 25.0, 56.5, 30.5),
    ("Sudan + Darfur",          22.0, 9.0, 39.0, 22.5),
    ("Eastern DRC + Great Lakes", 27.0, -5.0, 31.5, 2.0),
    ("Russian refineries (west of Urals)", 36.0, 46.0, 60.0, 60.0),
    ("Korean DMZ",              125.5, 37.5, 129.5, 39.0),
    ("Strait of Hormuz",        54.5, 24.5, 58.5, 27.5),
    ("Sahel (Mali/Burkina/Niger)", -8.0, 11.5, 8.0, 16.5),
    ("Myanmar",                 92.0, 9.5, 102.0, 28.5),
]

ENDPOINT = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
SOURCE = "VIIRS_SNPP_NRT"  # VIIRS S-NPP near-real-time; 375m pixels

# Public, keyless, whole-world last-24h files (one per satellite).
PUBLIC_BASE = "https://firms.modaps.eosdis.nasa.gov/data/active_fire"
PUBLIC_FILES = (
    "noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv",
    "noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv",
    "suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Global_24h.csv",
)
PUBLIC_UA = "worldscope/0.1 (+https://github.com/ihelfrich/worldscope)"
INFRASTRUCTURE_ZONES = {"Russian refineries (west of Urals)", "Strait of Hormuz",
                        "Iran oil terminals (south)"}
CLUSTER_DEG = 0.05        # ~5 km
CLUSTERS_PER_ZONE = 25


def zone_for(lat: float, lon: float) -> str | None:
    """The named zone a detection falls in.

    Infrastructure boxes first (a refinery fire should not be counted as
    theater burning), then the theater, then the remaining boxes above.
    """
    def boxed(names):
        for name, west, south, east, north in ZONES:
            if name in names and south <= lat <= north and west <= lon <= east:
                return name
        return None

    hit = boxed(INFRASTRUCTURE_ZONES)
    if hit:
        return hit
    theater = theaters.locate(lat, lon)
    if theater:
        return theater.name
    return boxed({name for name, *_ in ZONES} - INFRASTRUCTURE_ZONES)
UA = "worldscope/0.1 (+https://github.com/ihelfrich/worldscope)"


class FirmsSection(Section):
    id = "firms"
    title = "Active fires near conflict zones (NASA FIRMS / VIIRS)"
    emoji = "🔥"

    PULL_TIMEOUT_S = 90
    DAY_RANGE = 1     # last 24h
    MIN_CONFIDENCE = {"nominal", "n", "high", "h"}  # drop low-confidence
    THROTTLE_S = 1.0

    def _zone_url(self, key: str, west: float, south: float, east: float, north: float) -> str:
        area = f"{west},{south},{east},{north}"
        return f"{ENDPOINT}/{key}/{SOURCE}/{area}/{self.DAY_RANGE}"

    def pull(self) -> list[dict]:
        key = os.environ.get("FIRMS_MAP_KEY")
        if not key:
            return self._pull_public()
        try:
            return self._pull_keyed(key)
        except (UpstreamAuthError, UpstreamHTTPError) as exc:
            print(f"[firms] keyed API failed ({exc}); using the public 24h files")
            return self._pull_public()

    # ---- public files: no key ------------------------------------------------

    def _pull_public(self) -> list[dict]:
        """Global last-24h detections from NASA's public CSV files.

        Whole-world files, so every theater is covered, not only the boxes
        above. Detections are merged into ~5 km clusters and the strongest
        clusters per zone are kept, with one summary item per zone carrying the
        day's totals for baselining.
        """
        clusters: dict[tuple[str, int, int], dict] = {}
        totals: dict[str, dict] = {}
        answered, problems = 0, []
        for name in PUBLIC_FILES:
            try:
                resp = requests.get(f"{PUBLIC_BASE}/{name}", headers={"User-Agent": PUBLIC_UA},
                                    timeout=60)
            except requests.RequestException as exc:
                problems.append(f"{name}: {str(exc)[:80]}")
                continue
            text = resp.text if resp.status_code == 200 else ""
            if "latitude" not in text[:200].lower():
                problems.append(f"{name}: HTTP {resp.status_code}")
                continue
            rows = 0
            for row in csv.DictReader(io.StringIO(text)):
                rows += 1
                conf = (row.get("confidence") or "").strip().lower()
                if conf and conf not in self.MIN_CONFIDENCE:
                    continue
                try:
                    lat, lon = float(row["latitude"]), float(row["longitude"])
                    frp = float(row.get("frp") or 0)
                except (KeyError, ValueError):
                    continue
                zone = zone_for(lat, lon)
                if zone is None:
                    continue
                total = totals.setdefault(zone, {"detections": 0, "frp": 0.0})
                total["detections"] += 1
                total["frp"] += frp
                cell = (zone, round(lat / CLUSTER_DEG), round(lon / CLUSTER_DEG))
                cluster = clusters.get(cell)
                if cluster is None:
                    cluster = clusters[cell] = {
                        "zone": zone, "lat": lat, "lon": lon, "frp": 0.0, "peak": 0.0,
                        "detections": 0, "satellites": set(),
                        "acq_date": row.get("acq_date", ""), "acq_time": row.get("acq_time", "")}
                cluster["detections"] += 1
                cluster["frp"] += frp
                cluster["satellites"].add(row.get("satellite", ""))
                if frp > cluster["peak"]:
                    cluster.update(peak=frp, lat=lat, lon=lon,
                                   acq_date=row.get("acq_date", ""),
                                   acq_time=row.get("acq_time", ""))
            # S-NPP's public file has been header-only since late 2026; an
            # empty file is not an answer about fires.
            if rows:
                answered += 1
            else:
                problems.append(f"{name}: no rows")
        if answered == 0:
            raise UpstreamHTTPError(
                f"FIRMS public files unavailable ({problems[0] if problems else 'no files'})")

        items: list[dict] = []
        day = datetime.now(timezone.utc).date().isoformat()
        for zone, total in sorted(totals.items()):
            items.append({
                "id": f"firms-zone-{zone}-{day}",
                "date": day,
                "title": (f"[{zone}] {total['detections']} VIIRS fire detections in 24h "
                          f"(total FRP {total['frp']:.0f} MW)"),
                "url": "https://firms.modaps.eosdis.nasa.gov/map/",
                "summary": "Zone total for baselining; nominal- and high-confidence detections.",
                "zone": zone, "zone_summary": True,
                "detections": total["detections"], "frp": round(total["frp"], 1),
            })
        per_zone: dict[str, list[dict]] = {}
        for cluster in clusters.values():
            per_zone.setdefault(cluster["zone"], []).append(cluster)
        for zone, group in per_zone.items():
            group.sort(key=lambda c: c["frp"], reverse=True)
            for c in group[:CLUSTERS_PER_ZONE]:
                lat, lon = c["lat"], c["lon"]
                sats = "/".join(sorted(s for s in c["satellites"] if s))
                items.append({
                    "id": f"firms-{zone}-{c['acq_date']}-{lat:.2f}-{lon:.2f}",
                    "date": c["acq_date"] or day,
                    "title": (f"[{zone}] Fire cluster at {lat:.3f}, {lon:.3f} "
                              f"({c['detections']} detections, FRP {c['frp']:.0f} MW)"),
                    "url": f"https://firms.modaps.eosdis.nasa.gov/usfs/map/#d:24hrs;@{lon:.3f},{lat:.3f},9z",
                    "summary": f"sat {sats} · peak {c['peak']:.0f} MW · acquired {c['acq_date']} {c['acq_time']}Z",
                    "zone": zone,
                    "latitude": lat,
                    "longitude": lon,
                    "frp": round(c["frp"], 1),
                    "confidence": "nominal+",
                    "satellite": sats,
                    "detections": c["detections"],
                    "acq_datetime": f"{c['acq_date']}T{c['acq_time']}Z",
                })
        return items

    # ---- keyed area API --------------------------------------------------------

    def _pull_keyed(self, key: str) -> list[dict]:
        items: list[dict] = []
        answered, problems = 0, []
        for zone, w, s, e, n in ZONES:
            url = self._zone_url(key, w, s, e, n)
            try:
                resp = requests.get(url, headers={"User-Agent": UA}, timeout=30)
                text = resp.text if resp.status_code == 200 else ""
                # FIRMS returns CSV with header. If quota exceeded or
                # invalid key, the body is an HTML/text error page.
                if "latitude" not in text[:200].lower():
                    problems.append(f"HTTP {resp.status_code}: {(resp.text or '').strip()[:100]}")
                    time.sleep(self.THROTTLE_S)
                    continue
                answered += 1
                reader = csv.DictReader(io.StringIO(text))
                for row in reader:
                    conf = (row.get("confidence") or "").strip().lower()
                    if conf and conf not in self.MIN_CONFIDENCE:
                        continue
                    try:
                        lat = float(row["latitude"])
                        lon = float(row["longitude"])
                    except (KeyError, ValueError):
                        continue
                    brightness = row.get("bright_ti4") or row.get("brightness", "")
                    frp = row.get("frp", "")  # fire radiative power, MW
                    acq_date = row.get("acq_date", "")
                    acq_time = row.get("acq_time", "")
                    sat = row.get("satellite", "")
                    items.append({
                        "id": f"firms-{zone}-{acq_date}-{acq_time}-{lat:.3f}-{lon:.3f}",
                        "date": acq_date,
                        "title": f"[{zone}] VIIRS fire detection at {lat:.3f}, {lon:.3f} (FRP {frp} MW, conf {conf})",
                        "url": f"https://firms.modaps.eosdis.nasa.gov/usfs/map/#d:24hrs;@{lon:.3f},{lat:.3f},9z",
                        "summary": f"sat {sat} · brightness {brightness} K · acquired {acq_date} {acq_time}Z",
                        "zone": zone,
                        "latitude": lat,
                        "longitude": lon,
                        "frp": frp,
                        "confidence": conf,
                        "satellite": sat,
                        "acq_datetime": f"{acq_date}T{acq_time}Z",
                    })
            except Exception as exc:
                problems.append(str(exc)[:100])
            time.sleep(self.THROTTLE_S)
        if answered == 0:
            detail = problems[0] if problems else "no zones queried"
            if any(w in detail.lower() for w in ("invalid", "map_key", "unauthor", "forbidden")):
                raise UpstreamAuthError(f"FIRMS rejected FIRMS_MAP_KEY for every zone ({detail})")
            raise UpstreamHTTPError(f"FIRMS failed for every zone ({detail})")
        # Sort by FRP desc (most intense first), then by zone
        def frp_num(it: dict) -> float:
            try:
                return float(it.get("frp") or 0)
            except ValueError:
                return 0.0
        items.sort(key=lambda it: (frp_num(it), it.get("acq_datetime", "")), reverse=True)
        return items
