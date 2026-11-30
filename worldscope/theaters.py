"""Theaters: geography the service follows, loaded from ``theaters.yaml``.

A theater has a bounding box (for point data), a set of countries and
keywords (for news), and a list of capitals where machine-coded events are
unreliable. ``locate`` answers "which theater is this point in"; the
per-theater pages are built by ``theater_pages``.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml

CONFIG = Path(__file__).resolve().parent.parent / "theaters.yaml"


@dataclass(frozen=True)
class Theater:
    id: str
    name: str
    bbox: tuple[float, float, float, float]   # west, south, east, north
    countries: frozenset[str]
    capitals: tuple[str, ...]
    keywords: tuple[str, ...]

    def contains(self, lat: float, lon: float) -> bool:
        west, south, east, north = self.bbox
        return south <= lat <= north and west <= lon <= east

    @property
    def area(self) -> float:
        west, south, east, north = self.bbox
        return (east - west) * (north - south)

    def is_capital(self, place: str) -> bool:
        city = place.split(",")[0].strip().lower()
        return any(city == capital.lower() for capital in self.capitals)

    def matches_text(self, text: str) -> bool:
        low = text.lower()
        return any(keyword in low for keyword in self.keywords)


@lru_cache(maxsize=4)
def load(path: Optional[str] = None) -> tuple[Theater, ...]:
    raw = yaml.safe_load(Path(path or CONFIG).read_text(encoding="utf-8")) or {}
    out = []
    for entry in raw.get("theaters", []):
        west, south, east, north = (float(v) for v in entry["bbox"])
        if not (west < east and south < north):
            raise ValueError(f"theater {entry['id']}: bbox must be west, south, east, north")
        out.append(Theater(
            id=str(entry["id"]), name=str(entry["name"]), bbox=(west, south, east, north),
            countries=frozenset(entry.get("countries") or []),
            capitals=tuple(entry.get("capitals") or []),
            keywords=tuple(str(k).lower() for k in entry.get("keywords") or [])))
    ids = [t.id for t in out]
    if len(set(ids)) != len(ids):
        raise ValueError("theater ids must be unique")
    return tuple(out)


def by_id(theater_id: str) -> Optional[Theater]:
    return next((t for t in load() if t.id == theater_id), None)


def locate(lat: float, lon: float) -> Optional[Theater]:
    """The theater a point is in; the smallest box wins where boxes overlap."""
    hits = [t for t in load() if t.contains(lat, lon)]
    return min(hits, key=lambda t: t.area) if hits else None


def for_text(text: str) -> list[Theater]:
    return [t for t in load() if t.matches_text(text)]


def for_country(fips: str) -> list[Theater]:
    return [t for t in load() if fips in t.countries]
