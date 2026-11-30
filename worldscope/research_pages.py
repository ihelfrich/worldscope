"""Public pages for the research desk and for story threads.

    dist/research/index.html             record, agenda, live questions, forecasts
    dist/research/assessments/<id>.html  standing judgment per theater
    dist/threads/index.html              every open thread and its trajectory

Rendered from ``research/`` and ``lake/threads/threads.json``. Text written by
the routine is treated like any other outside text: escaped, and only http
links are made clickable.
"""
from __future__ import annotations

import html
import json
from datetime import date
from pathlib import Path
from typing import Optional

from . import research_grading, research_state, theaters as theaters_module
from . import threads as threads_module

KIND_LABELS = {
    "forecast_due": "Forecast to resolve", "question_due": "Question due",
    "theater_anomaly": "Theater above its norm", "contradicted_claim": "Sources disagree",
    "followup_claim": "Flagged for follow-up", "new_thread": "New story",
    "building_thread": "Story still widening", "radar_surge": "Surge",
}


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _href(url) -> str:
    url = str(url or "")
    return html.escape(url, quote=True) if url.startswith(("https://", "http://")) else "#"


def _markdown(text: str) -> str:
    """Markdown to HTML with raw HTML in the source neutralised first."""
    import markdown

    return markdown.markdown(text.replace("<", "&lt;"), extensions=["tables"])


def _pct(p) -> str:
    try:
        return f"{round(float(p) * 100)}%"
    except (TypeError, ValueError):
        return "?"


def _theater_name(theater_id: str) -> str:
    theater = theaters_module.by_id(theater_id or "")
    return theater.name if theater else "Global"


def _question_html(q: dict) -> str:
    bars = []
    for h in sorted(q.get("hypotheses") or [], key=lambda h: -float(h.get("probability") or 0)):
        width = max(1, round(float(h.get("probability") or 0) * 100))
        bars.append(
            f'<div class="mt-1"><div class="font-sans text-xs text-ink">{_pct(h.get("probability"))} '
            f'· {_esc(h.get("statement"))}</div>'
            f'<div class="bg-mist h-1.5"><div class="bg-navy h-1.5" style="width:{width}%"></div></div></div>')
    answer = (f'<p class="font-sans text-sm mt-2"><strong>Answer:</strong> {_esc(q.get("answer"))}</p>'
              if q.get("status") == "answered" else "")
    return (f'<article class="border border-mist bg-white p-4 mb-3">'
            f'<div class="font-sans text-xs text-slate">{_esc(_theater_name(q.get("theater")))} · '
            f'{_esc(q.get("status"))} · opened {_esc(q.get("opened"))} · updated {_esc(q.get("updated"))}'
            f'{" · next look " + _esc(q.get("next_check")) if q.get("next_check") else ""}</div>'
            f'<h3 class="font-serif text-lg text-navy mt-1">{_esc(q.get("question"))}</h3>'
            f'{"".join(bars)}{answer}</article>')


def _forecast_rows(forecasts: list[dict], today: date) -> str:
    rows = []
    for f in sorted(forecasts, key=lambda f: str(f.get("resolve_by")), reverse=True)[:80]:
        res = f.get("resolution")
        if isinstance(res, dict):
            state = "came true" if res.get("outcome") else "did not happen"
            note = _esc(res.get("basis"))
        elif str(f.get("resolve_by")) <= today.isoformat():
            state, note = "overdue, unresolved", ""
        else:
            state, note = "open", ""
        rows.append(f'<tr><td class="pr-3 align-top">{_esc(f.get("made"))}</td>'
                    f'<td class="pr-3 align-top">{_pct(f.get("probability"))}</td>'
                    f'<td class="pr-3 align-top">{_esc(f.get("statement"))}'
                    f'<div class="text-xs text-slate">{note}</div></td>'
                    f'<td class="pr-3 align-top">{_esc(f.get("resolve_by"))}</td>'
                    f'<td class="align-top">{state}</td></tr>')
    if not rows:
        return '<p class="font-sans text-sm text-slate">No forecasts have been made yet.</p>'
    return ('<table class="font-sans text-sm w-full"><thead><tr class="text-left text-slate">'
            '<th>Made</th><th>Said</th><th>Call</th><th>Due</th><th>Result</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def _calibration(record: dict) -> str:
    if not record["bands"]:
        return ""
    rows = "".join(f'<tr><td class="pr-4">{_esc(b["band"])}</td><td class="pr-4">{b["n"]}</td>'
                   f'<td class="pr-4">{_pct(b["mean_forecast"])}</td>'
                   f'<td>{_pct(b["came_true"])}</td></tr>' for b in record["bands"])
    return ('<table class="font-sans text-sm mb-4"><thead><tr class="text-left text-slate">'
            '<th class="pr-4">Said</th><th class="pr-4">Calls</th><th class="pr-4">Average said</th>'
            f'<th>Came true</th></tr></thead><tbody>{rows}</tbody></table>')


def _agenda_html(agenda: Optional[dict]) -> str:
    candidates = (agenda or {}).get("candidates") or []
    if not candidates:
        return '<p class="font-sans text-sm text-slate">Nothing on the agenda today.</p>'
    items = []
    for c in candidates[:15]:
        evidence = "".join(f' <a class="text-navy" href="{_href(e.get("url"))}" rel="noopener noreferrer">source</a>'
                           for e in c.get("evidence") or [])
        items.append(f'<li class="py-1.5 border-b border-mist/60"><span class="font-sans text-xs text-slate">'
                     f'{_esc(KIND_LABELS.get(c.get("kind"), c.get("kind")))} · '
                     f'{_esc(_theater_name(c.get("theater")))}</span><br>{_esc(c.get("title"))}{evidence}</li>')
    return f'<ol class="list-none p-0 m-0">{"".join(items)}</ol>'


def build(out_root: Path, today: Optional[date] = None, *, research_root: Optional[Path] = None,
          registry_path: Optional[Path] = None) -> dict:
    from .site_builder import _wrap

    today = today or date.today()
    root = research_root or research_state.ROOT
    questions = research_state.load_questions(root)
    forecasts = research_state.load_forecasts(root)
    record = research_grading.track_record(forecasts, today)
    try:
        agenda = json.loads((root / "candidates" / f"{today.isoformat()}.json").read_text("utf-8"))
    except (OSError, ValueError):
        agenda = None

    out = Path(out_root) / "research"
    (out / "assessments").mkdir(parents=True, exist_ok=True)

    assessment_links = []
    for path in sorted((root / "assessments").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        name = _theater_name(path.stem)
        body = f'<div class="prose max-w-none">{_markdown(text)}</div>'
        (out / "assessments" / f"{path.stem}.html").write_text(
            _wrap(f"Assessment: {name}", body,
                  [("Today", "../../index.html"), ("Research", "../"), (name, "")],
                  base="../../"), encoding="utf-8")
        assessment_links.append(f'<li><a class="text-navy" href="assessments/{_esc(path.stem)}.html">'
                                f'{_esc(name)}</a></li>')
    assessments_html = (f'<ul class="font-sans text-sm list-disc pl-5">{"".join(assessment_links)}</ul>'
                        if assessment_links else
                        '<p class="font-sans text-sm text-slate">No standing assessment has been written yet.</p>')

    live = [q for q in questions if q.get("status") in ("open", "active")]
    closed = [q for q in questions if q.get("status") == "answered"]
    live_html = ("".join(_question_html(q) for q in sorted(live, key=lambda q: str(q.get("updated")), reverse=True))
                 or '<p class="font-sans text-sm text-slate">No question is open yet. The agenda below is '
                    'what the desk would look at first.</p>')
    body = f"""
<h1 class="font-serif text-3xl text-navy mb-1">Research desk</h1>
<p class="font-sans text-sm text-slate mb-5">Open questions, standing assessments and dated calls,
as of {_esc(today.isoformat())}. Forecasts are never edited after they are made; they are resolved
with a stated basis and scored.</p>
<section class="mb-8"><h2 class="font-serif text-xl text-navy mb-2">Track record</h2>
<p class="font-sans text-sm mb-3">{_esc(research_grading.verdict(record))}
{record['open']} open, {record['overdue']} overdue.</p>{_calibration(record)}</section>
<div class="grid lg:grid-cols-2 gap-8">
<section><h2 class="font-serif text-xl text-navy mb-2">Open questions ({len(live)})</h2>{live_html}</section>
<section><h2 class="font-serif text-xl text-navy mb-2">Today's agenda</h2>{_agenda_html(agenda)}</section>
</div>
<section class="mt-8"><h2 class="font-serif text-xl text-navy mb-2">Standing assessments</h2>{assessments_html}</section>
<section class="mt-8"><h2 class="font-serif text-xl text-navy mb-2">Forecasts</h2>{_forecast_rows(forecasts, today)}</section>
<section class="mt-8"><h2 class="font-serif text-xl text-navy mb-2">Answered ({len(closed)})</h2>
{"".join(_question_html(q) for q in closed[:20]) or '<p class="font-sans text-sm text-slate">None yet.</p>'}</section>
"""
    (out / "index.html").write_text(
        _wrap("Research desk", body, [("Today", "../index.html"), ("Research", "")],
              base="../", description="WORLDSCOPE research desk"), encoding="utf-8")

    # Threads.
    registry = threads_module.load(registry_path)
    rows = []
    for thread in registry.get("threads", []):
        if thread.get("status") == "closed":
            continue
        series = threads_module.trajectory(thread, today)
        peak = max(series) or 1
        bars = "".join(f'<span title="{v} outlets" style="display:inline-block;width:6px;margin-right:1px;'
                       f'background:#14284b;height:{max(1, round(18 * v / peak))}px"></span>' for v in series)
        rows.append(f'<tr class="border-b border-mist/60"><td class="py-1.5 pr-3 align-top">'
                    f'<a class="text-navy" href="{_href(thread.get("latest_url"))}" rel="noopener noreferrer">'
                    f'{_esc(thread.get("latest_title") or thread.get("title"))}</a>'
                    f'<div class="font-sans text-xs text-slate">{_esc(threads_module.describe(thread, today))}'
                    f' · first seen {_esc(thread.get("first_seen"))}</div></td>'
                    f'<td class="align-bottom whitespace-nowrap">{bars}</td></tr>')
    threads_body = f"""
<h1 class="font-serif text-3xl text-navy mb-1">Story threads</h1>
<p class="font-sans text-sm text-slate mb-5">{len(rows)} stories being followed across days. A thread is the
same story under changing headlines; the bars are outlets per day over the last week.</p>
<table class="w-full"><tbody>{"".join(rows) or '<tr><td class="font-sans text-sm text-slate">No threads yet.</td></tr>'}</tbody></table>
"""
    threads_out = Path(out_root) / "threads"
    threads_out.mkdir(parents=True, exist_ok=True)
    (threads_out / "index.html").write_text(
        _wrap("Story threads", threads_body, [("Today", "../index.html"), ("Threads", "")],
              base="../", description="WORLDSCOPE story threads"), encoding="utf-8")
    return {"questions": len(questions), "live": len(live), "forecasts": len(forecasts),
            "assessments": len(assessment_links), "threads": len(rows)}
