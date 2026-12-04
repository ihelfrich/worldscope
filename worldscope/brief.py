"""
brief.py — orchestrate one daily briefing run.

Each section resolves to a SectionState via the state machine in
sections/__init__.py. The orchestrator does NOT need to know how the
state was reached (fresh pull, carry-forward, stale-after-failure); it
just lays the resulting items + staleness markers into the page.

WORLDSCOPE_SKIP=sanctions,gdelt_regions etc. → comma-separated list of
section ids to NOT re-pull. Each skipped section uses its most-recent
snapshot from ~/.worldscope/store.sqlite (carry-forward) so locally-
generated content survives CI runs that can't see local-only data.

Usage:
    python -m worldscope.brief
    python -m worldscope.brief --section federal_register
    python -m worldscope.brief --out dist
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import time
from typing import Optional

from . import llm
from .bundle import make_bundle
from .calendar import fetch_calendar, upcoming
from .overview import build_overview
from .render import render_page
from .lib.watchareas import load_watch_areas, tag_items
from .sections import SectionState
from .sections.acled import AcledSection
from .sections.billionaires import BillionairesSection
from .sections.cisa_kev import CisaKevSection
from .sections.epss import EpssSection
from .sections.commentary import CommentarySection
from .sections.tech_news import TechNewsSection
from .sections.conflict import ConflictSection
from .sections.conflict_events import ConflictEventsSection
from .sections.congressional_trades import CongressionalTradesSection
from .sections.courtlistener import CourtListenerSection
from .sections.fec import FECSection
from .sections.federal_register import FederalRegisterSection
from .sections.gov_us import GovUSSection
from .sections.firms import FirmsSection
from .sections.forecasts import ForecastsSection
from .sections.form4 import Form4Section
from .sections.gdelt_gkg import GdeltGkgSection
from .sections.gdelt_regions import GdeltRegionsSection
from .sections.macro import MacroSection
from .sections.markets import MarketsSection
from .sections.mediacloud import MediaCloudSection
from .sections.people import PeopleSection
from .sections.outbreaks import OutbreaksSection
from .sections.who_don import WhoDonSection
from .sections.reliefweb import ReliefWebSection
from .sections.gdacs import GdacsSection
from .sections.usgs_quakes import UsgsQuakesSection
from .sections.sanctions import SanctionsSection
from .sections.chinese_internal import ChineseInternalSection
from .sections.foreign_news import ForeignNewsSection
from .sections.theater_news import TheaterNewsSection
from .sections.local_news import LocalNewsSection
from .sections.markets_global import MarketsGlobalSection
from .sections.paper_bet_placement import PaperBetPlacementSection
from .sections.paper_bets import PaperBetsSection
from .sections.political_figures import PoliticalFiguresSection
from .sections.russian_internal import RussianInternalSection
from .sections.sanctions_procurement import SanctionsProcurementSection
from .sections.state_bills import StateBillsSection
from .sections.state_news import StateNewsSection
from .sections.ukraine_theater import UkraineTheaterSection
from .sections.ukrainian_internal import UkrainianInternalSection
from .sections.vip_flights import VipFlightsSection
from .sections.weather import WeatherSection
from .sections.wikidata_changes import WikidataChangesSection
from .store import SnapshotStore
from .synth import synthesize
from .trends import section_trend

SECTION_REGISTRY = [
    FederalRegisterSection,
    GovUSSection,
    StateBillsSection,
    StateNewsSection,
    LocalNewsSection,
    ForeignNewsSection,
    TheaterNewsSection,
    ChineseInternalSection,
    RussianInternalSection,
    UkrainianInternalSection,
    UkraineTheaterSection,
    PaperBetsSection,
    WeatherSection,
    MacroSection,
    MarketsSection,
    MarketsGlobalSection,
    SanctionsProcurementSection,
    CongressionalTradesSection,
    BillionairesSection,
    PeopleSection,
    SanctionsSection,
    CourtListenerSection,
    Form4Section,
    FECSection,
    GdeltRegionsSection,
    GdeltGkgSection,
    MediaCloudSection,
    ConflictSection,
    AcledSection,
    ConflictEventsSection,
    FirmsSection,
    VipFlightsSection,
    OutbreaksSection,
    WhoDonSection,
    CisaKevSection,
    EpssSection,
    WikidataChangesSection,
    ReliefWebSection,
    GdacsSection,
    UsgsQuakesSection,
    ForecastsSection,
    CommentarySection,
    TechNewsSection,
    # Must run AFTER congressional_trades, gdelt_gkg, and form4: it reads
    # those sections' lake artifacts to build its per-figure signal index.
    PoliticalFiguresSection,
    # MUST RUN LAST: placement reads every other section's summary.md
    # from today before deciding where to place paper bets.
    PaperBetPlacementSection,
    # remaining (sketched, not built):
    #   MaritimeSection        — AISStream vessels-of-interest watchlist
    #   ElectionsSection       — global election calendar (Democracy Intl + ParlGov)
    #   AnomalySection         — surface DuckDB warehouse anomaly screen
]


REQUIRED_STAGES = frozenset({
    "graphics", "maps", "cross-section", "signals", "claims", "site-builder",
})


class StageSkipped(Exception):
    """Raised by a stage whose optional capability is intentionally absent
    (e.g. the ML extra in CI). Recorded as status "skipped" — not a failure,
    and no daily warning: an expected condition logged as a failure every
    day teaches people to ignore the log, which is how real outages hid."""


def _run_stage(label: str, fn, report: Optional[dict] = None) -> None:
    """Run a post-section stage and preserve its machine-readable outcome.

    Missing packages are deployment defects and stop immediately. Other
    failures are recorded so optional stages may degrade while the readiness
    gate later rejects a failure in any required stage.
    """
    started = time.monotonic()
    entry = {"status": "ok", "error_type": None, "error_message": None,
             "required": label in REQUIRED_STAGES}
    try:
        fn()
    except StageSkipped as ex:
        entry.update(status="skipped", error_message=str(ex)[:500])
        print(f"[{label}] skipped: {ex}")
    except (ImportError, ModuleNotFoundError) as ex:
        entry.update(status="failed", error_type=type(ex).__name__,
                     error_message=str(ex)[:500])
        if report is not None:
            entry["duration_ms"] = int((time.monotonic() - started) * 1000)
            report[label] = entry
        print(f"::error::[{label}] missing dependency: {ex}. "
              f"Install the 'ci' extra: pip install -e '.[ci]'")
        raise
    except Exception as ex:  # pragma: no cover - defensive
        entry.update(status="failed", error_type=type(ex).__name__,
                     error_message=str(ex)[:500])
        print(f"[{label}] failed: {type(ex).__name__}: {ex}")
    finally:
        entry["duration_ms"] = int((time.monotonic() - started) * 1000)
        if report is not None and label not in report:
            report[label] = entry


def _list_archive(out_dir: Path) -> list[date]:
    out_dir = Path(out_dir)
    if not out_dir.exists():
        return []
    dates = []
    for p in out_dir.glob("*.html"):
        if p.stem == "index":
            continue
        try:
            dates.append(date.fromisoformat(p.stem))
        except ValueError:
            continue
    return sorted(dates)


def run(section_ids: list[str] | None = None, *, out_dir: Path | str = "dist") -> Path:
    out_dir = Path(out_dir)
    store = SnapshotStore()
    today = date.today()

    # 1. Resolve every section (fresh pull OR carry-forward OR stale-after-failure)
    watch_areas = load_watch_areas()
    states: dict[str, SectionState] = {}
    sections_html: list[str] = []
    source_attribution: dict[str, dict] = {}
    stage_report: dict[str, dict] = {}
    for cls in SECTION_REGISTRY:
        if section_ids and cls.id not in section_ids:
            continue
        sec = cls(store=store)
        state = sec.resolve(today=today)
        # Tag every item with the watch areas it falls into. The renderer
        # and the routine prompt both rely on `watch_areas` being present.
        if watch_areas and state.items:
            tag_items(state.items, watch_areas, source_id=sec.id)
        states[sec.id] = state
        # Mirror the section's output into the new lake (raw.jsonl +
        # summary.md + structured.json + records/entities/relationships
        # SQLite tables). This runs alongside the legacy snapshot path so
        # the existing brief continues unchanged while the lake fills in.
        # Failures here log but never block the brief.
        try:
            sec.to_lake(state)
        except Exception as lake_exc:
            print(f"[{sec.id}] to_lake failed: "
                  f"{type(lake_exc).__name__}: {lake_exc}")
        synth = synthesize(sec.title, state.items, {it.get("_id") for it in state.new})
        sections_html.append(sec.render_html(state, synth))
        source_attribution[sec.id] = {
            "title": sec.title,
            "state": state.state,
            "source_date": state.source_date,
            "comparison_date": state.comparison_date,
            "error": state.error,
        }
        marker = ""
        if state.state == "carry_forward":
            marker = f"  (carried from {state.source_date})"
        elif state.state == "stale_after_failure":
            marker = f"  (STALE — failed; last good {state.source_date})"
        elif state.state == "no_data":
            marker = "  (no data)"
        print(f"[{sec.id}] state={state.state}  {len(state.new)} new / {len(state.items)} total{marker}")

    # Defensive post-section stages. Each runs the lake-derived analytics and
    # rendering for today; any one failing logs but never blocks the brief.
    # Run in order — site_builder reads what the earlier stages wrote.
    def _stage_embeddings() -> None:
        # Populate the multilingual embedding index for today. Drives the
        # cross-language MCP semantic search and the headline dedup module.
        import importlib.util
        if importlib.util.find_spec("sentence_transformers") is None:
            raise StageSkipped("ML extra not installed; story clustering and "
                               "dedup use their deterministic path")
        from .embeddings import EmbeddingIndex  # local import keeps brief lazy
        per_section = EmbeddingIndex().index_today(today.isoformat())
        new_embeds = sum(per_section.values())
        if new_embeds:
            print(f"[embeddings] indexed {new_embeds} new records across "
                  f"{len(per_section)} sections")

    def _stage_graphics() -> None:
        # Render the daily-infographic suite from the lake.
        from .graphics import DailyGraphics  # local import keeps brief lazy
        for gname, gpath in DailyGraphics().render_all(today.isoformat()).items():
            print(f"[graphics] {gname}: {gpath}")

    def _stage_maps() -> None:
        # Render the daily world/US map suite from the lake.
        from .cartography import DailyMaps  # local import keeps brief lazy
        for mname, mpath in DailyMaps().render_all(today.isoformat()).items():
            print(f"[maps] {mname}: {mpath}")

    def _stage_ukraine_maps() -> None:
        # Ukraine theater maps. Independent of the world/US suite so a failure
        # here doesn't block them, and vice versa.
        from .cartography_ukraine import UkraineMaps
        for mname, mpath in UkraineMaps().render_all(today.isoformat()).items():
            print(f"[ukraine-maps] {mname}: {mpath}")

    def _stage_signals() -> None:
        # Cross-source signal fusion. Reads the lake the sections just populated,
        # ranks entities/themes by how many INDEPENDENT sections corroborate them,
        # logs the strongest as falsifiable predictions (auto-graded later to build
        # a calibrated track record), grades any predictions now due, and prepends
        # a "Signals" panel to the brief. Failure here never blocks the brief.
        from . import signals as _sg
        from .lake import Lake
        lake = Lake.open()
        try:
            conn = lake._ensure_open()
            sigs = _sg.build_signals(today=today, days=_sg.DEFAULT_WINDOW_DAYS, conn=conn)
            preds = _sg.signals_to_predictions(sigs, today=today,
                                               record=_sg.track_record(conn))
            n_written = _sg.persist_predictions(lake, preds)
            graded = _sg.grade_due_predictions(lake, conn, today=today)
            panel = _sg.render_signals_panel(sigs, preds)
            if panel:
                sections_html.insert(0, panel)
            print(f"[signals] {len(sigs)} cross-source signals · "
                  f"wrote {n_written} predictions · graded {graded} due")
            # Momentum calls: forecasts that can go either way (see
            # worldscope/momentum_calls.py). Never blocks the brief.
            try:
                from . import momentum_calls as _mc
                from .momentum import build_momentum
                stories = build_momentum(today).get("stories", [])
                calls = _mc.make_calls(stories, today=today, record=_mc.track_record(conn))
                n_calls = _sg.persist_predictions(lake, calls)
                graded_calls = _mc.grade_due(lake, conn, today=today)
                print(f"[momentum-calls] wrote {n_calls} · graded {graded_calls} due")
            except Exception as exc:  # pragma: no cover - defensive
                print(f"[momentum-calls] skipped: {type(exc).__name__}: {exc}")
        finally:
            lake.close()

    def _stage_integrity() -> None:
        # Data-integrity report. Classifies every section (fresh / stale / empty /
        # failed / no-key / skipped) from the lake + source_health, writes a _meta
        # artifact, and prepends an honest "Data integrity" panel — the
        # auto-generated, accurate replacement for hand-written DATA NOTE prose.
        from . import integrity as _ig
        from .lake import Lake
        lake = Lake.open()
        try:
            conn = lake._ensure_open()
            sids = [c.id for c in SECTION_REGISTRY]
            reports = _ig.assess(conn, sids, today=today, store=store)
            _ig.write_artifact(today, reports)
            panel = _ig.render_integrity_panel(reports)
            if panel:
                sections_html.insert(0, panel)
            print(f"[integrity] {_ig.summary_line(reports)}")
        finally:
            lake.close()

    def _stage_radar() -> None:
        # Research radar. Reads the same populated lake the sections wrote,
        # flags developments (surges + novel multi-section emergence) into the
        # anomalies table, scores every source's credibility by cross-source
        # corroboration, seeds candidate new sources, persists a _meta artifact
        # the desk-officer routine can read, and prepends a "Research radar"
        # panel to the brief. Failure here never blocks the brief.
        from . import radar as _rd
        from .lake import Lake
        lake = Lake.open()
        try:
            conn = lake._ensure_open()
            records = _rd._load_records(today, _rd.RADAR_WINDOW_DAYS, conn)
            agg = _rd.aggregate_keys(records, today=today, days=_rd.RADAR_WINDOW_DAYS)
            devs = _rd.detect_developments(agg, today=today, days=_rd.RADAR_WINDOW_DAYS)
            creds = _rd.score_sources(
                records, health_by_source=_rd._health_map(conn),
                tier_by_source=_rd._tier_map(conn))
            candidates = _rd.discover_candidate_sources(
                records, known_hosts=_rd._known_hosts(conn))
            n_anom = _rd.persist_developments(lake, devs, today=today)
            _rd.write_radar_artifact(today, devs, creds, candidates)
            panel = _rd.render_radar_panel(devs, creds)
            if panel:
                sections_html.insert(0, panel)
            print(f"[radar] {len(devs)} developments · {n_anom} anomalies written "
                  f"· {len(creds)} sources scored · {len(candidates)} candidate sources")
        finally:
            lake.close()

    def _stage_claims() -> None:
        # The evidence engine: cluster the lake's records into typed, evidence-
        # graded claims (status from corroboration + source tier, with denial
        # detection), persist claims + claim_evidence, and prepend a "Claims"
        # panel. Reads the same records signals/radar use. Never blocks a brief.
        from . import claims as _cl
        from .lake import Lake
        lake = Lake.open()
        try:
            conn = lake._ensure_open()
            cls = _cl.build_from_lake(today=today, days=_cl.DEFAULT_WINDOW_DAYS, conn=conn)
            n = _cl.persist_claims(lake, cls, today=today)
            panel = _cl.render_claims_panel(cls)
            if panel:
                sections_html.insert(0, panel)
            n_contra = sum(1 for c in cls if c.status == "contradicted")
            print(f"[claims] {len(cls)} claims · {n_contra} contradicted · persisted {n}")
        finally:
            lake.close()

    def _stage_cross_section() -> None:
        # Stage 1 analytical pass: cross-section entity recurrence. Pre-computes
        # which entities appear in 3+ sections today and writes
        # lake/sections/_meta/<date>/cross_section.json. The desk-officer
        # routine reads this instead of deriving recurrence from raw text it
        # cannot hold in attention.
        from .analysis.cross_section import write as _cs_write
        print(f"[cross-section] {_cs_write(today.isoformat())}")

    def _stage_stories() -> None:
        # Event-level story clustering: the Top Stories front page. Groups the
        # day's records into story threads by shared entities + headline token
        # overlap (folding in embeddings when the index is populated), ranks
        # them by independent cross-source coverage breadth, persists a
        # top_stories.json artifact, and prepends a "Top Stories" panel. Reads
        # the same lake signals/radar/claims use. Runs LAST among the
        # panel stages so Top Stories lands at the very top of the brief.
        from . import stories as _st
        from .lake import Lake
        lake = Lake.open()
        try:
            conn = lake._ensure_open()
            sts = _st.build_stories(today=today, days=_st.DEFAULT_WINDOW_DAYS, conn=conn)
            _st.write_stories_artifact(today, sts)
            # Give each story its thread: the identity that persists across
            # days (story ids include the date). Never blocks the brief.
            try:
                from . import threads as _threads
                result = _threads.update([st.to_dict() for st in sts], today)
                print(f"[threads] {len(result['assignments'])} stories on "
                      f"{len(result['registry']['threads'])} threads, "
                      f"{len(result['new'])} new")
            except Exception as exc:
                print(f"[threads] skipped: {type(exc).__name__}: {exc}")
            panel = _st.render_stories_panel(sts)
            if panel:
                sections_html.insert(0, panel)
            multi = sum(1 for s in sts if s.n_languages > 1)
            print(f"[stories] {len(sts)} top stories clustered · "
                  f"{multi} multi-language")
        finally:
            lake.close()

    def _stage_theaters() -> None:
        # One page per theater from today's lake files, with each place's own
        # 28-day baselines. Writes dist/theaters/.
        from .theater_pages import build as _theaters_build
        summary = _theaters_build(Path(out_dir), today)
        flagged = [t["id"] for t in summary["theaters"] if t["flags"]]
        print(f"[theaters] {len(summary['theaters'])} theaters, "
              f"{len(flagged)} flagged: {', '.join(flagged) or 'none'}")

    def _stage_research() -> None:
        # What the research desk should look at today (deterministic), and the
        # public pages for its questions, forecasts, assessments and threads.
        from . import research_agenda as _agenda, research_pages as _pages
        agenda = _agenda.build(today, out_dir=out_dir)
        stats = _pages.build(Path(out_dir), today)
        print(f"[research] {len(agenda['candidates'])} candidates · "
              f"{stats['live']} live questions · {stats['forecasts']} forecasts · "
              f"{stats['threads']} threads")

    def _stage_search() -> None:
        # Client-side search over the last three weeks of headlines.
        from .search_index import build as _search_build
        manifest = _search_build(Path(out_dir), today)
        print(f"[search] {manifest['total']} records over {len(manifest['days'])} days")

    def _stage_site_builder() -> None:
        # Build per-section drill-down pages from the lake. Without this the
        # public Pages site only shows the synthesized brief; the ~5,000 raw
        # records per day are invisible. Writes dist/sections/<id>/<date>.html.
        from .site_builder import build_all as _site_build
        site_stats = _site_build(Path(out_dir), days_to_render=7)
        print(f"[site-builder] {site_stats['sections']} sections, "
              f"{site_stats['section_pages']} index pages, "
              f"{site_stats['day_pages']} day pages")

    for label, fn in (
        ("embeddings", _stage_embeddings),
        ("graphics", _stage_graphics),
        ("maps", _stage_maps),
        ("ukraine-maps", _stage_ukraine_maps),
        ("cross-section", _stage_cross_section),
        ("integrity", _stage_integrity),
        ("signals", _stage_signals),
        ("radar", _stage_radar),
        ("claims", _stage_claims),
        # Runs after the other panel stages so its insert(0) puts Top Stories
        # at the very top of the page — it is the front-page experience.
        ("stories", _stage_stories),
        ("theaters", _stage_theaters),
        ("research", _stage_research),
        ("search", _stage_search),
        ("site-builder", _stage_site_builder),
    ):
        _run_stage(label, fn, stage_report)

    failed_required = [
        name for name, entry in stage_report.items()
        if entry["status"] == "failed" and entry["required"]
    ]
    run_report = {
        "schema": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": today.isoformat(),
        "stages": stage_report,
        "sections": {
            sid: {
                "state": state.state,
                "record_count": len(state.items),
                "new_count": len(state.new),
                "source_date": state.source_date,
                "comparison_date": state.comparison_date,
                "error_type": state.error_type,
                "error": state.error,
            }
            for sid, state in states.items()
        },
        "failed_required_stages": failed_required,
        "ok": not failed_required,
        # What this run spent on model calls, by purpose.
        "llm_usage": llm.usage_summary(),
    }
    report_path = out_dir / "run_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(run_report, indent=2, default=str),
                           encoding="utf-8")
    for name, entry in sorted(stage_report.items()):
        if entry["status"] == "failed":
            level = "error" if entry["required"] else "warning"
            print(f"::{level}::stage {name} failed: "
                  f"{entry['error_type']}: {entry['error_message']}")

    # 1e. Mirror the generated PNGs into briefings/<date>-<name>.png so the
    # renderer's discover_assets() finds them. Without this, the maps and
    # graphics generated above ended up in figures/daily/... but never made
    # it into the rendered HTML. This is the actual fix for the recurring
    # "where are the maps" problem.
    import shutil as _shutil
    _repo_root = Path(__file__).resolve().parent.parent
    briefings_dir = _repo_root / "briefings"
    briefings_dir.mkdir(parents=True, exist_ok=True)
    stem = today.isoformat()
    mirrored = 0
    for src_path in (
        list((_repo_root / "figures" / "daily" / stem).glob("*.png"))
        + list((_repo_root / "figures" / "daily" / stem / "maps").glob("*.png"))
    ):
        dest = briefings_dir / f"{stem}-{src_path.name}"
        try:
            _shutil.copy(src_path, dest)
            mirrored += 1
        except Exception as cx:
            print(f"[mirror] copy {src_path.name} failed: "
                  f"{type(cx).__name__}: {cx}")
    if mirrored:
        print(f"[mirror] copied {mirrored} generated graphics+maps into briefings/")

    # 2. Trend stats over the last 14 days
    trends = {sid: section_trend(store, sid) for sid in states}

    # 3. Forthcoming events calendar
    cal_items = upcoming(fetch_calendar(), days=14)
    print(f"[calendar] {len(cal_items)} upcoming items")

    # 4. Cross-section overview (the analyst's morning brief)
    section_deltas = {
        sid: (s.title, {"all": s.items, "new": s.new})
        for sid, s in states.items()
    }
    overview_md = build_overview(today, section_deltas, trends, cal_items)

    # 5. Render HTML page
    archive = _list_archive(out_dir)
    if today not in archive:
        archive.append(today)
    page = render_page(
        today, sections_html, out_dir,
        overview_md=overview_md,
        archive_dates=sorted(set(archive)),
    )

    # 6. Bundle the zip
    zpath = make_bundle(
        out_dir=out_dir,
        when=today.isoformat(),
        index_html=page.read_text(encoding="utf-8"),
        overview_md=overview_md,
        section_deltas=section_deltas,
        calendar=cal_items,
        trends=trends,
        source_attribution=source_attribution,
    )

    # 7. Save the overview Markdown side-by-side
    (out_dir / f"{today.isoformat()}.md").write_text(overview_md, encoding="utf-8")

    print(f"\n→ page : {page}")
    print(f"→ zip  : {zpath}")
    store.close()
    return page


def main() -> None:
    p = argparse.ArgumentParser(description="Generate today's WORLDSCOPE briefing")
    p.add_argument("--section", action="append", help="restrict to specific section id(s)")
    p.add_argument("--out", default="dist", help="output directory (default: dist)")
    args = p.parse_args()
    run(args.section, out_dir=args.out)


if __name__ == "__main__":
    main()
