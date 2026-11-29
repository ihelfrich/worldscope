"""Per-theater pages: what happened in each place, against its own baseline.

For every theater in ``theaters.yaml`` this rolls the day's lake files into
one view: conflict incidents, fire activity, local reporting, humanitarian
reports and wider press, plus two baselines (incidents and fire detections
against the trailing 28 days). Output:

    dist/theaters/index.html            all theaters, with today's flags
    dist/theaters/<id>/index.html       one theater, with a map
    dist/theaters/<id>/data.json        the same data, for the map and reuse
    dist/theaters/theaters.json         summary used by the board and the
                                        research agenda

Everything is read from ``lake/sections/<section>/<day>/raw.jsonl``; nothing
is fetched here.
"""
from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Iterable, Optional

from . import theaters as theaters_module
from .theaters import Theater

LAKE_SECTIONS = Path(__file__).resolve().parent.parent / "lake" / "sections"
BASELINE_DAYS = 28
MIN_BASELINE_DAYS = 7          # fewer days of history than this: no verdict
INCIDENT_WINDOW_DAYS = 3
FIRE_FLAG_RATIO, FIRE_FLAG_MIN = 2.0, 50
INCIDENT_FLAG_RATIO, INCIDENT_FLAG_MIN = 2.0, 4
# Sections that are a theater's own press, counted as local reporting there.
LOCAL_SECTIONS = {"ukraine": ("ukrainian_internal",)}
PRESS_SECTIONS = ("foreign_news", "gdelt_regions", "gdelt_gkg", "conflict",
                  "russian_internal", "chinese_internal")


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def read_day(section: str, day: date, root: Optional[Path] = None) -> list[dict]:
    path = (root or LAKE_SECTIONS) / section / day.isoformat() / "raw.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _extra(rec: dict) -> dict:
    extra = rec.get("extra")
    return extra if isinstance(extra, dict) else {}


def _title(rec: dict) -> str:
    extra = _extra(rec)
    return str(extra.get("title_en") or (rec.get("original_text") or "").split(" — ")[0])


def _is_error(rec: dict) -> bool:
    return bool(_extra(rec).get("_error")) or "[feed error]" in (rec.get("original_text") or "")


def _num(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- #
# Baselines
# --------------------------------------------------------------------------- #

def baseline(today_value: float, history: list[float], *, ratio: float,
             floor: float) -> dict:
    """Compare today with the median of the days we have.

    ``history`` holds one value per earlier day that has data; days with no
    file are not zeros and are left out. With too little history the verdict
    is "no baseline" rather than a guess.
    """
    out = {"today": today_value, "days": len(history), "median": None,
           "ratio": None, "flag": False, "verdict": "no baseline yet"}
    if len(history) < MIN_BASELINE_DAYS:
        return out
    med = median(history)
    out["median"] = med
    if med > 0:
        out["ratio"] = round(today_value / med, 2)
    out["flag"] = today_value >= floor and today_value >= ratio * max(med, 1.0)
    if out["flag"]:
        out["verdict"] = "well above its 28-day norm"
    elif med > 0 and today_value <= med / ratio:
        out["verdict"] = "below its 28-day norm"
    else:
        out["verdict"] = "within its 28-day norm"
    return out


def _fire_total(records: Iterable[dict], theater: Theater) -> Optional[float]:
    for rec in records:
        extra = _extra(rec)
        if extra.get("zone_summary") and extra.get("zone") == theater.name:
            return _num(extra.get("detections"))
    return None


def _incidents_for(records: Iterable[dict], theater: Theater) -> list[dict]:
    return [rec for rec in records if _extra(rec).get("theater") == theater.id]


# --------------------------------------------------------------------------- #
# Rollup
# --------------------------------------------------------------------------- #

def _link(rec: dict, **more) -> dict:
    return {"title": _title(rec)[:220], "url": rec.get("original_url") or "",
            "date": rec.get("record_date") or "", "source": rec.get("source_id") or "",
            **more}   # a caller's own title wins


def rollup(theater: Theater, day: date, root: Optional[Path] = None) -> dict:
    """Everything known about one theater on ``day``."""
    def days_back(section: str, n: int) -> list[tuple[date, list[dict]]]:
        out = []
        for back in range(1, n + 1):
            d = day - timedelta(days=back)
            if ((root or LAKE_SECTIONS) / section / d.isoformat() / "raw.jsonl").exists():
                out.append((d, read_day(section, d, root)))
        return out

    # Conflict incidents: today for the count, a short window for the list.
    events_today = _incidents_for(read_day("conflict_events", day, root), theater)
    events_recent = list(events_today)
    for d, recs in days_back("conflict_events", INCIDENT_WINDOW_DAYS - 1):
        events_recent.extend(_incidents_for(recs, theater))
    seen, incidents = set(), []
    for rec in events_recent:
        if rec.get("id") in seen:
            continue
        seen.add(rec.get("id"))
        extra = _extra(rec)
        incidents.append(_link(
            rec, kind=extra.get("kind"), place=extra.get("place"),
            title=f"{str(extra.get('kind') or 'incident').capitalize()} reported at "
                  f"{extra.get('place') or 'an unnamed place'}",
            lat=extra.get("latitude"), lon=extra.get("longitude"),
            outlets=int(_num(extra.get("outlets")))))
    incidents.sort(key=lambda i: (i["date"], i["outlets"]), reverse=True)
    incident_history = [float(len(_incidents_for(recs, theater)))
                        for _, recs in days_back("conflict_events", BASELINE_DAYS)]
    incident_base = baseline(float(len(events_today)), incident_history,
                             ratio=INCIDENT_FLAG_RATIO, floor=INCIDENT_FLAG_MIN)

    # Fires: the zone total for the baseline, clusters for the map.
    fires_today = read_day("firms", day, root)
    fire_total = _fire_total(fires_today, theater)
    fire_history = [v for _, recs in days_back("firms", BASELINE_DAYS)
                    if (v := _fire_total(recs, theater)) is not None]
    fire_base = (baseline(fire_total, fire_history, ratio=FIRE_FLAG_RATIO,
                          floor=FIRE_FLAG_MIN) if fire_total is not None else None)
    fires = []
    for rec in fires_today:
        extra = _extra(rec)
        if extra.get("zone_summary") or extra.get("zone") != theater.name:
            continue
        fires.append({"lat": extra.get("latitude"), "lon": extra.get("longitude"),
                      "frp": _num(extra.get("frp")),
                      "detections": int(_num(extra.get("detections")) or 1),
                      "url": rec.get("original_url") or ""})
    fires.sort(key=lambda f: f["frp"], reverse=True)

    # Reporting.
    local = [_link(rec, outlet=_extra(rec).get("source_label"),
                   lang=rec.get("original_lang") or "en",
                   untranslated=bool(_extra(rec).get("untranslated")))
             for rec in read_day("theater_news", day, root)
             if _extra(rec).get("theater") == theater.id and not _is_error(rec)]
    for section in LOCAL_SECTIONS.get(theater.id, ()):
        local += [_link(rec, outlet=_extra(rec).get("source_label"),
                        lang=rec.get("original_lang") or "en",
                        untranslated=(rec.get("original_lang") not in (None, "en")
                                      and not _extra(rec).get("title_en")))
                  for rec in read_day(section, day, root) if not _is_error(rec)]
    humanitarian = [_link(rec) for section in ("reliefweb", "outbreaks", "who_don")
                    for rec in read_day(section, day, root)
                    if not _is_error(rec) and theater.matches_text(rec.get("original_text") or "")]
    press, press_seen = [], set()
    for section in PRESS_SECTIONS:
        for rec in read_day(section, day, root):
            url = rec.get("original_url") or ""
            if _is_error(rec) or url in press_seen:
                continue
            if theater.matches_text(_title(rec)):
                press_seen.add(url)
                press.append(_link(rec, section=section))

    flags = []
    if incident_base["flag"]:
        flags.append(f"{len(events_today)} conflict incidents reported today against a "
                     f"28-day median of {incident_base['median']:g}")
    if fire_base and fire_base["flag"]:
        flags.append(f"{int(fire_total)} fire detections today against a 28-day median of "
                     f"{fire_base['median']:g}")

    return {
        "id": theater.id, "name": theater.name, "bbox": list(theater.bbox),
        "date": day.isoformat(),
        "counts": {"incidents_today": len(events_today), "incidents_recent": len(incidents),
                   "fire_detections": int(fire_total) if fire_total is not None else None,
                   "local_reports": len(local), "humanitarian": len(humanitarian),
                   "press": len(press)},
        "baselines": {"incidents": incident_base, "fires": fire_base},
        "flags": flags,
        "incidents": incidents[:60], "fires": fires[:40],
        "local": local[:40], "humanitarian": humanitarian[:20], "press": press[:25],
    }


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _href(url: str) -> str:
    url = str(url or "")
    return html.escape(url, quote=True) if url.startswith(("https://", "http://")) else "#"


def _items(rows: list[dict], describe) -> str:
    if not rows:
        return '<p class="text-slate text-sm">Nothing today.</p>'
    lis = []
    for row in rows:
        lis.append(f'<li class="py-1.5 border-b border-mist/60">'
                   f'<a class="text-navy hover:text-gold" href="{_href(row.get("url"))}" '
                   f'rel="noopener noreferrer">{_esc(row.get("title"))}</a>'
                   f'<div class="text-xs text-slate font-sans">{describe(row)}</div></li>')
    return f'<ul class="list-none p-0 m-0">{"".join(lis)}</ul>'


def _baseline_line(label: str, base: Optional[dict], unit: str) -> str:
    if base is None:
        return f"<li><strong>{_esc(label)}:</strong> no data today</li>"
    detail = (f"28-day median {base['median']:g}, {base['days']} days of history"
              if base["median"] is not None else f"{base['days']} days of history so far")
    return (f"<li><strong>{_esc(label)}:</strong> {base['today']:g} {_esc(unit)} today, "
            f"{_esc(base['verdict'])} ({_esc(detail)})</li>")


MAP_SCRIPT = """
(function () {
  var data = JSON.parse(document.getElementById('theater-data').textContent);
  var el = document.getElementById('theater-map');
  if (!window.d3 || !window.topojson || !el) return;
  var w = el.clientWidth || 720, h = Math.round(w * 0.6);
  var b = data.bbox;
  var box = {type: 'Feature', geometry: {type: 'Polygon', coordinates: [[
    [b[0], b[1]], [b[0], b[3]], [b[2], b[3]], [b[2], b[1]], [b[0], b[1]]]]}};
  var proj = d3.geoMercator().fitSize([w, h], box);
  var path = d3.geoPath(proj);
  var svg = d3.select(el).append('svg').attr('viewBox', '0 0 ' + w + ' ' + h)
    .attr('role', 'img').attr('aria-label', 'Map of ' + data.name);
  svg.append('rect').attr('width', w).attr('height', h).attr('fill', '#eef2f6');
  d3.json(el.dataset.world).then(function (world) {
    svg.append('g').selectAll('path')
      .data(topojson.feature(world, world.objects.countries).features)
      .join('path').attr('d', path).attr('fill', '#fbfaf6').attr('stroke', '#9aa5b1')
      .attr('stroke-width', 0.6);
    var fires = svg.append('g');
    data.fires.forEach(function (f) {
      if (f.lat == null || f.lon == null) return;
      var p = proj([f.lon, f.lat]);
      fires.append('circle').attr('cx', p[0]).attr('cy', p[1])
        .attr('r', Math.max(2, Math.min(9, Math.sqrt(f.frp) / 3)))
        .attr('fill', '#d97706').attr('fill-opacity', 0.45)
        .append('title').text('Fire cluster: ' + f.detections + ' detections, ' + Math.round(f.frp) + ' MW');
    });
    var inc = svg.append('g');
    data.incidents.forEach(function (i) {
      if (i.lat == null || i.lon == null) return;
      var p = proj([i.lon, i.lat]);
      inc.append('a').attr('href', i.url).attr('rel', 'noopener noreferrer')
        .append('circle').attr('cx', p[0]).attr('cy', p[1])
        .attr('r', Math.max(4, Math.min(11, 3 + i.outlets / 2)))
        .attr('fill', '#b91c1c').attr('fill-opacity', 0.75).attr('stroke', '#fff')
        .append('title').text(i.kind + ' reported at ' + i.place + ' (' + i.outlets + ' outlets, ' + i.date + ')');
    });
  });
})();
"""


def render_theater(data: dict, *, base: str = "../../") -> str:
    from .site_builder import _wrap

    counts, bases = data["counts"], data["baselines"]
    flags = "".join(f'<li class="text-crimson font-semibold">{_esc(f)}</li>'
                    for f in data["flags"])
    payload = json.dumps({k: data[k] for k in ("name", "bbox", "incidents", "fires")},
                         ensure_ascii=False).replace("</", "<\\/")
    body = f"""
<h1 class="font-serif text-3xl text-navy mb-1">{_esc(data['name'])}</h1>
<p class="font-sans text-sm text-slate mb-4">Theater view for {_esc(data['date'])}.
{counts['incidents_today']} conflict incidents reported today,
{counts['local_reports']} local reports, {counts['humanitarian']} humanitarian or health reports.</p>
<ul class="font-sans text-sm mb-5 list-disc pl-5">
{flags}
{_baseline_line('Conflict incidents', bases['incidents'], 'incidents')}
{_baseline_line('Fire detections', bases['fires'], 'detections')}
</ul>
<div id="theater-map" data-world="{base}assets/vendor/countries-50m.json"
     class="border border-mist mb-2" style="max-width:900px"></div>
<p class="font-sans text-xs text-slate mb-6">Red: conflict incidents reported by two or more outlets in
the last {INCIDENT_WINDOW_DAYS} days, machine-coded from news by GDELT and not verified. Orange: VIIRS fire
clusters in the last 24 hours (NASA FIRMS); most fires are agricultural or seasonal, which is why the
baseline above matters more than the dots.</p>
<div class="grid lg:grid-cols-2 gap-8">
<section><h2 class="font-serif text-xl text-navy mb-2">Conflict incidents</h2>
{_items(data['incidents'], lambda r: f"{_esc(r.get('date'))} · {_esc(r.get('kind'))} · {_esc(r.get('outlets'))} outlets")}
</section>
<section><h2 class="font-serif text-xl text-navy mb-2">Local reporting</h2>
{_items(data['local'], lambda r: f"{_esc(r.get('outlet'))} · {_esc(r.get('lang'))}" + (" · original language, not translated" if r.get('untranslated') else ""))}
</section>
<section><h2 class="font-serif text-xl text-navy mb-2">Humanitarian and health</h2>
{_items(data['humanitarian'], lambda r: f"{_esc(r.get('date'))} · {_esc(r.get('source'))}")}
</section>
<section><h2 class="font-serif text-xl text-navy mb-2">Wider press</h2>
{_items(data['press'], lambda r: f"{_esc(r.get('date'))} · {_esc(r.get('source'))}")}
</section>
</div>
<script type="application/json" id="theater-data">{payload}</script>
<script src="{base}assets/vendor/d3.min.js"></script>
<script src="{base}assets/vendor/topojson-client.min.js"></script>
<script>{MAP_SCRIPT}</script>
"""
    return _wrap(data["name"], body, [("Today", f"{base}index.html"),
                                     ("Theaters", "../"), (data["name"], "")],
                 base=base, description=f"WORLDSCOPE theater view: {data['name']}")


def render_index(rollups: list[dict], day: date, *, base: str = "../") -> str:
    from .site_builder import _wrap

    cards = []
    for data in sorted(rollups, key=lambda d: (not d["flags"], -d["counts"]["incidents_today"])):
        counts = data["counts"]
        flag = (f'<div class="text-crimson font-semibold text-xs mt-1">{_esc(data["flags"][0])}</div>'
                if data["flags"] else "")
        fires = "no fire data" if counts["fire_detections"] is None else f'{counts["fire_detections"]} fire detections'
        cards.append(
            f'<a class="block border border-mist bg-white p-4 no-underline hover:border-gold" '
            f'href="{_esc(data["id"])}/"><div class="font-serif text-lg text-navy">{_esc(data["name"])}</div>'
            f'<div class="font-sans text-xs text-slate mt-1">{counts["incidents_today"]} incidents · '
            f'{fires} · {counts["local_reports"]} local reports · {counts["humanitarian"]} humanitarian</div>'
            f'{flag}</a>')
    body = f"""
<h1 class="font-serif text-3xl text-navy mb-1">Theaters</h1>
<p class="font-sans text-sm text-slate mb-5">{len(rollups)} theaters for {_esc(day.isoformat())}.
Flagged theaters, where today is well above the place's own 28-day norm, are listed first.</p>
<div class="grid md:grid-cols-2 lg:grid-cols-3 gap-4">{''.join(cards)}</div>
"""
    return _wrap("Theaters", body, [("Today", f"{base}index.html"), ("Theaters", "")],
                 base=base, description="WORLDSCOPE theaters")


def build(out_root: Path, day: Optional[date] = None, root: Optional[Path] = None) -> dict:
    """Write every theater page and the summary JSON. Returns the summary."""
    day = day or date.today()
    out_dir = Path(out_root) / "theaters"
    out_dir.mkdir(parents=True, exist_ok=True)
    rollups = [rollup(theater, day, root) for theater in theaters_module.load()]
    for data in rollups:
        folder = out_dir / data["id"]
        folder.mkdir(exist_ok=True)
        (folder / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
        (folder / "index.html").write_text(render_theater(data), encoding="utf-8")
    (out_dir / "index.html").write_text(render_index(rollups, day), encoding="utf-8")
    summary = {"date": day.isoformat(), "theaters": [
        {"id": d["id"], "name": d["name"], "counts": d["counts"], "flags": d["flags"],
         "baselines": d["baselines"]} for d in rollups]}
    (out_dir / "theaters.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
    return summary
