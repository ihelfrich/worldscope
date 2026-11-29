# Worldscope architecture & roadmap

This document is the map of *what Worldscope is*, *why it is built the way it
is*, and *where it is going*. It doubles as an orientation for any future
session or Routine working on the repo. Read this before adding a new engine.

---

## 1. The vision, in one paragraph

Worldscope ingests ~40 independent primary sources daily (government actions,
filings, prediction markets, conflict data, foreign/domestic press, cyber
advisories, …), captures everything in a structured **data lake**, and applies
analysis *on top* of that lake to produce a single daily intelligence brief plus
a public, browsable archive. The goal is a beautiful, powerful, free news tool
that democratizes information — and, for its operator, the most comprehensive
global information set possible, with the machinery to read latent trends and
make calibrated, self-graded predictions about what happens next.

---

## 2. The one architectural principle: static, build-time, publicly cost-safe

**All intelligence is generated at build time and published as static files.**
The public site is GitHub Pages — a visitor downloads pre-rendered HTML and
triggers **zero** model calls. This is the load-bearing design decision:

> Public traffic costs ~$0 and **cannot** drain credit, regardless of
> popularity, because there is no live API path from the browser.

The only ways to break that guarantee — and therefore the two hard rules:

1. **Never** ship an API key to client-side / browser code.
2. **Never** stand up an unauthenticated public endpoint that calls a paid API
   (no "chat with my data" box without auth + rate limiting).

Cost is bounded by *how often we rebuild* (the daily cron + the Ukraine-hourly
job), not by how many people visit.

---

## 3. The cost model: tier the work

The single biggest cost lever is **not** LLM-ing everything. Work is tiered:

| Tier | Tool | Cost | Used for |
|------|------|------|----------|
| 1 | Deterministic Python over the lake | free (CPU) | dedup, trend stats, fusion, anomaly/surge detection, credibility scoring, dataset building, graph rollups |
| 2 | Local embeddings (`sentence-transformers`) | free (CPU) | semantic dedup, cross-language clustering, latent-trend grouping |
| 3 | Cheap model (Haiku) — *future* | low | bulk triage / classification / claim scoring across many items |
| 4 | Strong model (Sonnet/Opus) | metered | the few high-value syntheses: section blurbs, the morning overview |

Most of "track latent trends behind the scenes" is **Tier 1/2** — see
`signals.py` and `radar.py`. The model is applied surgically (Tier 4) only where
prose judgment is needed, with **prompt caching** on the static system preambles
(`synth.py`, `overview.py`). Both LLM stages have deterministic fallbacks, so a
missing key or network blip never aborts a brief.

**Backstops:** set a spend cap in the Anthropic console; keep `ANTHROPIC_API_KEY`
in CI secrets only; the lake's `briefs` table records per-run token/cost
accounting.

---

## 4. The data-lake decision: SQLite now, and what would change that

Worldscope's "data lake" is **SQLite committed into the repo**
(`data/store.sqlite` snapshot store + `lake/db/worldscope.sqlite` structured
lake + `lake/sections/**` JSON artifacts). This is the right choice for the
current scale and budget, and it is deliberate:

- **Free, versioned, portable.** Every build is a git commit → time-travel and
  full provenance for free. No infra, no credentials to leak, no network
  dependency that can fail a build.

What each candidate "upgrade" is actually for, and our stance:

| Tech | What it is | Use it when | Stance |
|------|-----------|-------------|--------|
| **SQLite-in-repo** | embedded DB, committed | scale fits in git, build-time access | ✅ current |
| **DuckDB** | in-process analytics engine over SQLite/CSV/Parquet | heavy aggregations, dataset building | ✅ adopt (already an optional dep; `lib/warehouse.py` + `radar.py` datasets) |
| **sentence-transformers** | local embedding models | semantic clustering/dedup, free | ✅ in use (`record_embeddings`) |
| **Hugging Face Datasets** | free public dataset hub (Parquet) | *publishing* curated datasets to the world | 🔜 roadmap — the "democratize" lever |
| **Supabase** | hosted Postgres + auth + APIs | live browser queries, >~1 GB data, concurrent writers, user accounts | ⏸ deferred until we want live interactive querying |

**Trigger to revisit Supabase:** the day we want visitors to slice the data live
in their browser, or the repo approaches ~1 GB. Until then it only adds a bill,
a network dependency, and a key-in-CI surface for capability we don't use.

**Status 2026-10-09: the ~1 GB trigger has fired.** `lake/sections/**` is
864 MB of uncompressed per-day JSONL and `dist/` adds ~15 MB a day. Worse, the
85 MB ceiling on `lake/db/worldscope.sqlite` (GitHub's 100 MB file limit) was
evicting history so aggressively that the queryable lake held nine days. The
fix in place: `lake_maintenance.py` archives every evicted row into monthly
gzip JSONL partitions under `lake/archive/` before deleting it, and
`worldscope/history.py` is the single query API over live DB + archive. The
open decision is where the archive lives long-term (compressed in-repo,
GitHub Releases, or the Hugging Face dataset from roadmap item 2).

---

## 5. The engines (how the pieces fit)

```
sources (~40 adapters)                      worldscope/sections/*.py
        │  pull() → items
        ▼
snapshot store  ──┐                         worldscope/store/         (carry-forward, deltas)
                  ├─►  DATA LAKE            worldscope/lake/           (records, entities,
        ▼         │    (SQLite + JSONL)                                 relationships, predictions,
   per-section ───┘                                                     paper_bets, anomalies,
   synthesis (Tier 4, grounded)            worldscope/synth.py         source_health, embeddings)
        │
        ▼   ┌──────────────── analysis on top of the lake ───────────────┐
        │   │ signals.py   cross-source CONVERGENCE → falsifiable,        │
        │   │              self-grading predictions (Brier/calibration)    │
        │   │ radar.py     CHANGE: surges + novel emergence → anomalies;   │
        │   │              source CREDIBILITY (corroboration + tier);      │
        │   │              dataset building + light exploration;           │
        │   │              candidate-source discovery (seed)               │
        │   │ stories.py   EVENT-level clustering → the Top Stories front  │
        │   │              page: groups the day's records into story       │
        │   │              threads (shared entities + headline tokens,     │
        │   │              embeddings when present), ranked by independent │
        │   │              cross-source / cross-language coverage breadth  │
        │   │ embeddings   semantic dedup / cross-language clustering      │
        │   │ graphics/maps figures from the lake                         │
        │   └────────────────────────────────────────────────────────────┘
        ▼
   morning overview (Tier 4, grounded)     worldscope/overview.py
        ▼
   render → dist/ (static HTML)            tools/render_brief.py, site_builder.py
        ▼
   readiness manifest                      worldscope/readiness.py
   dist/status/daily/<date>.json           (hash-bound bundle + degradation)
        ▼                       ▼
   GitHub Pages                 desk-officer Routine (Claude Code)
   + Pushover                   reads the dated bundle, composes
   .github/workflows/*          briefings/<date>.md        docs/ROUTINE-*.md

   hourly, independent:  godseye.py → dist/live/ (GeoJSON layers + Leaflet)
                         history.py  ← lake DB + lake/archive/ partitions
```

**The producer/consumer contract.** `daily-brief.yml` is the only writer of
raw data. It publishes `status/daily/<date>.json` only after a successful
same-date run, with the bundle's SHA-256 and byte count, the run report's
hash, per-source health, and a `degradation` block naming any **required**
source whose last good data is older than `MAX_STALE_DAYS`. The Routine
validates with `python -m worldscope.readiness check-daily` and composes
nothing on failure. Degradation never blocks (the bundle is real) but is
printed as warnings and belongs in the brief's "Source coverage" line.

**The timing lesson (2026-09-06 to 2026-10-09).** A clock-scheduled consumer
and a clock-scheduled producer on GitHub's shared cron is a race, and GitHub
delays top-of-the-hour schedules by hours. The strict 6-hour readiness window
turned that race into 34 days of no brief. Rules now: producer on an
off-peak minute (`17 6`), consumer at least 4 hours later with a retry slot,
and a dead-man check on the *output* (`briefings/<today>.md`) rather than on
inputs. The clean fix, if the billing model allows it, is a `workflow_run`
trigger that composes inside Actions and cannot race.

**signals vs radar — the distinction that keeps them from overlapping:**

- **signals** answers *"what is converging right now?"* — keys salient across
  many independent sections **today**. A steady, broad key (e.g. "Iran") is a
  strong signal.
- **radar** answers *"what changed?"* — keys that **spiked** vs their own
  baseline (surge) or **broke in broadly for the first time** (novel). A steady
  key is *not* a development. Radar also scores source credibility, builds quant
  datasets, and seeds source discovery.

Both reuse the same key-extraction (`signals.record_key_pairs`) and the same
lake loaders, so they always see identical records and improvements to the
stopword/cleaning layer benefit both. Both run as **defensive post-section
stages** in `brief.py` (`_stage_signals`, `_stage_radar`) — a failure logs but
never blocks the brief.

---

## 6. The intelligence loop (why predictions get better over time)

```
ingest → fuse (signals) / flag (radar) → log falsifiable predictions
   → lake auto-grades matured predictions from its OWN later records
   → Brier / calibration / skill scored → calibrates future confidence
   → strongest, best-corroborated signals back paper-bets → resolve → score
```

Nothing here needs a human in the loop to accrue a track record. The
`predictions`, `paper_bets`, `paper_bet_marks/_resolutions`, and `anomalies`
tables are the rails; `signals.py` and `radar.py` fill them.

---

## 6b. The god's-eye view (shipped 2026-10-09, v1)

`worldscope/godseye.py` turns every coordinate-bearing record in the lake
(FIRMS, USGS, GDACS, ACLED, GDELT GEO, Ukraine theater, VIP flights, weather
alerts) plus a few keyless live feeds into static GeoJSON layers under
`dist/live/layers/`, a `manifest.json` with per-input health, a
`signals.json` "forest" panel from `cross_section.json`, and one
self-contained Leaflet page at `/live/`. `live-map.yml` rebuilds it hourly.
It obeys the one hard rule: the browser fetches only same-origin static files.
It is analytic context, never safety or navigation guidance, and the page
says so. v2 direction: cross-day story identity on the map, geocoded entity
pins, and a static 2σ watch-area digest.

## 6c. Theaters, threads and the research desk (shipped 2026-11-29)

The service follows places and stories over time, and holds views it can be
scored on. None of it needs a secret or a server.

**Theaters** (`theaters.yaml`, `worldscope/theaters.py`, `theater_pages.py`).
Fourteen theaters, each with a box, countries, capitals and keywords. Every
day each gets a page with a map: conflict incidents, fire clusters, local
reporting, humanitarian reports, and two baselines against the place's own
trailing 28 days. A theater is flagged only when it has at least a week of
history and today is at least twice its median.

**Keyless sensor layers.** `conflict_events` reads GDELT's 15-minute event
files (English and translated), keeps specific violent CAMEO codes, merges
rows by place and day, and keeps incidents two or more outlets reported
inside a theater. It is machine-coded and labelled so; ACLED remains the
preferred source when its credentials work. `firms` reads NASA's public
global 24-hour files when there is no key. `reliefweb` falls back to public
RSS. `outbreaks` replaces the retired ProMED feed. `theater_news` reads the
outlets in `feeds.yaml` (60 across 14 languages when added). Templated sensor
rows are excluded from text fusion (`signals.TEMPLATED_SECTIONS`).

**Threads** (`worldscope/threads.py`, `lake/threads/threads.json`). Story ids
include the date; a thread is the identity that persists. Each day's stories
are matched to open threads by entities and headline words.

**Research desk** (`research/`, `research_state.py`, `research_agenda.py`,
`research_grading.py`, `research_pages.py`). The pipeline writes a ranked
agenda each day; the routine investigates and edits `research/`: questions
with competing hypotheses, dated forecasts, standing assessments with change
logs, notes, lessons. The lander merges those changes only if they obey the
rules: a forecast is never rewritten, only resolved once with a basis; an
assessment that changes must log why. Forecasts are scored (Brier,
calibration) against a 50% and a base-rate guess. Instructions for the
routine: `docs/ROUTINE-research-desk.md`.

**Search** (`worldscope/search_index.py`). One compact file per day for three
weeks, searched in the browser.

Still open: a hosted database and API for live queries and question
answering (section 4), satellite imagery beyond fire detections, AIS and
internet-outage layers (IODA's API returned errors when tried on 2026-11-29),
and theater products as deep as Ukraine's.

## 7. Roadmap (cost-aware, in priority order)

0. **Output dead-man.** Alert when `briefings/<today>.md` is absent by
   14:00Z. This is the check that would have caught the September outage on
   day one. Cheapest, highest value.
1. **Source discovery → human-in-the-loop Routine.** `radar.discover_candidate_sources`
   already surfaces recurring external domains we don't ingest. Next: a weekly
   Claude Code **Routine** that reads that list (+ thin watch-area coverage),
   drafts a new `Section` adapter, and **opens a draft PR** for review. Keeps a
   bad auto-source from silently polluting the lake. Subscription-billed, safe.
2. **Publish datasets to Hugging Face.** Push `lake/datasets/**` Parquet to a HF
   Datasets repo on a cadence — the concrete "democratize information" step.
3. **Semantic trend clustering (Tier 2).** ✅ *shipped (v1) as `stories.py`* — the
   daily **Top Stories** front page clusters records into event-level story
   threads ranked by independent cross-source coverage breadth. It runs the
   deterministic, embedding-free path by default (shared discriminative
   entities + headline-token overlap, with document-frequency pruning to stop
   single-link chaining) and folds in `record_embeddings` cosine when the index
   is populated. *Next:* feed the clusters back into signals/radar and persist
   cross-day story identity so a thread can be tracked as it develops.
4. **Credibility v2.** Blend in prediction-grounded accuracy (did this source's
   claims resolve true?) and decay; expose a per-source scorecard page.
5. **Quant auto-exploration (Tier 1, then optional Tier 3).** Extend
   `radar.explore_dataset` with correlation/lead-lag screens across datasets;
   optionally let a cheap model write a short "what's interesting here" note.
6. **Calibration surfacing.** Promote the Brier/calibration reliability diagram
   to a first-class public page so the track record is visible.

---

## 8. Cost guardrails checklist (keep this true)

- [ ] No API key in any client-side/browser asset.
- [ ] No unauthenticated public endpoint that calls a paid API.
- [ ] Heavy agentic work runs as **Routines** (subscription) or build-time CI.
- [ ] LLM calls are Tier-4 only, cached, with deterministic fallbacks.
- [ ] Anthropic console spend cap set as a backstop.
- [ ] New analysis prefers Tier 1/2 (deterministic / local embeddings) first.
