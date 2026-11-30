# research/

The research desk's working memory. The daily pipeline writes
`candidates/<date>.json` (what is worth looking at today, and why); the
research routine reads it, investigates a few items, and edits the rest of
this directory through a pull request that is checked before it lands.

| File | What it holds | Who writes it |
|---|---|---|
| `candidates/<date>.json` | Ranked candidates from the day's data and the desk's own due items | pipeline (`worldscope/research_agenda.py`) |
| `questions.json` | Open questions, each with 2-6 competing hypotheses and probabilities, and a date to look again | routine |
| `forecasts.jsonl` | Dated, falsifiable calls with resolution criteria. One JSON object per line | routine |
| `assessments/<theater>.md` | The standing judgment for a theater, ending in `## Change log` | routine |
| `notes/<question-id>/<date>.md` | What was found on a day, with sources | routine |
| `lessons.md` | What resolved forecasts taught | routine |

Rules the lander enforces (`worldscope/research_state.py`):

- A forecast is a record. Once made, its statement, probability, dates and
  criteria never change; it can only be resolved, once, with a basis.
- An assessment that changes must add a change-log entry, and earlier entries
  stay as written.
- Live questions carry a `next_check` date; at most 40 are live at a time.
- Theater ids come from `theaters.yaml`.

The routine's instructions are in `docs/ROUTINE-research-desk.md`.
