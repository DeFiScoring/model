"""Quality of research probabilities and intervals. The numbers describe an experiment. They are no score, grade or authorized probability."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import seal
from ..core.stats import cluster_bootstrap_mean, wilson
from ..protocol.values import decimals, is_number, text

Json = dict[str, Any]
#: Fewer events than this cannot show calibration or a gain.
MIN_EVENTS = 20
#: Rows: {"id", "entity", "label": 0 or 1, "p": probability or None for an abstention}.


def _checked(rows: Sequence[Mapping[str, Any]]) -> list[Json]:
    for r in rows:
        probability = r["p"] is None or (is_number(r["p"]) and 0 <= r["p"] <= 1)
        if not text(r["entity"]) or isinstance(r["label"], bool) or r["label"] not in (0, 1) or not probability:
            raise TypeError("forecast rows")
    return [dict(r) for r in rows]


def brier(rows: Sequence[Json]) -> float:
    return math.fsum((r["p"] - r["label"]) ** 2 for r in rows) / len(rows)


def bins(rows: Sequence[Json], count: int = 10) -> list[Json]:
    """Equal numbers of rows for each bin. Equal probabilities stay together, so a constant forecast has one bin."""
    ordered = sorted(rows, key=lambda r: r["p"])
    out: list[list[Json]] = []
    size = max(1, math.ceil(len(ordered) / count))
    for r in ordered:
        if out and (len(out[-1]) < size or out[-1][-1]["p"] == r["p"]):
            out[-1].append(r)
        else:
            out.append([r])
    return [{"n": len(b), "mean_p": math.fsum(r["p"] for r in b) / len(b), "events": sum(r["label"] for r in b), "ci95": wilson(sum(r["label"] for r in b), len(b))} for b in out]


def calibration_error(rows: Sequence[Json]) -> float:
    return math.fsum(b["n"] * abs(b["mean_p"] - b["events"] / b["n"]) for b in bins(rows)) / len(rows)


def average_precision(rows: Sequence[Json]) -> float | None:
    """For rare events. Ties share one threshold, so the order of the rows does not matter."""
    events = sum(r["label"] for r in rows)
    if not events:
        return None
    seen = hits = 0
    total = 0.0
    for p in sorted({r["p"] for r in rows}, reverse=True):
        level = [r for r in rows if r["p"] == p]
        found = sum(r["label"] for r in level)
        seen, hits = seen + len(level), hits + found
        total += (found / events) * (hits / seen)
    return total


def cost_at(rows: Sequence[Json], *, threshold: float, miss_cost: float, alarm_cost: float) -> float:
    """Mean cost of acting at a threshold that was fixed before."""
    return math.fsum(miss_cost if r["label"] and r["p"] < threshold else alarm_cost if not r["label"] and r["p"] >= threshold else 0 for r in rows) / len(rows)


def coverage(rows: Sequence[Mapping[str, Any]], *, level: float) -> Json:
    """Do intervals {"low", "high", "actual"} hold as often as they claim? An endless interval always holds, so the width counts too."""
    for r in rows:
        if not all(is_number(r[k]) and math.isfinite(r[k]) for k in ("low", "high", "actual")) or r["low"] > r["high"]:
            raise TypeError("interval rows")
    held = sum(r["low"] <= r["actual"] <= r["high"] for r in rows)
    interval = wilson(held, len(rows))
    status = "undersized" if interval is None or len(rows) < MIN_EVENTS else "too_narrow" if interval[1] < level else "too_wide" if interval[0] > level else "no_error_shown"
    width = math.fsum(r["high"] - r["low"] for r in rows) / len(rows) if rows else None
    return {"level": level, "rows": len(rows), "held": held, "ci95": interval, "mean_width": width, "status": status}


def compare(system: Sequence[Mapping[str, Any]], baseline: Sequence[Mapping[str, Any]], *, seed: str, min_effect: float, costs: Mapping[str, float]) -> Json:
    """A system against a simple baseline on the same rows. Rows where the system abstained are scored with the baseline.

    So a system cannot gain by refusing the hard rows, and an abstention costs nothing more than the baseline.
    `costs`: {"threshold", "miss_cost", "alarm_cost"}, fixed before the run.
    """
    mine, other = _checked(system), {r["id"]: r for r in _checked(baseline)}
    if {r["id"] for r in mine} != other.keys() or len(other) != len(mine) or len(baseline) != len(mine) or any(r["p"] is None for r in other.values()):
        raise TypeError("the same rows are needed on both sides")
    if any(r["label"] != other[r["id"]]["label"] or r["entity"] != other[r["id"]]["entity"] for r in mine):
        raise TypeError("the same labels are needed on both sides")
    used = [{**r, "p": other[r["id"]]["p"] if r["p"] is None else r["p"]} for r in mine]
    base = [other[r["id"]] for r in mine]
    gains = [{"family": r["entity"], "value": (b["p"] - b["label"]) ** 2 - (r["p"] - r["label"]) ** 2} for r, b in zip(used, base, strict=True)]
    gain = cluster_bootstrap_mean(gains, seed=seed)
    events, abstained = sum(r["label"] for r in used), sum(r["p"] is None for r in mine)

    def quality(rows: list[Json]) -> Json:
        measures: dict[str, Callable[[list[Json]], float | None]] = {
            "brier": brier,
            "calibration_error": calibration_error,
            "average_precision": average_precision,
            "cost": lambda x: cost_at(x, **costs),
        }
        return {name: None if (v := f(rows)) is None else decimals(v, 6) for name, f in measures.items()}

    before = brier(base)
    needed = min_effect * before  # the smallest gain that is worth having, as a share of the baseline's error
    interval = gain["ci"]
    if interval is None or min(events, len(used) - events) < MIN_EVENTS:
        verdict, reason = "defer", "too_few_events_or_entities"
    elif interval[1] < needed:
        verdict, reason = "stop", "worse_than_baseline" if interval[1] < 0 else "no_useful_gain"
    elif interval[0] > 0 and gain["mean"] >= needed:
        verdict, reason = "go", "gain_shown"
    else:
        verdict, reason = "defer", "gain_uncertain"
    return seal(
        {
            "schema": "dsi.portfolio-forecast/1",
            "rows": len(used),
            "events": events,
            "abstained": abstained,
            "entities": gain["families"],
            "system": quality(used),
            "baseline": quality(base),
            "brier_gain": {"mean": decimals(gain["mean"], 6), "ci95": None if interval is None else [decimals(x, 6) for x in interval], "needed": decimals(needed, 6)},
            "verdict": verdict,
            "reason": reason,
            "use": "research-only",
        }
    )
