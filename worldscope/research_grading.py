"""Grade the research desk's forecasts and say what is due.

A forecast is resolved by the routine, with a stated basis, not here: whether
"a ceasefire held through 15 December" came true is a judgment about sources.
What is mechanical is everything after that: the Brier score, calibration by
probability band, and the list of calls that are past their date and still
unresolved (which is itself a mark against the desk).
"""
from __future__ import annotations

from datetime import date
from typing import Optional

BANDS = ((0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0001))


def due(forecasts: list[dict], today: date) -> list[dict]:
    """Unresolved forecasts whose resolve_by date has passed, oldest first."""
    out = [f for f in forecasts
           if f.get("resolution") is None and str(f.get("resolve_by", "9999")) <= today.isoformat()]
    return sorted(out, key=lambda f: str(f.get("resolve_by")))


def track_record(forecasts: list[dict], today: Optional[date] = None) -> dict:
    """Brier score and calibration over resolved forecasts.

    ``baseline_brier`` is what always saying 50% would have scored (0.25), and
    ``base_rate_brier`` what always saying the observed base rate would have:
    a desk that cannot beat those is not adding information.
    """
    today = today or date.today()
    resolved = [f for f in forecasts if isinstance(f.get("resolution"), dict)
                and isinstance(f["resolution"].get("outcome"), bool)]
    n = len(resolved)
    record = {
        "as_of": today.isoformat(), "total": len(forecasts), "resolved": n,
        "open": len(forecasts) - n, "overdue": len(due(forecasts, today)),
        "brier": None, "baseline_brier": 0.25, "base_rate": None,
        "base_rate_brier": None, "bands": [], "hits": None,
    }
    if n == 0:
        return record
    outcomes = [1.0 if f["resolution"]["outcome"] else 0.0 for f in resolved]
    probs = [float(f["probability"]) for f in resolved]
    record["brier"] = round(sum((p - o) ** 2 for p, o in zip(probs, outcomes)) / n, 4)
    rate = sum(outcomes) / n
    record["base_rate"] = round(rate, 3)
    record["base_rate_brier"] = round(rate * (1 - rate), 4)
    record["hits"] = sum(1 for p, o in zip(probs, outcomes) if (p >= 0.5) == (o == 1.0))
    for low, high in BANDS:
        members = [(p, o) for p, o in zip(probs, outcomes) if low <= p < high]
        if not members:
            continue
        record["bands"].append({
            "band": f"{int(low * 100)}-{min(100, int(high * 100))}%",
            "n": len(members),
            "mean_forecast": round(sum(p for p, _ in members) / len(members), 3),
            "came_true": round(sum(o for _, o in members) / len(members), 3),
        })
    return record


def verdict(record: dict) -> str:
    """One honest sentence about the record."""
    n = record["resolved"]
    if n == 0:
        return "No forecast has resolved yet, so there is no track record."
    if n < 20:
        return (f"{n} forecasts resolved (Brier {record['brier']}); too few to say "
                "whether the desk is calibrated.")
    if record["brier"] < min(record["baseline_brier"], record["base_rate_brier"] or 1):
        return (f"{n} forecasts resolved, Brier {record['brier']}: better than always "
                f"saying 50% (0.25) and than the base rate ({record['base_rate_brier']}).")
    return (f"{n} forecasts resolved, Brier {record['brier']}: no better than a "
            f"constant guess (0.25 at 50%, {record['base_rate_brier']} at the base rate).")
