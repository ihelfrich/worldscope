"""Disease outbreak reporting from public health agencies and specialist press.

Replaces ProMED, whose public feed was retired (its section has returned
nothing since 2026-10). WHO Disease Outbreak News stays in ``who_don``; this
adds the regional agencies and two specialist outlets, all public RSS:

  ECDC epidemiological updates, Africa CDC, PAHO, CIDRAP, Outbreak News Today

One dead feed does not fail the section; all of them failing does.
"""
from __future__ import annotations

import re
import time

import feedparser
import requests

from . import Section, UpstreamHTTPError
from ..textutil import strip_html

UA = "worldscope/0.1 (+https://github.com/ihelfrich/worldscope)"

# (label, url, tier, keep every item?). Agency feeds mix outbreak notices with
# conference and policy news, so those are filtered to outbreak terms.
FEEDS = [
    ("ECDC", "https://www.ecdc.europa.eu/en/taxonomy/term/1310/feed", "primary", True),
    ("Africa CDC", "https://africacdc.org/feed/", "primary", False),
    ("PAHO", "https://www.paho.org/en/rss.xml", "primary", False),
    ("CIDRAP", "https://www.cidrap.umn.edu/news/49/rss", "specialist", True),
    ("Outbreak News Today", "https://outbreaknewstoday.substack.com/feed", "specialist", True),
]

OUTBREAK_RE = re.compile(
    r"\b(outbreak|epidemic|cholera|ebola|marburg|mpox|measles|polio|dengue|"
    r"avian|h5n1|influenza|plague|anthrax|meningitis|yellow fever|lassa|"
    r"nipah|mers|covid|diphtheria|chikungunya|zika|rabies|typhoid|"
    r"cases|deaths|alert|emergency|surveillance)\b", re.I)

MAX_AGE_DAYS = 10
PER_FEED = 15


class OutbreaksSection(Section):
    id = "outbreaks"
    title = "Disease outbreaks (ECDC, Africa CDC, PAHO, CIDRAP, Outbreak News Today)"
    emoji = "🦠"

    source_id = "outbreaks-aggregate"
    source_name = "Public-health agency and specialist outbreak feeds"
    source_url = "https://github.com/ihelfrich/worldscope"
    source_tier = "mixed"

    PULL_TIMEOUT_S = 75

    def pull(self) -> list[dict]:
        items: list[dict] = []
        problems: list[str] = []
        answered = 0
        cutoff = time.time() - MAX_AGE_DAYS * 86400
        for label, url, tier, keep_all in FEEDS:
            try:
                resp = requests.get(url, headers={"User-Agent": UA}, timeout=25)
                resp.raise_for_status()
            except requests.RequestException as exc:
                problems.append(f"{label}: {str(exc)[:80]}")
                continue
            entries = feedparser.parse(resp.content).entries
            if not entries:
                problems.append(f"{label}: no entries")
                continue
            answered += 1
            kept = 0
            for entry in entries:
                title = (entry.get("title") or "").strip()
                link = entry.get("link", "")
                if not title or not link:
                    continue
                parsed = entry.get("published_parsed") or entry.get("updated_parsed")
                if parsed and time.mktime(parsed) < cutoff:
                    continue
                summary = strip_html(entry.get("summary", ""))[:300]
                if not keep_all and not OUTBREAK_RE.search(f"{title} {summary}"):
                    continue
                items.append({
                    "id": f"outbreak-{label.lower().replace(' ', '-')}-{link[-80:]}",
                    "date": time.strftime("%Y-%m-%d", parsed) if parsed else "",
                    "title": f"[{label}] {title}",
                    "url": link,
                    "summary": summary,
                    "source_label": label,
                    "source_tier": tier,
                    "topics": ["health", "outbreak"],
                })
                kept += 1
                if kept >= PER_FEED:
                    break
        if answered == 0:
            raise UpstreamHTTPError(
                f"no outbreak feed answered ({problems[0] if problems else 'no feeds'})")
        items.sort(key=lambda it: it["date"], reverse=True)
        return items
