"""Search over everything collected, with no server.

The site is static, so search is an index built at publish time and a page
that reads it in the browser:

    dist/search/index.html          the page
    dist/search/manifest.json       which days exist, newest first, with counts
    dist/search/days/<date>.json    one compact file per day

The page loads the newest days first and older ones on request, so the first
search costs about a megabyte, not the whole archive. Each row is
``[title, url, section, source, language, theater]``; the day is the file.
"""
from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import signals, theaters as theaters_module

LAKE_SECTIONS = Path(__file__).resolve().parent.parent / "lake" / "sections"
DAYS = 21
MAX_TITLE = 200
# Rows that are measurements, not things to read. Conflict incidents stay:
# each links to the reporting behind it.
SKIP_SECTIONS = frozenset({"firms", "markets", "markets_global", "macro", "epss",
                           "paper_bets", "paper_bet_placement", "vip_flights", "weather"})


def _row(rec: dict, section: str) -> Optional[list]:
    extra = rec.get("extra") if isinstance(rec.get("extra"), dict) else {}
    if extra.get("_error") or "[feed error]" in (rec.get("original_text") or ""):
        return None
    url = rec.get("original_url") or ""
    if not url.startswith(("https://", "http://")):
        return None
    title = str(extra.get("title_en") or (rec.get("original_text") or "").split(" — ")[0]).strip()
    if len(title) < 8:
        return None
    theater = extra.get("theater")
    if not theater:
        hits = theaters_module.for_text(title)
        theater = hits[0].id if hits else ""
    source = str(extra.get("source_label") or rec.get("source_id") or section)
    return [title[:MAX_TITLE], url, section, source[:60], rec.get("original_lang") or "en",
            theater if theater != "global" else ""]


def day_rows(day: date, root: Optional[Path] = None) -> list[list]:
    root = root or LAKE_SECTIONS
    rows: list[list] = []
    seen: set[str] = set()
    if not root.exists():
        return rows
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_")):
        if folder.name in SKIP_SECTIONS:
            continue
        raw = folder / day.isoformat() / "raw.jsonl"
        if not raw.exists():
            continue
        for line in raw.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or (folder.name not in signals.TEMPLATED_SECTIONS
                                             and signals.is_noise_record(rec)):
                continue
            row = _row(rec, folder.name)
            if row is None or row[1] in seen:
                continue
            seen.add(row[1])
            rows.append(row)
    return rows


PAGE_SCRIPT = r"""
(function () {
  var base = 'days/', loaded = [], manifest = null, next = 0, rows = [];
  var q = document.getElementById('q'), out = document.getElementById('results'),
      status = document.getElementById('status'), more = document.getElementById('more'),
      fTheater = document.getElementById('f-theater'), fSection = document.getElementById('f-section'),
      fLang = document.getElementById('f-lang');
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) {
    return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
  function fill(select, values, labels) {
    values.forEach(function (v) { var o = document.createElement('option'); o.value = v;
      o.textContent = (labels && labels[v]) || v; select.appendChild(o); });
  }
  function loadDays(n) {
    var batch = manifest.days.slice(next, next + n); next += batch.length;
    return Promise.all(batch.map(function (d) {
      return fetch(base + d.date + '.json').then(function (r) { return r.json(); })
        .then(function (list) { list.forEach(function (row) { row.push(d.date); rows.push(row); });
          loaded.push(d.date); });
    })).then(function () {
      more.hidden = next >= manifest.days.length;
      more.textContent = 'Search ' + Math.min(7, manifest.days.length - next) + ' more days';
      run();
    });
  }
  function run() {
    var terms = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    var th = fTheater.value, sec = fSection.value, lang = fLang.value, hits = [];
    if (!terms.length && !th && !sec && !lang) {
      out.innerHTML = ''; status.textContent = rows.length.toLocaleString() + ' records from ' +
        loaded.length + ' of ' + manifest.days.length + ' days. Type to search.'; return;
    }
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (th && r[5] !== th) continue;
      if (sec && r[2] !== sec) continue;
      if (lang && r[4] !== lang) continue;
      var hay = (r[0] + ' ' + r[3]).toLowerCase(), ok = true;
      for (var t = 0; t < terms.length; t++) { if (hay.indexOf(terms[t]) < 0) { ok = false; break; } }
      if (ok) hits.push(r);
    }
    hits.sort(function (a, b) { return a[6] < b[6] ? 1 : a[6] > b[6] ? -1 : 0; });
    status.textContent = hits.length.toLocaleString() + ' matches in ' + loaded.length + ' of ' +
      manifest.days.length + ' days' + (hits.length > 200 ? ' (showing the newest 200)' : '');
    out.innerHTML = hits.slice(0, 200).map(function (r) {
      var safe = /^https?:\/\//.test(r[1]) ? esc(r[1]) : '#';
      return '<li class="py-1.5 border-b border-mist/60"><a class="text-navy hover:text-gold" href="' +
        safe + '" rel="noopener noreferrer">' + esc(r[0]) + '</a><div class="font-sans text-xs text-slate">' +
        esc(r[6]) + ' · ' + esc(r[3]) + ' · ' + esc(r[2].replace(/_/g, ' ')) +
        (r[4] !== 'en' ? ' · ' + esc(r[4]) : '') +
        (r[5] ? ' · ' + esc(manifest.theaters[r[5]] || r[5]) : '') + '</div></li>';
    }).join('');
  }
  fetch('manifest.json').then(function (r) { return r.json(); }).then(function (m) {
    manifest = m;
    fill(fTheater, Object.keys(m.theaters), m.theaters);
    fill(fSection, m.sections); fill(fLang, m.languages);
    var params = new URLSearchParams(location.search);
    if (params.get('q')) q.value = params.get('q');
    if (params.get('theater')) fTheater.value = params.get('theater');
    return loadDays(3);
  }).catch(function () { status.textContent = 'The search index could not be loaded.'; });
  [q, fTheater, fSection, fLang].forEach(function (el) { el.addEventListener('input', run); });
  more.addEventListener('click', function () { more.textContent = 'Loading…'; loadDays(7); });
})();
"""


def render_page(*, base: str = "../") -> str:
    from .site_builder import _wrap

    select = ('class="font-sans text-sm border border-mist bg-white px-2 py-1.5"')
    body = f"""
<h1 class="font-serif text-3xl text-navy mb-1">Search</h1>
<p class="font-sans text-sm text-slate mb-4">Every headline collected in the last {DAYS} days, across all
sources and languages. Words are matched against the headline and the outlet; all words must appear.</p>
<div class="flex flex-wrap gap-2 mb-3">
<input id="q" type="search" autofocus placeholder="e.g. el fasher, sanctions, cholera"
       aria-label="Search headlines" class="font-sans text-base border border-mist bg-white px-3 py-2 flex-1"
       style="min-width:16rem">
<select id="f-theater" aria-label="Theater" {select}><option value="">All theaters</option></select>
<select id="f-section" aria-label="Section" {select}><option value="">All sections</option></select>
<select id="f-lang" aria-label="Language" {select}><option value="">All languages</option></select>
</div>
<p id="status" class="font-sans text-xs text-slate mb-2" role="status">Loading the index…</p>
<ol id="results" class="list-none p-0 m-0"></ol>
<button id="more" type="button" hidden
        class="font-sans text-sm border border-mist bg-white px-3 py-1.5 mt-4">Search more days</button>
<script>{PAGE_SCRIPT}</script>
"""
    return _wrap("Search", body, [("Today", f"{base}index.html"), ("Search", "")],
                 base=base, description="Search WORLDSCOPE")


def build(out_root: Path, today: Optional[date] = None, *, days: int = DAYS,
          root: Optional[Path] = None) -> dict:
    today = today or date.today()
    out = Path(out_root) / "search"
    (out / "days").mkdir(parents=True, exist_ok=True)
    manifest_days, sections, languages, total = [], set(), set(), 0
    for back in range(days):
        day = today - timedelta(days=back)
        rows = day_rows(day, root)
        if not rows:
            continue
        (out / "days" / f"{day.isoformat()}.json").write_text(
            json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        manifest_days.append({"date": day.isoformat(), "count": len(rows)})
        sections.update(r[2] for r in rows)
        languages.update(r[4] for r in rows)
        total += len(rows)
    # Days that fell out of the window.
    keep = {d["date"] for d in manifest_days}
    for stale in (out / "days").glob("*.json"):
        if stale.stem not in keep:
            stale.unlink()
    manifest = {"generated": today.isoformat(), "days": manifest_days, "total": total,
                "sections": sorted(sections), "languages": sorted(languages),
                "theaters": {t.id: html.unescape(t.name) for t in theaters_module.load()}}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (out / "index.html").write_text(render_page(), encoding="utf-8")
    return manifest
