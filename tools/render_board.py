"""render_board.py — WORLDSCOPE 'situation board': a scannable, dense, ADHD-
friendly layout whose hero is the *cross-domain threads* (themes lighting up
across multiple domains at once — the polymath 'what's connecting underneath'),
backed by color-coded, glanceable per-domain modules with depth-on-demand.

Different on purpose from the linear brief: modular, color-anchored, hop-around.
Each thread expands to its full claim, assessment, and provenance; each domain
is a fixed color; real maps/indicators/markets/outlook ride underneath. The
user controls which blocks show (cog, top-right). Bolder, livelier register.

Standalone prototype -> dist/mockups/next/board.html.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import render_reasoned as rr  # noqa: E402  (reuse gather + helpers + rich sections)
from worldscope.theater_map import theater_geojson  # noqa: E402
from worldscope.graph_view import connections as _graph_connections  # noqa: E402
from worldscope.momentum import build_momentum  # noqa: E402

_MOM_COLOR = {"surging": "#C0392B", "new": "#9A6B00", "building": "#1F5C3A",
              "fading": "#8A8276", "steady": "#2C6FA6"}


def _spark(series, color, w=112, h=26, pad=3):
    """Server-rendered inline-SVG sparkline — no JS, prints fine, themes fine."""
    mx = max(series) or 1
    n = max(len(series), 2)
    step = (w - 2 * pad) / (n - 1)
    pts = [(pad + i * step, h - pad - (v / mx) * (h - 2 * pad))
           for i, v in enumerate(series)]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"{pad:.1f},{h - pad:.1f} {poly} {pts[-1][0]:.1f},{h - pad:.1f}"
    lx, ly = pts[-1]
    return (f"<svg class='spark' width='{w}' height='{h}' viewBox='0 0 {w} {h}' "
            f"role='img' aria-label='daily trend'>"
            f"<polygon points='{area}' fill='{color}' opacity='0.12'/>"
            f"<polyline points='{poly}' fill='none' stroke='{color}' stroke-width='1.6'/>"
            f"<circle cx='{lx:.1f}' cy='{ly:.1f}' r='2.4' fill='{color}'/></svg>")


def _momentum_section(mom: dict, esc) -> str:
    """'Developing' — the board's memory: each story's multi-day trajectory,
    classified (surging/new/building/fading/steady) with a sparkline."""
    stories = mom.get("stories") or []
    if not stories:
        return ""
    ndays = len(mom.get("days") or [])
    rows = []
    for st in stories:
        col = _MOM_COLOR.get(st["klass"], "#8A8276")
        head = re.sub(r"<[^>]*>?", "", st.get("headline") or st["label"])
        rows.append(
            "<div class='mrow'>"
            f"<span class='mbadge' style='background:{col}'>{esc(st['klass'].upper())}</span>"
            f"{_spark(st['records'], col)}"
            f"<div class='mtext'><div class='mhead'>{esc(rr._oneline(head, 110))}</div>"
            f"<div class='mmeta'>{esc(st['label'])} · {st['days_present']}/{ndays} days "
            f"· peak {st['peak']}/day</div></div>"
            f"<div class='mnow'>{st['records'][-1]}<span>today</span></div></div>")
    return (
        "<section class='ws-sec' data-ws-section='momentum' data-ws-label='Developing'>"
        "<h2 class='ws-h'>Developing <span class='h2sub'>— story momentum across "
        f"{ndays} days of the lake</span></h2>"
        f"<div class='momgrid'>{''.join(rows)}</div>"
        "<div class='ws-cap'>Each line is one story's records-per-day trajectory, keyed "
        "identically to the claim graph; structural hub terms excluded. Surging = above "
        "its own baseline · new = first seen today · building = three days of growth "
        "· fading = collapsing from a peak.</div></section>")

_EDGE_VERB = {"traded": "traded", "signed-by": "signed", "sponsored-by": "sponsored",
              "co-sponsored-by": "co-sponsored", "issued-by": "issued",
              "introduced-in": "introduced in", "reports-on": "reported on"}

OUT = REPO / "dist" / "mockups" / "next" / "board.html"

# section -> domain, and domain -> (label, accent). Accents pushed bolder /
# more saturated than the reasoned palette — the user asked for "more alive".
DOMAINS = {
    "war":    ("Conflict & security", "#C0392B",
               ["conflict", "conflict_events", "acled", "ukraine_theater", "firms", "vip_flights"]),
    "geo":    ("Geopolitics", "#2C6FA6",
               ["foreign_news", "theater_news", "people", "political_figures", "commentary",
                "gdelt_regions", "gdelt_gkg", "mediacloud"]),
    "mkt":    ("Markets & macro", "#1E8A4C",
               ["markets_global", "macro", "forecasts", "paper_bets",
                "billionaires", "congressional_trades", "form4"]),
    "cyber":  ("Cyber", "#7B3FBF", ["cisa_kev", "epss"]),
    "health": ("Health & humanitarian", "#C77800", ["who_don", "reliefweb", "outbreaks", "promed"]),
    "earth":  ("Earth & disaster", "#0F8B7E", ["usgs_quakes", "weather", "gdacs"]),
    "usgov":  ("US governance", "#6B5B4A",
               ["federal_register", "state_bills", "state_news", "local_news",
                "courtlistener", "fec", "sanctions", "sanctions_procurement"]),
    "state":  ("State media", "#B5602B",
               ["chinese_internal", "russian_internal", "ukrainian_internal"]),
}
SECTION_DOMAIN = {s: k for k, (_, _, secs) in DOMAINS.items() for s in secs}
DOM_LABEL = {k: v[0] for k, v in DOMAINS.items()}
DOM_COLOR = {k: v[1] for k, v in DOMAINS.items()}
ORDER = ["war", "geo", "mkt", "cyber", "health", "earth", "usgov", "state"]
_STATUS_DOT = {"primary_confirmed": "#2F6B3A", "multi_source": "#2C6FA6",
               "single_source": "#C77800", "contradicted": "#C0392B",
               "not_enough_info": "#8A8276"}


def _domains_of(topics):
    out = []
    for t in topics:
        d = SECTION_DOMAIN.get(t, "other")
        if d != "other" and d not in out:
            out.append(d)
    return out


def _sec_label(sid: str) -> str:
    """Friendly section name for provenance pills."""
    return sid.replace("_", " ").replace("gdelt", "GDELT").replace("acled", "ACLED")\
             .replace("cisa kev", "CISA KEV").replace("epss", "EPSS").replace("who don", "WHO DON")\
             .replace("usgs", "USGS").replace("firms", "FIRMS").replace("fec", "FEC").title()


def _provenance(c, esc) -> str:
    """Colored source pills — every claim's evidence, always visible on expand."""
    pills = []
    for sid in c.topics[:8]:
        d = SECTION_DOMAIN.get(sid, "other")
        col = DOM_COLOR.get(d, "#8A8276")
        pills.append(f"<span class='prov' style='--c:{col}'>{esc(_sec_label(sid))}</span>")
    return "".join(pills)


def _theater_section(map_data: dict, recs: list, map_json: str, esc) -> str:
    """Interactive d3-geo theater map (real borders + FIRMS fires + frontline)
    beside the latest theater reporting. Replaces the broken matplotlib PNG."""
    # latest theater headlines (dedup, drop the map PNG entirely)
    seen, items = set(), []
    for r in recs:
        if r.get("section_id") != "ukraine_theater":
            continue
        # the map already shows fire/thermal telemetry — the list is for narrative
        if (r.get("extra") or {}).get("source_kind") in {"thermal", "air-alert"}:
            continue
        t = (r.get("title") or r.get("original_text") or "").strip()
        # strip embedded HTML and the trailing Google-News-RSS anchor junk
        t = re.sub(r"\s*[-—]\s*<a\b.*$", "", t, flags=re.I)
        t = re.sub(r"<[^>]+>", "", t).strip()
        if not t or "thermal anomaly" in t.lower() or t.lower().startswith("[firms]"):
            continue
        if t.lower() not in seen and len(t) > 14:
            seen.add(t.lower())
            items.append(esc(rr._oneline(t, 150)))
        if len(items) >= 7:
            break
    lis = "".join(f"<li>{t}</li>" for t in items) or "<li class='muted'>No fresh theater reporting.</li>"
    c = map_data.get("counts", {})
    cap = (f"{c.get('conflict',0)} conflict · {c.get('fire',0)} fire · "
           f"{c.get('frontline',0)} frontline · drag to pan, scroll to zoom · "
           f"borders Natural Earth 50m · fires NASA FIRMS")
    legend = ("<div class='maplegend'>"
              "<span><i class='lg-fire'></i>FIRMS fire <em>size=FRP</em></span>"
              "<span><i class='lg-fhi'></i>high</span>"
              "<span><i class='lg-flo'></i>low conf.</span>"
              "<span><i class='lg-conf'></i>conflict <em>size=deaths</em></span>"
              "<span><i class='lg-city'></i>city</span>"
              "<span><i class='lg-front'></i>frontline</span></div>")
    return (
        "<section class='ws-sec mapwrap' data-ws-section='theater' data-ws-label='Ukraine theater'>"
        "<h2 class='ws-h'>Ukraine theater <span class='h2sub'>— live, drawn from the lake</span></h2>"
        "<div class='mapgrid'>"
        "<div class='mapbox'><svg id='ws-map-svg' role='img' aria-label='Ukraine theater map'></svg>"
        f"{legend}<div id='ws-map-tip' class='maptip'></div></div>"
        f"<ul class='ws-list theater-list'>{lis}</ul>"
        "</div>"
        f"<div class='ws-cap'>{cap}</div></section>")


def _connections_section(conn_data: dict, esc) -> str:
    """Power & Money: people/institutions that connect across domains, drawn
    from the lake's entity graph (insider trades, bill sponsorship, executive
    actions, agency rules) — unified by name so cross-domain links surface."""
    ents = conn_data.get("entities", [])
    if not ents:
        return ""
    cards = []
    for e in ents:
        chips = "".join(
            f"<span class='chip' style='background:{DOM_COLOR.get(d,'#8A8276')}'>"
            f"{esc(DOM_LABEL.get(d,d).split(' ')[0])}</span>" for d in e["domains"])
        # group edges by verb for a compact 'traded: A, B, C' line
        byverb: dict = {}
        for ed in e["edges"]:
            byverb.setdefault(_EDGE_VERB.get(ed["type"], ed["type"]), []).append(ed["other"])
        edge_lines = []
        for verb, others in byverb.items():
            # tickers (traded) are short — join inline; bills/actions get truncated
            joined = ", ".join(esc(o if len(o) < 30 else o[:28] + "…") for o in others[:4])
            edge_lines.append(f"<div class='edge'><b>{esc(verb)}</b> {joined}</div>")
        ev = ""
        if not edge_lines and e["evidence"]:
            ev = f"<div class='cev'>{esc(e['evidence'][0]['text'][:120])}</div>"
        cards.append(
            f"<div class='ent'>"
            f"<div class='ehead'><span class='etype et-{e['type']}'>{esc(e['type'])}</span>"
            f"<span class='ename'>{esc(e['name'])}</span></div>"
            f"<div class='echips'>{chips}<span class='espan'>{e['n_domains']} domains · "
            f"{e['mentions']} mentions</span></div>"
            f"{''.join(edge_lines)}{ev}</div>")
    total = conn_data.get("edges_total", 0)
    return (
        "<section class='ws-sec' data-ws-section='connections' data-ws-label='Connections'>"
        "<h2 class='ws-h'>Connections <span class='h2sub'>— people &amp; institutions "
        "across domains · from the entity graph</span></h2>"
        f"<div class='entgrid'>{''.join(cards)}</div>"
        f"<div class='ws-cap'>Unified from {total:,} relationship edges in the lake "
        "— insider trades, bill sponsorship, executive actions, agency rules. "
        "An entity here appears across ≥2 domains.</div></section>")


def _nav(today: date, asset_base: str) -> str:
    """Links out of the board. Before 2026-11-13 the homepage had none at all,
    so a reader could not reach the daily brief, the archive or a section."""
    briefs = sorted(p.stem for p in (REPO / "briefings").glob("20*.md")
                    if p.stem <= today.isoformat())
    links = []
    if briefs:
        latest = briefs[-1]
        label = "Today's brief" if latest == today.isoformat() else f"Latest brief · {latest}"
        links.append(f"<a class='lead' href='{asset_base}briefings/{latest}.html'>{label}</a>")
    links.append(f"<a href='{asset_base}briefings/'>Archive</a>")
    if any((REPO / "weekly_briefings").glob("*.md")):
        links.append(f"<a href='{asset_base}weekly_briefings/'>Weekly</a>")
    links.append(f"<a href='{asset_base}theaters/'>Theaters</a>")
    links.append(f"<a href='{asset_base}threads/'>Threads</a>")
    links.append(f"<a href='{asset_base}research/'>Research</a>")
    links.append(f"<a href='{asset_base}sections/'>Sections</a>")
    links.append(f"<a href='{asset_base}search/'>Search</a>")
    return "".join(links)


def render(today: date, *, out: Path | None = None, asset_base: str = "../../") -> Path:
    out = out or OUT
    try:
        claims, reports, fresh, preds, recs = rr._gather(today)
    except Exception as exc:
        claims, reports, fresh, preds, recs = [], [], 0, [], []
        print("gather failed:", exc)
    claims = [c for c in claims if rr._relevant(c)]
    n_total = len(reports)
    n_contra = sum(1 for c in claims if c.status == "contradicted")
    n_primary = sum(1 for c in claims if c.status == "primary_confirmed")

    # translate the foreign-script headlines we're most likely to surface
    pool = [rr.cr.display_text(c) for c in claims[:40]
            if rr._lang_tag(rr.cr.display_text(c))]
    tmap = rr._translate(pool)

    def tx(c):
        t = rr.cr.display_text(c)
        return tmap.get(t, t)

    esc = rr._esc

    # ── cross-domain threads ────────────────────────────────────────────────
    threads = []
    for c in claims:
        doms = _domains_of(c.topics)
        if len(doms) >= 2:
            threads.append((c, doms))
    threads.sort(key=lambda cd: (len(cd[1]), cd[0].n_sources), reverse=True)

    # ── per-domain buckets (each claim -> its dominant domain) ───────────────
    buckets = defaultdict(list)
    for c in claims:
        ds = [SECTION_DOMAIN.get(t) for t in c.topics if t in SECTION_DOMAIN]
        if not ds:
            continue
        buckets[Counter(ds).most_common(1)[0][0]].append(c)

    # ── threads hero (expandable: headline -> claim + assessment + provenance)
    trows = []
    for i, (c, doms) in enumerate(threads[:9]):
        chips = "".join(
            f"<span class='chip' style='background:{DOM_COLOR[d]}'>{esc(DOM_LABEL[d].split(' ')[0])}</span>"
            for d in doms)
        _, label = rr._STAT.get(c.status, ("open", c.status))
        lt = rr._lang_tag(rr.cr.display_text(c))
        tnote = (f" <span class='tnote'>· {lt}→EN</span>"
                 if rr.cr.display_text(c) in tmap else "")
        conf = int(c.confidence * 100)
        contra = (f"<div class='contra'>{esc(c.contradiction_note)}</div>"
                  if getattr(c, 'contradiction_note', '') else "")
        trows.append(
            f"<div class='thread' data-i='{i}'>"
            f"<div class='thead'>"
            f"<div class='tchips'>{chips}<span class='span'>{len(doms)} domains</span></div>"
            f"<div class='ttext'>{esc(rr._oneline(tx(c), 160))}{tnote}</div>"
            f"<div class='tmeta'><span class='tn'>{c.n_sources} src</span>"
            f"<span class='caret'>+</span></div>"
            f"</div>"
            f"<div class='body'>"
            f"<div class='assess'>"
            f"<span class='alabel a-{c.status}'>{esc(label)}</span>"
            f"<span class='abar'><b style='width:{conf}%'></b></span>"
            f"<span class='aconf'>{conf}% confidence</span>"
            f"<span class='asec'>{c.n_sources} sources · {c.n_sections} sections</span>"
            f"</div>"
            f"{contra}"
            f"<div class='provwrap'><span class='provk'>Evidence</span>{_provenance(c, esc)}</div>"
            f"</div></div>")
    threads_html = ("".join(trows) or
                    "<div class='empty'>No cross-domain threads cleared the bar today.</div>")

    # ── domain grid ─────────────────────────────────────────────────────────
    cards = []
    for d in ORDER:
        items = buckets.get(d, [])
        if not items:
            continue
        items = sorted(items, key=lambda c: c.n_sources, reverse=True)
        lis = "".join(
            f"<li><span class='dot' style='background:{_STATUS_DOT.get(c.status,'#888')}'></span>"
            f"<span class='it'>{esc(rr._oneline(tx(c), 100))}</span>"
            f"<span class='src'>{c.n_sources}</span></li>" for c in items[:6])
        more = (f"<li class='more'>+{len(items)-6} more in {esc(DOM_LABEL[d])}</li>"
                if len(items) > 6 else "")
        cards.append(
            f"<section class='card' data-dom='{d}' style='--c:{DOM_COLOR[d]}'>"
            f"<header><span class='cdot'></span>{esc(DOM_LABEL[d])}"
            f"<span class='cn'>{len(items)}</span></header>"
            f"<ul>{lis}{more}</ul></section>")
    grid_html = "".join(cards)

    # ── filter chips ────────────────────────────────────────────────────────
    fchips = "".join(
        f"<button class='fchip' data-dom='{d}' style='--c:{DOM_COLOR[d]}'>"
        f"<i style='background:{DOM_COLOR[d]}'></i>{esc(DOM_LABEL[d])}</button>"
        for d in ORDER if buckets.get(d))
    fchips = f"<button class='fchip on' data-dom='all'>All domains</button>{fchips}"

    # ── interactive chart payloads ──────────────────────────────────────────
    th_chart = [{"label": rr._oneline(tx(c), 42), "domains": len(doms),
                 "sources": c.n_sources} for c, doms in threads[:10]]
    ranked = rr.cr.rank(claims) or sorted(
        claims, key=lambda c: (c.status != "contradicted", c.n_sources, c.confidence),
        reverse=True)
    cl_chart = rr._claims_chart_data(ranked, tmap)
    data_json = json.dumps({"threads": th_chart, "claims": cl_chart})

    # ── reused rich sections (real assets) — rewrite paths to asset_base ──
    def _fix(html):                       # ./briefings/ -> {asset_base}briefings/
        return html.replace("./briefings/", f"{asset_base}briefings/") if html else ""

    charts_html = _fix(rr._charts_html(today))
    markets_html = rr._markets_html(recs)
    outlook_html = ""                     # filled once momentum is known (below)

    # ── interactive Ukraine theater map (d3-geo, client-side, real borders) ──
    try:
        map_data = theater_geojson(today.isoformat())
    except Exception as exc:
        print("theater_geojson failed:", exc)
        map_data = {"points": [], "frontline": [], "alerts": [], "cities": [],
                    "bbox": [22.0, 44.0, 40.5, 53.0], "counts": {}}
    theater_html = _theater_section(map_data, recs, json.dumps(map_data), esc)

    # ── Connections: cross-domain entity graph (Power & Money) ──────────────
    try:
        conn_data = _graph_connections(today.isoformat())
    except Exception as exc:
        print("connections failed:", exc)
        conn_data = {"entities": [], "edges_total": 0}
    connections_html = _connections_section(conn_data, esc)

    # ── Developing: cross-day story momentum (the board's memory) ───────────
    try:
        from worldscope.momentum import newest_collected_day
        mom_day = newest_collected_day(today)
        mom = build_momentum(mom_day)
    except Exception as exc:
        mom_day = today
        print("momentum failed:", exc)
        mom = {"days": [], "stories": []}
    momentum_html = _momentum_section(mom, esc)
    try:
        from worldscope import momentum_calls as mc
        from worldscope.lake import Lake
        _lk = Lake.open()
        calls = mc.make_calls(mom.get("stories", []), today=mom_day,
                              record=mc.track_record(_lk._ensure_open()))
        _lk.close()
    except Exception as exc:
        print("momentum calls failed:", exc)
        calls = []
    outlook_html = rr._outlook_html(preds, calls)

    n_threads = len(threads)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WORLDSCOPE · Situation Board · {today.isoformat()}</title>
<style>{_CSS}{rr.EXTRA_CSS}{rr.CUSTOM_CSS}{_CSS_TAIL}</style></head><body>
<header class="top">
  <div class="brand"><span class="mk"></span>WORLDSCOPE<span class="sub">SITUATION BOARD</span></div>
  <nav class="nav">{_nav(today, asset_base)}</nav>
  <div class="meta"><span class="live"><i></i>LIVE</span> · {today.strftime('%A %d %B %Y').upper()}</div>
</header>

<div class="ribbon">
  <div class="ks"><div class="v">{len(claims)}</div><div class="k">claims today</div></div>
  <div class="ks"><div class="v ok">{n_primary}</div><div class="k">primary-confirmed</div></div>
  <div class="ks"><div class="v ox">{n_contra}</div><div class="k">contradicted</div></div>
  <div class="ks"><div class="v">{fresh}/{n_total}</div><div class="k">sources fresh</div></div>
  <div class="ks"><div class="v">{n_threads}</div><div class="k">cross-domain threads</div></div>
</div>

<section class="threads" data-ws-section="threads" data-ws-label="Threads underneath">
  <h2>Threads underneath <span class="h2sub">— what's connecting across domains · click to open</span></h2>
  {threads_html}
</section>

{momentum_html}

{connections_html}

<div class="filters">{fchips}</div>
<div class="grid" data-ws-section="grid" data-ws-label="Domain grid">{grid_html}</div>

<section class="chartwrap" data-ws-section="threadchart" data-ws-label="Thread chart">
  <h2>Strongest threads <span class="h2sub">— ranked by domains spanned · color = sources</span></h2>
  <div id="ws-plot" class="plot"></div>
</section>

<section class="chartwrap" data-ws-section="corrob" data-ws-label="Corroboration chart">
  <h2>Today's reporting <span class="h2sub">— ranked by independent corroboration</span></h2>
  <div id="ws-plot-claims" class="ws-plot"></div>
</section>

{charts_html}
{theater_html}
{markets_html}
{outlook_html}

<div class="foot">Threads = claims whose evidence spans ≥2 domains · color = domain · dot = assessment ·
all figures built from the lake · {today.isoformat()} · foreign headlines translated by Haiku</div>

<button id="ws-cog" title="Customize what's on screen">⚙</button>
<div id="ws-customize"><div class="ws-cust-h">Show on board</div><div id="ws-cust-list"></div></div>

<script id="ws-data" type="application/json">{data_json}</script>
<script id="ws-map" type="application/json">{json.dumps(map_data)}</script>
<script>window.WS_ASSET_BASE="{asset_base}";</script>
<script src="{asset_base}assets/vendor/d3.min.js"></script>
<script src="{asset_base}assets/vendor/plot.umd.min.js"></script>
<script src="{asset_base}assets/vendor/topojson-client.min.js"></script>
<script>{_JS}</script>
<script>{_MAP_JS}</script>
<script>{rr.CONTROLLER_JS}</script>
</body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


_CSS = """
:root{--bg:#F4F1E8;--ink:#1C1A14;--soft:#6E685C;--faint:#9A9384;--hair:#E2DACA;
 --hair2:#ECE5D6;--paper:#FCFAF3;--ok:#2F6B3A;--ox:#C0392B;--gold:#9A6B00;
 --serif:"Iowan Old Style",Palatino,Georgia,serif;
 --sans:"Inter",system-ui,Helvetica,Arial,sans-serif;
 --mono:ui-monospace,"DejaVu Sans Mono",Menlo,monospace}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--ink);font-family:var(--sans);line-height:1.4;
 -webkit-font-smoothing:antialiased;padding-bottom:56px}
/* masthead */
.top{display:flex;align-items:center;justify-content:space-between;gap:20px;
 padding:16px 30px;background:var(--ink);color:#F4F1E8;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:11px;font-weight:800;letter-spacing:.22em;font-size:17px}
.brand .mk{width:13px;height:13px;background:#C0392B;transform:rotate(45deg);
 animation:spin 14s linear infinite}
@keyframes spin{to{transform:rotate(405deg)}}
.brand .sub{font-family:var(--mono);font-weight:400;font-size:10px;letter-spacing:.2em;
 color:#A9A293;border-left:1px solid #3A362C;padding-left:11px}
.nav{display:flex;gap:18px;flex-wrap:wrap;font-family:var(--mono);font-size:11px;letter-spacing:.12em;
 text-transform:uppercase}
.nav a{color:#F4F1E8;text-decoration:none;border-bottom:1px solid #6B6556;padding-bottom:1px}
.nav a:hover,.nav a:focus{border-bottom-color:#E8B4AC;color:#fff}
.nav a.lead{color:#E8B4AC;border-bottom-color:#E8B4AC}
.meta{font-family:var(--mono);font-size:10.5px;letter-spacing:.14em;color:#C9C2B1;display:flex;
 align-items:center;gap:6px}
.live{display:inline-flex;align-items:center;gap:5px;color:#E8B4AC}
.live i{width:7px;height:7px;border-radius:50%;background:#C0392B;animation:pulse 2s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:1;box-shadow:0 0 0 0 rgba(192,57,43,.5)}
 50%{opacity:.5;box-shadow:0 0 0 5px rgba(192,57,43,0)}}
/* ribbon */
.ribbon{display:flex;gap:0;border-bottom:1px solid var(--hair);background:var(--paper)}
.ribbon .ks{flex:1;padding:14px 18px;border-right:1px solid var(--hair2)}
.ribbon .ks:last-child{border-right:0}
.ribbon .v{font-family:var(--serif);font-size:28px;font-weight:700;line-height:1}
.ribbon .v.ok{color:var(--ok)} .ribbon .v.ox{color:var(--ox)}
.ribbon .k{font-family:var(--mono);font-size:9.5px;letter-spacing:.12em;text-transform:uppercase;
 color:var(--soft);margin-top:5px}
h2{font-family:var(--serif);font-size:22px;letter-spacing:-.01em;margin:0 0 14px;font-weight:700}
.h2sub{font-family:var(--sans);font-size:12.5px;font-weight:400;color:var(--soft);letter-spacing:0}
/* threads hero */
.threads{padding:26px 30px 8px;max-width:1180px;margin:0 auto}
.thread{border-bottom:1px solid var(--hair);animation:rise .5s ease both}
.thread:nth-child(2){animation-delay:.04s}.thread:nth-child(3){animation-delay:.08s}
.thread:nth-child(4){animation-delay:.12s}.thread:nth-child(5){animation-delay:.16s}
.thread:nth-child(6){animation-delay:.2s}.thread:nth-child(n+7){animation-delay:.24s}
@keyframes rise{from{opacity:0;transform:translateY(7px)}to{opacity:1;transform:none}}
.thead{display:flex;align-items:baseline;gap:16px;padding:12px 6px;cursor:pointer;
 transition:background .15s}
.thead:hover{background:#FBF7EC}
.tchips{display:flex;flex-wrap:wrap;gap:5px;align-items:center;min-width:230px;max-width:230px}
.chip{font-family:var(--mono);font-size:9px;letter-spacing:.04em;text-transform:uppercase;color:#fff;
 padding:2px 7px;border-radius:3px;font-weight:600}
.span{font-family:var(--mono);font-size:9px;color:var(--soft);margin-left:2px}
.ttext{font-family:var(--serif);font-size:16.5px;flex:1;line-height:1.35}
.tnote{font-family:var(--mono);font-size:9px;color:var(--gold)}
.tmeta{display:flex;align-items:center;gap:10px;white-space:nowrap}
.tn{font-family:var(--mono);font-size:10px;color:var(--soft)}
.caret{font-family:var(--mono);font-size:16px;color:var(--faint);width:14px;text-align:center;
 transition:transform .25s}
.thread.open .caret{transform:rotate(45deg)}
.body{max-height:0;overflow:hidden;opacity:0;transition:max-height .35s ease,opacity .3s,padding .3s;
 padding:0 6px}
.thread.open .body{max-height:520px;opacity:1;padding:2px 6px 18px}
.assess{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin:4px 0 10px}
.alabel{font-family:var(--mono);font-size:10px;letter-spacing:.08em;text-transform:uppercase;
 padding:3px 9px;border-radius:4px;color:#fff;font-weight:600}
.a-primary_confirmed{background:#2F6B3A}.a-multi_source{background:#2C6FA6}
.a-single_source{background:#C77800}.a-contradicted{background:#C0392B}
.a-not_enough_info{background:#8A8276}
.abar{display:inline-block;width:120px;height:6px;background:var(--hair);border-radius:3px;overflow:hidden}
.abar b{display:block;height:100%;background:var(--ink);width:0;animation:fill .8s .15s ease both}
@keyframes fill{from{width:0}}
.aconf,.asec{font-family:var(--mono);font-size:10px;color:var(--soft);letter-spacing:.04em}
.contra{font-family:var(--sans);font-size:13px;color:var(--ox);margin:0 0 10px;
 border-left:2px solid var(--ox);padding-left:10px}
.provwrap{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.provk{font-family:var(--mono);font-size:9px;letter-spacing:.12em;text-transform:uppercase;
 color:var(--faint);margin-right:4px}
.prov{font-family:var(--mono);font-size:9.5px;color:var(--c);border:1px solid var(--c);
 border-radius:3px;padding:2px 7px;background:color-mix(in srgb,var(--c) 8%,transparent)}
.empty{font-family:var(--serif);font-size:16px;color:var(--soft);padding:14px 0}
/* filters */
.filters{display:flex;flex-wrap:wrap;gap:8px;padding:18px 30px 4px;max-width:1180px;margin:0 auto}
.fchip{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);font-size:10px;
 letter-spacing:.06em;border:1px solid var(--hair);background:var(--paper);color:var(--soft);
 padding:6px 12px;border-radius:999px;cursor:pointer;transition:all .15s}
.fchip i{width:7px;height:7px;border-radius:50%}
.fchip.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.fchip:not(.on):hover{border-color:var(--c);color:var(--ink);transform:translateY(-1px)}
/* domain grid */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:16px;
 padding:14px 30px;max-width:1180px;margin:0 auto}
.card{background:var(--paper);border:1px solid var(--hair);border-radius:12px;overflow:hidden;
 border-top:3px solid var(--c);transition:transform .18s,box-shadow .18s;animation:rise .5s both}
.card:hover{transform:translateY(-3px);box-shadow:0 8px 22px rgba(40,34,20,.10)}
.card header{display:flex;align-items:center;gap:9px;font-family:var(--mono);font-size:11px;
 letter-spacing:.1em;text-transform:uppercase;padding:12px 15px;background:#fff;color:var(--ink)}
.card header .cdot{width:10px;height:10px;border-radius:50%;background:var(--c)}
.card header .cn{margin-left:auto;color:var(--c);font-weight:700}
.card ul{list-style:none}
.card li{display:flex;align-items:flex-start;gap:10px;padding:10px 15px;border-top:1px solid var(--hair2);
 font-size:13.5px}
.card li.more{font-family:var(--mono);font-size:10px;color:var(--faint);letter-spacing:.04em}
.card li .dot{width:8px;height:8px;border-radius:50%;margin-top:6px;flex-shrink:0}
.card li .it{flex:1;font-family:var(--serif);font-size:14px;line-height:1.36}
.card li .src{font-family:var(--mono);font-size:10px;color:var(--soft)}
.chartwrap{padding:26px 30px 0;max-width:1180px;margin:0 auto}
.plot svg{max-width:100%;height:auto;font-family:var(--sans)}
.foot{font-family:var(--mono);font-size:10px;color:var(--faint);padding:26px 30px;letter-spacing:.04em;
 max-width:1180px;margin:0 auto}
@media(max-width:680px){.tchips{min-width:0;max-width:none}.thead{flex-wrap:wrap;gap:6px}
 .ribbon{flex-wrap:wrap}.ribbon .ks{flex:1 1 33%}}
"""

# tail overrides so the reused reasoned sections sit inside the board grid width
_CSS_TAIL = """
.ws-sec{max-width:1180px}
.ws-sec h2.ws-h{border-top:2px solid var(--ink)}
/* Developing / cross-day momentum */
.momgrid{display:grid;grid-template-columns:1fr 1fr;gap:2px 36px}
@media(max-width:880px){.momgrid{grid-template-columns:1fr}}
.mrow{display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid var(--hair2)}
.mbadge{font-family:var(--mono);font-size:8.5px;letter-spacing:.09em;color:#fff;border-radius:3px;
 padding:3px 0;font-weight:700;flex-shrink:0;width:66px;text-align:center}
.spark{flex-shrink:0}
.mtext{flex:1;min-width:0}
.mhead{font-family:var(--serif);font-size:14.5px;line-height:1.3;display:-webkit-box;
 -webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mmeta{font-family:var(--mono);font-size:9px;color:var(--faint);margin-top:2px;letter-spacing:.03em}
.mnow{font-family:var(--serif);font-size:20px;font-weight:700;text-align:right;line-height:1;flex-shrink:0}
.mnow span{display:block;font-family:var(--mono);font-size:7.5px;color:var(--faint);
 letter-spacing:.08em;text-transform:uppercase;margin-top:2px;font-weight:400}
/* interactive theater map */
.mapgrid{display:grid;grid-template-columns:1.55fr 1fr;gap:22px;align-items:start}
@media(max-width:880px){.mapgrid{grid-template-columns:1fr}}
.mapbox{position:relative;border:1px solid var(--hair);border-radius:12px;overflow:hidden;
 background:#Eaf1f4;aspect-ratio:4/3}
#ws-map-svg{width:100%;height:100%;display:block;cursor:grab}
#ws-map-svg:active{cursor:grabbing}
#ws-map-svg .sea{fill:#E7EEF2}
#ws-map-svg .grat{fill:none;stroke:#CBD7DC;stroke-width:.4}
#ws-map-svg .land{fill:#F0ECE0;stroke:#C9Bfa9;stroke-width:.5}
#ws-map-svg .ua{fill:#FBF4E6;stroke:#9A6B00;stroke-width:1.1}
#ws-map-svg .front{fill:none;stroke:#C0392B;stroke-width:1.1;stroke-opacity:.9;
 stroke-linejoin:round}
#ws-map-svg .fire{fill:#E8731C;fill-opacity:.78}
#ws-map-svg .conf{fill:#C0392B;fill-opacity:.55;stroke:#7E1F17;stroke-width:.5}
#ws-map-svg .city{fill:#1C1A14}
#ws-map-svg .citylbl{font:600 9px var(--sans,sans-serif);fill:#1C1A14;paint-order:stroke;
 stroke:#FBF4E6;stroke-width:2.4px}
#ws-map-svg .alert{fill:none;stroke:#0F8B7E;stroke-width:1.4;opacity:.8}
.maplegend{position:absolute;left:10px;bottom:10px;display:flex;flex-wrap:wrap;gap:4px 12px;
 background:rgba(252,250,243,.92);border:1px solid var(--hair);border-radius:8px;padding:7px 10px;
 font-family:var(--mono);font-size:9px;letter-spacing:.04em;color:var(--soft)}
.maplegend span{display:inline-flex;align-items:center;gap:5px}
.maplegend i{width:9px;height:9px;border-radius:50%;display:inline-block}
.maplegend em{font-style:normal;opacity:.6;margin-left:3px}
.maplegend .lg-fire{background:#E8731C}.maplegend .lg-fhi{background:#C0392B}
.maplegend .lg-flo{background:#F0B429}
.maplegend .lg-conf{background:#7E1F17;border-radius:0;transform:rotate(45deg)}
.maplegend .lg-city{background:#1C1A14}
.maplegend .lg-front{border-radius:0;width:12px;height:0;border-top:2px solid #C0392B}
.maptip{position:absolute;pointer-events:none;opacity:0;transition:opacity .12s;z-index:5;
 background:var(--ink);color:#F4F1E8;font-family:var(--sans);font-size:11px;line-height:1.3;
 padding:6px 9px;border-radius:6px;max-width:230px;box-shadow:0 4px 14px rgba(0,0,0,.25)}
.theater-list li{font-family:var(--serif);font-size:14.5px}
.theater-list li.muted{color:var(--soft);font-style:italic}
/* Connections / Power & Money entity cards */
.entgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
.ent{background:var(--paper);border:1px solid var(--hair);border-radius:11px;padding:13px 15px;
 transition:transform .16s,box-shadow .16s}
.ent:hover{transform:translateY(-2px);box-shadow:0 6px 18px rgba(40,34,20,.09)}
.ehead{display:flex;align-items:baseline;gap:8px;margin-bottom:7px}
.etype{font-family:var(--mono);font-size:8.5px;letter-spacing:.08em;text-transform:uppercase;
 color:#fff;background:#6E685C;border-radius:3px;padding:2px 6px}
.et-person{background:#2C6FA6}.et-org{background:#6B5B4A}.et-filing{background:#7B3FBF}
.et-event{background:#0F8B7E}
.ename{font-family:var(--serif);font-size:17px;font-weight:700;line-height:1.15}
.echips{display:flex;flex-wrap:wrap;gap:4px;align-items:center;margin-bottom:8px}
.espan{font-family:var(--mono);font-size:9px;color:var(--soft);margin-left:3px}
.ent .edge{font-family:var(--sans);font-size:12.5px;color:var(--ink);padding:3px 0;
 border-top:1px solid var(--hair2);line-height:1.35}
.ent .edge b{font-family:var(--mono);font-size:9px;letter-spacing:.06em;text-transform:uppercase;
 color:var(--gold);margin-right:5px}
.ent .cev{font-family:var(--serif);font-size:13px;color:var(--soft);margin-top:5px;
 border-top:1px solid var(--hair2);padding-top:5px}
"""

_JS = r"""
(function(){
  // expand/collapse threads
  document.querySelectorAll(".thread .thead").forEach(function(h){
    h.addEventListener("click",function(){h.parentNode.classList.toggle("open");});
  });
  // domain filter: isolate a domain's card (and dim non-matching threads)
  var chips=[].slice.call(document.querySelectorAll(".fchip"));
  var cards=[].slice.call(document.querySelectorAll(".card[data-dom]"));
  chips.forEach(function(ch){ch.addEventListener("click",function(){
    chips.forEach(function(x){x.classList.remove("on");}); ch.classList.add("on");
    var d=ch.getAttribute("data-dom");
    cards.forEach(function(c){
      c.style.display=(d==="all"||c.getAttribute("data-dom")===d)?"":"none";});
  });});
  // threads-by-domain chart
  try{
    var raw=document.getElementById("ws-data");
    var th=(raw?JSON.parse(raw.textContent||"{}"):{}).threads||[];
    var el=document.getElementById("ws-plot");
    if(el&&th.length&&window.Plot){
      el.appendChild(Plot.plot({
        height:Math.max(200,th.length*28),marginLeft:250,marginRight:30,
        style:{background:"transparent",fontSize:"11px",color:"#1C1A14"},
        x:{label:"domains spanned →",grid:true,ticks:5},
        y:{label:null},
        color:{type:"linear",scheme:"YlOrRd",legend:true,label:"sources"},
        marks:[
          Plot.barX(th,{y:"label",x:"domains",fill:"sources",sort:{y:"x",reverse:true},
            tip:true,rx:2,
            title:function(d){return d.label+"\n"+d.domains+" domains · "+d.sources+" sources";}})
        ]
      }));
    }
  }catch(e){if(window.console)console.error(e);}
})();
"""


_MAP_JS = r"""
(function(){
  var node=document.getElementById("ws-map-svg");
  var raw=document.getElementById("ws-map");
  if(!node||!raw||!window.d3||!window.topojson) return;
  var data; try{data=JSON.parse(raw.textContent||"{}");}catch(e){return;}
  var W=860,H=645,base=(window.WS_ASSET_BASE||"../../");
  var bb=data.bbox||[22,44,40.5,53];
  var svg=d3.select(node).attr("viewBox","0 0 "+W+" "+H);
  // MultiPoint of the bbox corners — avoids d3-geo spherical winding ambiguity
  // (a wrong-wound Polygon fits the whole globe instead of the rectangle).
  var bboxFeat={type:"MultiPoint",coordinates:[[bb[0],bb[1]],[bb[2],bb[1]],
    [bb[2],bb[3]],[bb[0],bb[3]]]};
  var proj=d3.geoMercator().fitExtent([[14,14],[W-14,H-14]],bboxFeat);
  var path=d3.geoPath(proj);
  var tip=document.getElementById("ws-map-tip");
  function showTip(html,x,y){if(!tip)return;tip.innerHTML=html;tip.style.opacity=1;
    tip.style.left=Math.min(x+12,W-10)+"px";tip.style.top=(y+12)+"px";}
  function hideTip(){if(tip)tip.style.opacity=0;}

  svg.append("rect").attr("class","sea").attr("width",W).attr("height",H);
  var g=svg.append("g");
  // graticule
  g.append("path").datum(d3.geoGraticule().step([2,2])()).attr("class","grat").attr("d",path);

  fetch(base+"assets/vendor/countries-50m.json").then(function(r){return r.json();})
   .then(function(world){
     var feats=topojson.feature(world,world.objects.countries).features;
     g.selectAll("path.land").data(feats).enter().append("path")
       .attr("class",function(d){return (+d.id===804)?"ua":"land";}).attr("d",path);
     drawOverlays();
   }).catch(function(){drawOverlays();});

  function drawOverlays(){
    // frontline outlines drawn as LineStrings (tracing only — avoids d3-geo
    // spherical polygon-fill complement when ring winding is inconsistent)
    (data.frontline||[]).forEach(function(ring){
      g.append("path").datum({type:"LineString",coordinates:ring})
        .attr("class","front").attr("d",path);
    });
    // alert oblast rings
    (data.alerts||[]).forEach(function(a){
      var p=proj([a.lon,a.lat]); if(!p)return;
      g.append("circle").attr("class","alert").attr("cx",p[0]).attr("cy",p[1]).attr("r",13);
    });
    // project all event points
    var pts=(data.points||[]).map(function(d){var p=proj([d.lon,d.lat]);return p?{x:p[0],y:p[1],d:d}:null;})
                .filter(Boolean);
    // FIRMS fires: circles, radius scaled by FRP (MW), filled by confidence
    var fireCol={high:"#C0392B",nominal:"#E8731C",low:"#F0B429"};
    g.selectAll("circle.fire").data(pts.filter(function(o){return o.d.kind==="fire";}))
      .enter().append("circle").attr("class","fire")
      .attr("cx",function(o){return o.x;}).attr("cy",function(o){return o.y;})
      .attr("r",function(o){return Math.max(1.5,Math.min(8,Math.sqrt((o.d.frp||0)+0.5)*1.4));})
      .attr("fill",function(o){return fireCol[o.d.conf]||fireCol.nominal;})
      .on("mousemove",function(ev,o){showTip(
        "FIRMS thermal anomaly<br>FRP "+(o.d.frp||0)+" MW · "+(o.d.conf||"nominal")+" confidence",
        o.x,o.y);}).on("mouseout",hideTip);
    // ACLED conflict events: diamonds, size scaled by fatalities, hue by event type
    function diamond(s){return "M0,"+(-s)+"L"+s+",0L0,"+s+"L"+(-s)+",0Z";}
    function confCol(t){t=t||"";return /shelling|artillery|missile|drone|air|strike|bomb/.test(t)
      ? "#7E1F17" : /armed clash|battle|attack/.test(t) ? "#C0392B" : "#9A6B00";}
    g.selectAll("path.conf").data(pts.filter(function(o){return o.d.kind==="conflict";}))
      .enter().append("path").attr("class","conf")
      .attr("d",function(o){return diamond(Math.max(3,Math.sqrt((o.d.fatalities||0)+1)*2.4));})
      .attr("transform",function(o){return "translate("+o.x+","+o.y+")";})
      .attr("fill",function(o){return confCol(o.d.etype);})
      .on("mousemove",function(ev,o){showTip(
        "Conflict event"+(o.d.etype?" · "+o.d.etype:"")+"<br>"+(o.d.fatalities||0)+" fatalities"
        +(o.d.text?"<br>"+o.d.text:""),o.x,o.y);}).on("mouseout",hideTip);
    // cities
    var cg=g.append("g");
    (data.cities||[]).forEach(function(c){
      var p=proj([c.lon,c.lat]); if(!p)return;
      cg.append("circle").attr("class","city").attr("cx",p[0]).attr("cy",p[1]).attr("r",2.4);
      cg.append("text").attr("class","citylbl").attr("x",p[0]+4).attr("y",p[1]+3).text(c.name);
    });
  }
  // pan + zoom
  svg.call(d3.zoom().scaleExtent([1,9]).on("zoom",function(ev){
    g.attr("transform",ev.transform);
    g.selectAll("circle.fire,path.conf,circle.city").attr("vector-effect","non-scaling-stroke");
  }));
})();
"""


def render_homepage(today: date, out_root) -> Path:
    """Top-level dist/index.html — the live WORLDSCOPE homepage, with assets
    referenced at ./ (root-relative). Called by tools/render_brief.py."""
    out_root = Path(out_root)
    return render(rr._effective_date(today), out=out_root / "index.html", asset_base="./")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--homepage", action="store_true",
                    help="write dist/index.html (root assets) instead of the mockup")
    args = ap.parse_args(argv)
    today = rr._effective_date(date.fromisoformat(args.date))
    if args.homepage:
        out = render_homepage(date.fromisoformat(args.date), REPO / "dist")
    else:
        out = render(today)
    print(f"[board] wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
