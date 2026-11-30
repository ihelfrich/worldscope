"""site_builder.py: generate per-section drill-down pages.

The Pages site has historically published only the synthesized daily brief
plus a downloadable zip. The lake holds ~5,000 raw records/day across 24
sections and the brief surfaces maybe 50 of them. Everything else is visible
only if a reader downloads the zip and grep-s the raw JSON.

This module generates browsable per-section pages so the reader can drill
from the brief's prose down to the actual records that fed it:

  dist/sections/index.html                            list of sections + latest counts
  dist/sections/<section_id>/index.html               per-section archive of all dates
  dist/sections/<section_id>/<date>.html              all records for that section/date
                                                       with source links, original text,
                                                       and entity tags

Visual design is delivered by the compiled Tailwind stylesheet at
/dist/assets/tailwind.css (built from assets/src/tailwind.input.css via the
npm `build:css` script). This module emits semantic markup; it does NOT ship
its own CSS.

Run via: python -m worldscope.site_builder --out dist
"""
from __future__ import annotations

import argparse
import html
import json
import re
from collections import Counter, defaultdict
from datetime import date as _date, datetime as _dt
from pathlib import Path
from urllib.parse import quote as _urlquote

REPO = Path(__file__).resolve().parent.parent
LAKE = REPO / "lake" / "sections"

# The Pages base URL for sitemap + Open Graph canonical links.
PAGES_BASE = "https://ihelfrich.github.io/worldscope"

# Pretty-print section IDs as titles. snake_case to Title Case + a few overrides
# for tighter naming.
PRETTY_NAMES = {
    "acled": "ACLED Conflict Events",
    "billionaires": "Billionaires",
    "chinese_internal": "Chinese Domestic Press",
    "commentary": "Commentary",
    "conflict": "Conflict & Unrest",
    "congressional_trades": "Congressional Trades",
    "courtlistener": "CourtListener",
    "epss": "EPSS Exploit Prediction",
    "federal_register": "Federal Register",
    "firms": "NASA FIRMS Fires",
    "forecasts": "Prediction Markets",
    "foreign_news": "Foreign News",
    "theater_news": "Local Reporting by Theater",
    "form4": "SEC Form 4 Insider Trades",
    "gdacs": "GDACS Disaster Alerts",
    "local_news": "Local News",
    "macro": "Macro Indicators",
    "markets": "US Markets",
    "markets_global": "Global Markets",
    "mediacloud": "MediaCloud",
    "paper_bet_placement": "Paper-Bet Placement",
    "paper_bets": "Paper Bets",
    "people": "People Watch",
    "political_figures": "Political Figures",
    "promed": "ProMED Outbreaks",
    "outbreaks": "Disease Outbreaks",
    "conflict_events": "Conflict Incidents by Theater",
    "reliefweb": "ReliefWeb",
    "russian_internal": "Russian Press",
    "sanctions": "Sanctions",
    "sanctions_procurement": "Sanctions & Procurement",
    "state_bills": "State Legislation",
    "state_news": "State News",
    "tech_news": "Tech News",
    "ukrainian_internal": "Ukrainian Press",
    "usgs_quakes": "USGS Earthquakes",
    "weather": "Weather & Hazards",
    "who_don": "WHO Disease Outbreak News",
    "wikidata_changes": "Wikidata Leader Edits",
    "cisa_kev": "CISA Known Exploited Vulnerabilities",
    "fec": "FEC Campaign Finance",
    "gdelt_gkg": "GDELT Global Knowledge Graph",
    "gdelt_regions": "GDELT Regional Tone",
    "us_nmtc": "US New Markets Tax Credit",
    "vip_flights": "VIP Aircraft Tracking",
    "ukraine_theater": "Ukraine Theater",
}


SECTION_DESCRIPTIONS = {
    "federal_register": "Executive orders, federal rules, and presidential documents",
    "macro": "FRED macro indicators",
    "markets": "US equity, FX, and Treasury markets",
    "markets_global": "Global indices, sovereign bond yields, and commodities",
    "billionaires": "Forbes real-time billionaire net-worth changes",
    "people": "Wikidata changes for tracked public figures",
    "sanctions": "OFAC SDN list and EU/UK sanctions designations",
    "sanctions_procurement": "OFAC + DSCA + FARA + USASpending + CFIUS aggregator",
    "courtlistener": "Federal and state civil/criminal court filings",
    "form4": "SEC Form 4 insider trade filings",
    "fec": "Federal Election Commission campaign finance",
    "congressional_trades": "STOCK Act PTRs via Quiver Quantitative",
    "political_figures": "613-figure US political watchlist with anomaly scoring",
    "gdelt_regions": "GDELT GKG regional tone and theme aggregation",
    "gdelt_gkg": "GDELT GKG themes, entities, and tone",
    "mediacloud": "Global media volume tracking",
    "conflict": "Conflict events and security incidents",
    "acled": "ACLED Armed Conflict Location and Event Data",
    "firms": "NASA FIRMS thermal anomaly detections",
    "vip_flights": "Government aircraft tracking (ADS-B)",
    "promed": "ProMED disease outbreak reports",
    "outbreaks": "ECDC, Africa CDC, PAHO, CIDRAP and Outbreak News Today",
    "conflict_events": "GDELT Events 2.0, machine-coded conflict incidents (not verified)",
    "cisa_kev": "CISA Known Exploited Vulnerabilities catalog",
    "wikidata_changes": "Wikidata edits for tracked entities",
    "reliefweb": "ReliefWeb humanitarian situation reports",
    "forecasts": "Polymarket + Kalshi + PredictIt + Manifold prediction markets",
    "commentary": "Curated economist + analyst substack feed",
    "weather": "NOAA NWS active alerts + SPC outlooks + USGS quakes + NHC tropical",
    "state_news": "67 feeds across 50 US states + DC",
    "state_bills": "OpenStates state legislation aggregator",
    "local_news": "St. Louis + Atlanta hyperlocal",
    "theater_news": "60 local and regional outlets across 14 theaters, 14 languages",
    "foreign_news": "37 countries, multi-tier foreign-language and English-language",
    "chinese_internal": "Chinese-language domestic press with Claude translation",
    "russian_internal": "Russian-language press: state + business + in-exile",
    "ukrainian_internal": "Ukrainian press: national + Kyiv-local + government",
    "ukraine_theater": "Total-theater monitoring: ACLED + FIRMS + DeepStateMap + OSINT",
    "paper_bets": "Paper-betting prediction-market simulation (no real money)",
    "paper_bet_placement": "Daily paper-bet placement decisions",
    "epss": "FIRST EPSS: probability each CVE is exploited in the next 30 days",
    "gdacs": "UN/EC Global Disaster Alert and Coordination System alerts",
    "tech_news": "Technology press: AI, chips, security, platforms",
    "usgs_quakes": "USGS significant earthquakes worldwide",
    "who_don": "World Health Organization Disease Outbreak News",
}

# Section status from the daily run report, in the same plain words the
# automated brief uses, so a reader can see a source is down from its card.
_STATUS_WORDS = {
    "MissingCredential": "no key", "UpstreamAuthError": "credential rejected",
    "FeedRetired": "feed retired", "UpstreamSchemaError": "format changed upstream",
    "UpstreamParseError": "unreadable response", "UpstreamHTTPError": "upstream down",
    "PullTimeout": "timed out",
}


def section_status(run_report: dict, sid: str) -> tuple[str, str]:
    """(css class, label) for a section from the run report; ("", "") if unknown.
    Class names are written out in full so Tailwind's content scan keeps them."""
    e = (run_report.get("sections") or {}).get(sid)
    if not isinstance(e, dict):
        return "", ""
    state, etype = e.get("state"), e.get("error_type")
    if state == "fresh":
        return "ws-status-ok", "fresh"
    if state == "fresh_empty":
        return "ws-status-ok", "fresh · quiet day"
    if state == "carry_forward" and not etype:
        return "ws-status-held", f"carried from {e.get('source_date') or 'earlier'}"
    if etype in _STATUS_WORDS:
        return "ws-status-bad", _STATUS_WORDS[etype]
    return "ws-status-bad", (state or "unknown").replace("_", " ")


def _load_run_report() -> dict:
    try:
        return json.loads((REPO / "dist" / "run_report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pretty_section(sid: str) -> str:
    if sid in PRETTY_NAMES:
        return PRETTY_NAMES[sid]
    return sid.replace("_", " ").title()


def safe_url(url: str) -> str:
    """Return url if it has an http(s) scheme, else return empty string.

    Defends against javascript:/data:/file: hrefs sneaking in through source
    data. Also rejects Google News RSS proxy URLs because they return raw XML
    to the browser rather than redirecting to the article.
    """
    if not url:
        return ""
    u = url.strip().lower()
    if not (u.startswith("http://") or u.startswith("https://")):
        return ""
    if "news.google.com/rss/" in u:
        return ""
    return url


def safe_path_segment(s: str) -> str:
    """URL-encode a path segment so quotes/spaces/reserved chars don't break
    links or inject attributes."""
    return _urlquote(s, safe="")


def is_stub_record(rec: dict) -> bool:
    """Return True for political-figures-style 'incumbent not verified'
    stubs that pollute the user-facing display."""
    title = (rec.get("title") or rec.get("original_text") or "").lower()
    if "[stub]" in title or "incumbent not verified" in title:
        return True
    if "slot reserved" in title:
        return True
    return False


def normalize_entities(raw) -> list[str]:
    """Coerce the entities field into a clean list of short strings."""
    if not raw:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str):
            out.append(item[:80])
        elif isinstance(item, dict):
            cn = item.get("canonical_name") or item.get("name") or item.get("id")
            if cn:
                out.append(str(cn)[:80])
    return out


def safe_extra(rec: dict) -> dict:
    extra = rec.get("extra")
    return extra if isinstance(extra, dict) else {}


def _navbar(base: str = "") -> str:
    """daisyUI-style navbar with mobile collapse driven by Alpine.js.

    `base` is the relative-URL prefix from the current page to dist/ (e.g.
    "../../" for /sections/<id>/<date>.html, "../" for /sections/<id>/, etc.).
    """
    return f"""<header class="ws-navbar" x-data="{{ open: false }}">
  <div class="mx-auto max-w-7xl px-5 lg:px-8 flex items-center gap-6 py-3">
    <a href="{base}index.html" class="ws-brand text-sm">WORLDSCOPE</a>
    <nav class="hidden lg:flex items-center gap-5 text-sm font-sans" aria-label="Primary">
      <a href="{base}index.html">Today</a>
      <a href="{base}theaters/">Theaters</a>
      <a href="{base}threads/">Threads</a>
      <a href="{base}research/">Research</a>
      <a href="{base}sections/">Sections</a>
      <a href="{base}briefings/">Archive</a>
      <a href="{base}search/">Search</a>
    </nav>
    <div class="flex-1"></div>
    <a class="hidden lg:inline-block text-xs text-mist hover:text-white pl-4 ml-2 border-l border-white/20"
       href="https://ihelfrich.github.io/" target="_blank" rel="noopener noreferrer"
       aria-label="Personal hub (opens in new tab)">helfrich.github.io →</a>
    <button type="button" class="ws-mobile-toggle" @click="open = !open"
            :aria-expanded="open.toString()" aria-controls="ws-mobile-menu"
            aria-label="Toggle navigation">
      <svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24"
           fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
           stroke-linejoin="round" x-show="!open" aria-hidden="true">
        <line x1="3" y1="6" x2="21" y2="6"></line>
        <line x1="3" y1="12" x2="21" y2="12"></line>
        <line x1="3" y1="18" x2="21" y2="18"></line>
      </svg>
      <svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24"
           fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
           stroke-linejoin="round" x-show="open" x-cloak aria-hidden="true">
        <line x1="18" y1="6" x2="6" y2="18"></line>
        <line x1="6" y1="6" x2="18" y2="18"></line>
      </svg>
    </button>
  </div>
  <nav id="ws-mobile-menu" class="lg:hidden border-t border-white/10 bg-navy-soft"
       x-show="open" x-cloak x-transition>
    <ul class="flex flex-col px-5 py-3 gap-2 text-sm font-sans">
      <li><a href="{base}index.html" class="block py-1.5">Today</a></li>
      <li><a href="{base}theaters/" class="block py-1.5">Theaters</a></li>
      <li><a href="{base}threads/" class="block py-1.5">Threads</a></li>
      <li><a href="{base}research/" class="block py-1.5">Research</a></li>
      <li><a href="{base}sections/" class="block py-1.5">Sections</a></li>
      <li><a href="{base}briefings/" class="block py-1.5">Archive</a></li>
      <li><a href="{base}search/" class="block py-1.5">Search</a></li>
      <li><a href="https://ihelfrich.github.io/" target="_blank" rel="noopener noreferrer" class="block py-1.5">helfrich.github.io</a></li>
    </ul>
  </nav>
</header>"""


def _read_jsonl(path: Path) -> list[dict]:
    """Load JSONL into a list of dicts. Non-dict lines and malformed JSON are
    silently skipped (counted in the caller if logging is wanted)."""
    if not path.exists():
        return []
    out: list[dict] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    return out


def _read_meta(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _record_to_html(rec: dict) -> str:
    """Render one lake record as a card. Safe against malformed inputs."""
    if rec.get("_error"):
        return ""
    extra = safe_extra(rec)
    title = rec.get("title") or rec.get("original_text", "")
    title = re.sub(r"\s+", " ", str(title)).strip()[:240]
    url = safe_url(rec.get("url") or rec.get("original_url") or "")
    summary = rec.get("summary") or ""
    if not summary and rec.get("original_text"):
        body = str(rec["original_text"])
        if title and body.startswith(title):
            body = body[len(title):].lstrip(" -:")
        summary = body
    summary = re.sub(r"\s+", " ", str(summary or "")).strip()[:600]
    source_label = (rec.get("source_label")
                    or extra.get("source_label")
                    or rec.get("source_id", ""))
    tier = rec.get("source_tier") or extra.get("source_tier", "")
    entities = normalize_entities(rec.get("entities"))
    entities_display = [
        e.split(":", 1)[1] if ":" in e else e
        for e in entities
    ]
    title_html = (
        f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(title)}</a>'
        if url else html.escape(title)
    )
    body_html = (
        f'<p class="ws-body">{html.escape(summary)}</p>' if summary else ""
    )
    ent_html = ""
    if entities_display:
        tags = "".join(
            f'<span class="ws-tag">{html.escape(e)}</span>'
            for e in entities_display[:8]
        )
        ent_html = f'<div class="ws-tags">{tags}</div>'
    return (
        f'<div class="ws-record">'
        f'<h3>{title_html}</h3>'
        f'<span class="ws-src">{html.escape(str(source_label) or "?")}</span>'
        + (f'<span class="ws-tier">{html.escape(str(tier))}</span>' if tier else "")
        + body_html
        + ent_html
        + "</div>"
    )


def _network_seed_for_today() -> str:
    """Return a JSON blob to feed the network.js canvas seed."""
    import datetime as _dt2
    today = _dt2.date.today().isoformat()
    cs_path = REPO / "lake" / "sections" / "_meta" / today / "cross_section.json"
    if not cs_path.exists():
        return "{}"
    try:
        data = json.loads(cs_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return "{}"
    rec_items = (data.get("by_confidence", {}).get("high", [])
                 + data.get("by_confidence", {}).get("medium", []))
    compact = [
        {"name": r.get("canonical_name", ""),
         "type": r.get("entity_type", ""),
         "sections": r.get("n_sections", 0)}
        for r in rec_items[:30]
    ]
    return json.dumps({"day": today, "recurrences": compact})


def _wrap(title: str, body: str, crumbs: list[tuple[str, str]],
          *, base: str = "", description: str = "",
          canonical: str = "") -> str:
    """Wrap content in the standard page chrome.

    `base` is the relative-URL prefix for top-nav links (e.g. "../" if the
    page is one level deep). Crumb hrefs are HTML-attribute-escaped.
    """
    crumb_parts: list[str] = []
    for i, (label, href) in enumerate(crumbs):
        aria = ' aria-current="page"' if i == len(crumbs) - 1 and not href else ""
        if href:
            crumb_parts.append(
                f'<a href="{html.escape(href, quote=True)}">{html.escape(label)}</a>'
            )
        else:
            crumb_parts.append(f'<span{aria}>{html.escape(label)}</span>')
    crumbs_html = '<span class="sep" aria-hidden="true">/</span>'.join(crumb_parts)
    desc_attr = html.escape(description or
                            f"WORLDSCOPE section view: {title}", quote=True)
    canonical_attr = html.escape(canonical or f"{PAGES_BASE}/", quote=True)
    seed = _network_seed_for_today()
    return f"""<!doctype html>
<html lang="en" data-theme="heritage"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>WORLDSCOPE · {html.escape(title)}</title>
<meta name="description" content="{desc_attr}">
<link rel="canonical" href="{canonical_attr}">
<meta property="og:type" content="article">
<meta property="og:title" content="{html.escape(title, quote=True)}">
<meta property="og:description" content="{desc_attr}">
<meta property="og:url" content="{canonical_attr}">
<meta property="og:site_name" content="WORLDSCOPE">
<meta name="twitter:card" content="summary">
<link rel="preconnect" href="https://rsms.me/">
<link rel="stylesheet" href="https://rsms.me/inter/inter.css">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,400;8..60,600;8..60,700&family=JetBrains+Mono:wght@400;500&display=swap">
<link rel="stylesheet" href="{base}assets/tailwind.css">
<script src="https://cdn.jsdelivr.net/npm/alpinejs@3.14.1/dist/cdn.min.js" defer></script>
<script src="https://unpkg.com/lucide@0.452.0/dist/umd/lucide.min.js" defer></script>
</head><body class="bg-parchment">
<div class="ws-bg" aria-hidden="true">
  <canvas id="ws-network"></canvas>
</div>
<script type="application/json" id="ws-network-seed">{seed}</script>
<script src="{base}assets/network.js" defer></script>
{_navbar(base=base)}
<div class="ws-shell">
  <nav class="ws-crumbs" aria-label="Breadcrumb">{crumbs_html}</nav>
  <main>
  {body}
  </main>
  <footer class="ws-foot mt-16 pt-5 border-t border-mist font-sans text-xs text-slate flex flex-wrap justify-between gap-3" role="contentinfo">
    <div>WORLDSCOPE · all records cited inline · raw bundles available per day</div>
    <div><a href="{base}index.html" class="text-navy hover:text-gold no-underline">↑ home</a></div>
  </footer>
</div>
<script>document.addEventListener('DOMContentLoaded',function(){{if(window.lucide)window.lucide.createIcons();}});</script>
</body></html>
"""


def _list_section_dates(section_id: str) -> list[str]:
    section_dir = LAKE / section_id
    if not section_dir.exists():
        return []
    return sorted(
        (d.name for d in section_dir.iterdir()
         if d.is_dir() and re.match(r"\d{4}-\d{2}-\d{2}$", d.name)),
        reverse=True,
    )


def _record_count_for_date(section_id: str, day: str) -> int:
    raw = LAKE / section_id / day / "raw.jsonl"
    if not raw.exists():
        return 0
    return sum(1 for _ in raw.open("r", encoding="utf-8"))


def render_section_day(section_id: str, day: str, out_root: Path) -> Path:
    """Render dist/sections/<section_id>/<day>.html with all records for that day."""
    raw = _read_jsonl(LAKE / section_id / day / "raw.jsonl")
    raw = [r for r in raw if not is_stub_record(r) and not r.get("_error")]
    raw_sorted = sorted(
        raw,
        key=lambda r: ((r.get("source_label") or safe_extra(r).get("source_label") or "").lower(),
                       (r.get("title") or r.get("original_text") or "").lower()),
    )

    by_source: dict[str, list[dict]] = defaultdict(list)
    for r in raw_sorted:
        label = (r.get("source_label")
                 or safe_extra(r).get("source_label")
                 or r.get("source_id") or "(unknown)")
        by_source[label].append(r)

    sources_html_parts: list[str] = []
    for label, recs in sorted(by_source.items(), key=lambda kv: -len(kv[1])):
        cards = "".join(_record_to_html(r) for r in recs[:60])
        more = (f'<p class="font-sans text-xs text-slate mt-2">+{len(recs) - 60} more not shown on this page</p>'
                if len(recs) > 60 else "")
        anchor = re.sub(r"[^a-z0-9]+", "-", str(label).lower()).strip("-") or "src"
        sources_html_parts.append(
            f'<h2 id="src-{html.escape(anchor)}" class="mt-9 mb-4 pb-2 border-b border-mist">'
            f'{html.escape(str(label))} '
            f'<span class="font-sans text-sm text-slate font-normal ml-1">'
            f'· {len(recs)} record{"s" if len(recs)!=1 else ""}</span>'
            f'</h2>'
            + cards + more
        )

    n_total = sum(len(v) for v in by_source.values())
    pretty_id = pretty_section(section_id)
    title = f"{pretty_id} · {day}"
    desc = SECTION_DESCRIPTIONS.get(section_id, "")
    sid_seg = safe_path_segment(section_id)
    crumbs = [
        ("WORLDSCOPE", "../../index.html"),
        ("Sections", "../"),
        (pretty_id, "./index.html"),
        (day, ""),
    ]
    body = (
        f'<h1>{html.escape(pretty_id)} '
        f'<span class="font-normal text-slate">· {html.escape(day)}</span></h1>'
        f'<p class="font-sans text-sm text-slate mt-2 mb-8">{html.escape(desc)} · '
        f'{n_total} record' + ("s" if n_total != 1 else "")
        + f' across {len(by_source)} source'
        + ("s" if len(by_source) != 1 else "") + "</p>"
        + "".join(sources_html_parts)
    )
    out_dir = out_root / "sections" / section_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{day}.html"
    canonical = f"{PAGES_BASE}/sections/{sid_seg}/{day}.html"
    out_path.write_text(
        _wrap(title, body, crumbs, base="../../", canonical=canonical,
              description=f"{pretty_id} drill-down for {day}: {n_total} records across {len(by_source)} sources."),
        encoding="utf-8",
    )
    return out_path


def render_section_index(section_id: str, out_root: Path,
                         *, rendered_dates: list[str] | None = None) -> Path:
    """Render dist/sections/<section_id>/index.html listing dates.

    If `rendered_dates` is provided, only those dates get clickable links (the
    rest are shown as plain text with a "not yet built" marker). Avoids 404s
    from archive rows pointing at unrendered older dates.
    """
    all_dates = _list_section_dates(section_id)
    rendered = set(rendered_dates) if rendered_dates is not None else set(all_dates)
    rows: list[str] = []
    hidden = 0
    for d in all_dates:
        n = _record_count_for_date(section_id, d)
        if n == 0 and d not in rendered:
            hidden += 1          # an empty archived day says nothing; count it below
            continue
        n_str = f'{n} record{"s" if n != 1 else ""}'
        if d in rendered:
            rows.append(
                f'<a class="ws-archive-row" href="./{html.escape(d, quote=True)}.html">'
                f'<span class="ws-date">{html.escape(d)}</span>'
                f'<span class="ws-n">{n_str}</span>'
                f'</a>'
            )
        else:
            rows.append(
                f'<div class="ws-archive-row opacity-60 cursor-default">'
                f'<span class="ws-date">{html.escape(d)}</span>'
                f'<span class="ws-n">{n_str} (archived only, no rendered page)</span>'
                f'</div>'
            )
    pretty_id = pretty_section(section_id)
    title = f"{pretty_id} archive"
    desc = SECTION_DESCRIPTIONS.get(section_id, "")
    sid_seg = safe_path_segment(section_id)
    crumbs = [
        ("WORLDSCOPE", "../../index.html"),
        ("Sections", "../"),
        (pretty_id, ""),
    ]
    body = (
        f'<h1>{html.escape(pretty_id)}</h1>'
        f'<p class="font-sans text-sm text-slate mt-2 mb-8">{html.escape(desc)} · '
        f'{len(all_dates)} day' + ("s" if len(all_dates) != 1 else "")
        + " on file · "
        + f"{len(rendered)} with rendered page</p>"
        + '<div class="flex flex-col">'
        + "".join(rows)
        + '</div>'
        + (f'<p class="font-sans text-xs text-slate mt-4">{hidden} earlier day'
           + ("s" if hidden != 1 else "") + ' with no records not listed.</p>'
           if hidden else "")
    )
    out_dir = out_root / "sections" / section_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "index.html"
    canonical = f"{PAGES_BASE}/sections/{sid_seg}/"
    out_path.write_text(
        _wrap(title, body, crumbs, base="../../", canonical=canonical,
              description=f"{pretty_id} archive: {len(all_dates)} days of records."),
        encoding="utf-8",
    )
    return out_path


def render_sections_root(out_root: Path) -> Path:
    """Render dist/sections/index.html listing every section with latest counts."""
    if not LAKE.exists():
        LAKE.mkdir(parents=True, exist_ok=True)
    section_ids = sorted(
        d.name for d in LAKE.iterdir() if d.is_dir() and not d.name.startswith("_")
    )
    cards: list[str] = []
    report = _load_run_report()
    for sid in section_ids:
        dates = _list_section_dates(sid)
        latest = dates[0] if dates else None
        latest_n = _record_count_for_date(sid, latest) if latest else 0
        desc = SECTION_DESCRIPTIONS.get(sid, "")
        sid_seg = safe_path_segment(sid)
        cls, label = section_status(report, sid)
        chip = (f'<span class="ws-status {cls}">{html.escape(label)}</span>'
                if label else "")
        cards.append(
            f'<a class="ws-section-card" href="./{html.escape(sid_seg, quote=True)}/">'
            f'<div class="ws-name">{html.escape(pretty_section(sid))}{chip}</div>'
            f'<div class="ws-desc">{html.escape(desc)}</div>'
            f'<div class="ws-count">{len(dates)} day'
            + ("s" if len(dates) != 1 else "")
            + f' on file · latest {html.escape(latest or "(none)")} · '
            + f'{latest_n} record{"s" if latest_n != 1 else ""}</div>'
            f'</a>'
        )
    total_records = sum(_record_count_for_date(sid, _list_section_dates(sid)[0])
                        if _list_section_dates(sid) else 0
                        for sid in section_ids)
    body = (
        '<h1>Sections</h1>'
        '<p class="font-sans text-sm text-slate mt-2 mb-6">'
        f'<strong class="text-ink font-semibold">{len(section_ids)}</strong> active sections in the WORLDSCOPE lake · '
        f'<strong class="text-ink font-semibold">{total_records:,}</strong> records ingested today. '
        'Click any section to drill into its archive and per-day records.</p>'
        '<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5 mt-6">'
        + "".join(cards)
        + '</div>'
    )
    crumbs = [("WORLDSCOPE", "../index.html"), ("Sections", "")]
    out_dir = out_root / "sections"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "index.html"
    out_path.write_text(
        _wrap("Sections", body, crumbs, base="../",
              canonical=f"{PAGES_BASE}/sections/",
              description=f"WORLDSCOPE section index: {len(section_ids)} active data sources."),
        encoding="utf-8",
    )
    return out_path


def render_404(out_root: Path) -> Path:
    """Site-styled 404 page so broken links land somewhere navigable."""
    body = (
        '<h1>404, not found</h1>'
        '<p class="font-sans text-sm text-slate mt-2 mb-6">'
        'That page is not in WORLDSCOPE. The brief is at '
        '<a href="/worldscope/" class="text-navy underline decoration-mist hover:decoration-gold">today\'s brief</a>; '
        'the section archives are at '
        '<a href="/worldscope/sections/" class="text-navy underline decoration-mist hover:decoration-gold">Sections</a>.'
        '</p>'
    )
    out_path = out_root / "404.html"
    out_path.write_text(
        _wrap("404", body, [("WORLDSCOPE", "/worldscope/"), ("404", "")],
              base="/worldscope/", canonical=f"{PAGES_BASE}/404.html",
              description="Page not found"),
        encoding="utf-8",
    )
    return out_path


def render_sitemap(out_root: Path, urls: list[str]) -> Path:
    """Emit a sitemap.xml covering every rendered URL."""
    today = _dt.utcnow().date().isoformat()
    entries = "\n".join(
        f"  <url><loc>{html.escape(u, quote=True)}</loc><lastmod>{today}</lastmod></url>"
        for u in sorted(set(urls))
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}\n"
        "</urlset>\n"
    )
    out_path = out_root / "sitemap.xml"
    out_path.write_text(xml, encoding="utf-8")
    return out_path


def build_all(out_root: Path, *, days_to_render: int = 7) -> dict:
    """Build the full section site. Returns counts for logging."""
    section_ids = sorted(
        d.name for d in LAKE.iterdir() if d.is_dir() and not d.name.startswith("_")
    ) if LAKE.exists() else []

    section_pages = 0
    day_pages = 0
    sitemap_urls: list[str] = [
        f"{PAGES_BASE}/",
        f"{PAGES_BASE}/sections/",
        f"{PAGES_BASE}/briefings/",
    ]
    for sid in section_ids:
        sid_seg = safe_path_segment(sid)
        dates = _list_section_dates(sid)[:days_to_render]
        for day in dates:
            render_section_day(sid, day, out_root)
            day_pages += 1
            sitemap_urls.append(f"{PAGES_BASE}/sections/{sid_seg}/{day}.html")
        render_section_index(sid, out_root, rendered_dates=dates)
        section_pages += 1
        sitemap_urls.append(f"{PAGES_BASE}/sections/{sid_seg}/")
    render_sections_root(out_root)
    render_404(out_root)
    render_sitemap(out_root, sitemap_urls)
    return {
        "sections": len(section_ids),
        "section_pages": section_pages,
        "day_pages": day_pages,
        "sitemap_urls": len(sitemap_urls),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build per-section drill-down pages.")
    parser.add_argument("--out", type=Path, default=REPO / "dist")
    parser.add_argument("--days", type=int, default=7,
                        help="Number of recent days per section to render (default 7)")
    args = parser.parse_args()
    stats = build_all(args.out, days_to_render=args.days)
    print(f"[site-builder] {stats['sections']} sections, "
          f"{stats['section_pages']} index pages, "
          f"{stats['day_pages']} day pages written under {args.out}/sections/")
