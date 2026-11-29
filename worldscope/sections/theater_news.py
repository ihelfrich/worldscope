"""Local and regional reporting for every theater, from ``feeds.yaml``.

The international section is mostly English-language flagships; before this
there was no outlet at all from Sudan, the Sahel, the Horn, eastern Congo,
Myanmar, Syria, Iraq, Yemen, Afghanistan, the Caucasus, Taiwan, Venezuela or
Haiti. This section reads outlets based in or dedicated to each theater, in
whatever language they publish.

Non-English headlines go through ``lib.translate``. Without a credential
they are kept in the original and marked ``untranslated``; nothing is ever
labelled a translation that is not one.

    python -m worldscope.sections.theater_news --check    # test every feed
"""
from __future__ import annotations

import hashlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import feedparser
import requests
import yaml

from . import Section, UpstreamHTTPError
from ._util import slug as _slug
from ..lib.translate import translate_item_titles
from ..textutil import strip_html

CONFIG = Path(__file__).resolve().parent.parent.parent / "feeds.yaml"
UA = "worldscope/0.1 (+https://github.com/ihelfrich/worldscope)"
LOOKBACK_DAYS = 2
PER_FEED = 25
TRANSLATE_PER_LANGUAGE = 80


def load_feeds(path: Path | None = None) -> list[dict]:
    raw = yaml.safe_load((path or CONFIG).read_text(encoding="utf-8")) or {}
    feeds = []
    for theater, entries in (raw.get("feeds") or {}).items():
        for entry in entries or []:
            feeds.append({"theater": str(theater), "label": str(entry["label"]),
                          "lang": str(entry.get("lang", "en")), "url": str(entry["url"])})
    return feeds


def fetch_feed(feed: dict, *, now: float | None = None) -> tuple[list[dict], str | None]:
    """(items, problem). ``problem`` is None when the feed answered."""
    now = now or time.time()
    try:
        resp = requests.get(feed["url"], headers={"User-Agent": UA}, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return [], f"{type(exc).__name__}: {str(exc)[:80]}"
    entries = feedparser.parse(resp.content).entries
    if not entries:
        return [], "no entries"
    items = []
    for entry in entries:
        title = strip_html(entry.get("title") or "").strip()
        link = entry.get("link", "")
        if not title or not link:
            continue
        parsed = entry.get("published_parsed") or entry.get("updated_parsed")
        if parsed:
            age = now - time.mktime(parsed)
            if age > LOOKBACK_DAYS * 86400:
                continue
            day = time.strftime("%Y-%m-%d", parsed)
        else:
            day = time.strftime("%Y-%m-%d", time.gmtime(now))
        items.append({
            "id": hashlib.sha1(f"{feed['label']}|{link}".encode()).hexdigest(),
            "date": day,
            "date_estimated": parsed is None,
            "title": title[:300],
            "url": link,
            "summary": strip_html(entry.get("summary", ""))[:400],
            "theater": feed["theater"],
            "source_label": feed["label"],
            "source_lang": feed["lang"],
        })
        if len(items) >= PER_FEED:
            break
    return items, None


class TheaterNewsSection(Section):
    id = "theater_news"
    title = "Local and regional reporting by theater"
    emoji = "📰"

    source_id = "theater-news-aggregate"
    source_name = "Local and regional outlets by theater"
    source_url = "https://github.com/ihelfrich/worldscope"
    source_tier = "mainstream_independent"
    source_license = "varies-per-feed"
    attribution_required = True
    attribution_text = "Per-feed attribution preserved; headlines and excerpts under fair use."

    PULL_TIMEOUT_S = 240
    MAX_WORKERS = 16

    def pull(self) -> list[dict]:
        feeds = load_feeds()
        items: list[dict] = []
        dead: list[str] = []
        with ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as pool:
            for feed, (got, problem) in zip(feeds, pool.map(fetch_feed, feeds)):
                if problem:
                    dead.append(f"{feed['label']}: {problem}")
                items.extend(got)
        if feeds and len(dead) == len(feeds):
            raise UpstreamHTTPError(f"no theater feed answered ({dead[0]})")
        if dead:
            print(f"[theater_news] {len(dead)} of {len(feeds)} feeds did not answer: "
                  + "; ".join(dead[:6]), file=sys.stderr)

        by_lang: dict[str, list[dict]] = {}
        for it in items:
            if it["source_lang"] != "en":
                by_lang.setdefault(it["source_lang"], []).append(it)
        for lang, group in by_lang.items():
            translate_item_titles(group, lang, purpose=f"translate:theater_news:{lang}",
                                  limit=TRANSLATE_PER_LANGUAGE)
        items.sort(key=lambda it: it["date"], reverse=True)
        return items

    def to_raw_record(self, item: dict, *, today_iso: str) -> dict:
        record = super().to_raw_record(item, today_iso=today_iso)
        record["source_id"] = f"theater-news:{_slug(item.get('source_label', ''))}"
        record["original_lang"] = item.get("source_lang", "en")
        extra = dict(record.get("extra") or {})
        for key in ("theater", "source_label", "title_en", "title_original", "untranslated"):
            if item.get(key) is not None:
                extra[key] = item[key]
        record["extra"] = extra
        return record


def _check() -> int:
    """Fetch every configured feed once and report the ones that fail."""
    feeds = load_feeds()
    bad = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        for feed, (got, problem) in zip(feeds, pool.map(fetch_feed, feeds)):
            status = problem or f"{len(got)} recent items"
            if problem:
                bad += 1
            print(f"{'FAIL' if problem else 'ok  '} {feed['theater']:<16} {feed['lang']:<3} "
                  f"{feed['label']:<32} {status}")
    print(f"{len(feeds) - bad} of {len(feeds)} feeds answered")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(_check() if "--check" in sys.argv else 0)
