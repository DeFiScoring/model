"""Latency percentiles and cost per independently accepted task.

Money is in integer micro-units of one currency. A missing input makes the total unknown and is named. It is never counted
as zero.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

from ..core.canonical import u16

Event = dict[str, Any]


def finite(v: object) -> bool:
    """A number that is not a flag, NaN or infinite."""
    return type(v) is int or (type(v) is float and math.isfinite(v))


def whole(v: float) -> int | float:
    """2.0 is written as 2 in every record."""
    return int(v) if type(v) is float and v.is_integer() and abs(v) < 2**53 else v


def rounded(v: float) -> int | float:
    """Half goes up, also for a negative number."""
    low = math.floor(v)
    return whole(float(low if v - low < 0.5 else low + 1))


def percentile(values: Iterable[Any], p: float) -> int | float | None:
    """Nearest rank. Values that are not numbers are left out."""
    v = sorted(x for x in values if finite(x))
    return v[max(0, math.ceil((p / 100) * len(v)) - 1)] if v else None


def _stat(events: Sequence[Event], name: str) -> dict[str, Any]:
    known = [v for e in events if (v := e.get(name)) is not None]
    return {"n": len(known), "missing": len(events) - len(known), "p50": percentile(known, 50), "p95": percentile(known, 95)}


def _settlements(events: Sequence[Event]) -> dict[Any, list[Event]]:
    by_task: dict[Any, list[Event]] = {}
    for e in events:
        if e["kind"] == "settle":
            by_task.setdefault(e["task_id"], []).append(e)
    return by_task


def _ran(settled: dict[Any, list[Event]], task: Any, attempt: Any) -> bool:
    """A review counts only for work that ran to its end: the reviewed attempt was settled as completed.

    A review of the whole task needs its latest settled attempt to be completed.
    """
    done = settled.get(task, [])
    if attempt is None:
        attempt = max((e["attempt"] for e in done), default=None)
    return any(e["attempt"] == attempt and e["outcome"] == "completed" for e in done)


def _named(writers: Any) -> bool:
    return isinstance(writers, list | tuple) and len(writers) > 0


def _independent(actor: Any, writers: Any) -> bool:
    """Without a list of its writers nobody can tell who is independent. One person under two spellings is one person."""
    return _named(writers) and all(str(w).lower() != str(actor).lower() for w in writers)


def accepted_tasks(events: Sequence[Event], *, writers: dict[str, Sequence[str]] | None = None) -> list[str]:
    """Tasks that a reviewer other than their writers accepted and that no reviewer rejected.

    The reviews of the latest reviewed attempt decide, so a repaired task can still be accepted. A review that names no
    attempt is about the whole task, and its rejection stays.
    """
    writers, settled = writers or {}, _settlements(events)
    by_task: dict[str, list[Event]] = {}
    for e in events:
        if e["kind"] == "review":
            by_task.setdefault(e["task_id"], []).append(e)

    def accepted(task: str, reviews: list[Event]) -> bool:
        last = max(e.get("attempt", -1) for e in reviews)
        now = [e for e in reviews if "attempt" not in e or e["attempt"] == last]
        return not any(e["decision"] == "rejected" for e in now) and any(
            e["decision"] == "accepted" and _independent(e["actor"], writers.get(task)) and _ran(settled, task, e.get("attempt")) for e in now
        )

    return sorted((task for task, reviews in by_task.items() if accepted(task, reviews)), key=u16)


def _parts(attempts: Sequence[Event], reviews: Sequence[Event], rates: dict[str, Any], missing: list[str]) -> dict[str, Any]:
    def total(events: Sequence[Event], name: str, unit: float) -> float | None:
        s: float = 0
        for e in events:
            if e.get(name) is None:
                missing.append(name)
                return None
            s += e[name] / unit
        return s

    def rate(name: str) -> Any:
        if not finite(rates.get(name)):
            missing.append(name)
            return None
        return rates[name]

    def cost(amount: float | None, price: Any) -> int | float | None:
        return None if amount is None or price is None else rounded(amount * price)

    return {
        "amortization": cost(total(attempts, "wall_ms", 3_600_000), rate("amortization_micros_per_hour")),
        "energy": cost(total(attempts, "energy_wh", 1000), rate("energy_micros_per_kwh")),
        "services": rate("services_micros"),
        "review": cost(total(reviews, "review_minutes", 60), rate("review_micros_per_hour")),
    }


def cost_report(events: Sequence[Event], rates: dict[str, Any] | None = None, *, writers: dict[str, Sequence[str]] | None = None) -> dict[str, Any]:
    """rates: {currency, amortization_micros_per_hour, energy_micros_per_kwh, services_micros, review_micros_per_hour}."""
    rates, writers = rates or {}, writers or {}
    attempts = [e for e in events if e["kind"] == "settle"]
    reviews = [e for e in events if e["kind"] == "review"]
    accepted = accepted_tasks(events, writers=writers)
    # Work that was reserved and never settled may still run, or its process died. Nobody knows what it cost.
    closed = {e.get("reservation_id") for e in attempts}
    unsettled = sum(1 for e in events if e["kind"] == "reserve" and e.get("reservation_id") not in closed)
    said_yes = [e for e in reviews if e["decision"] == "accepted"]
    unclear = []
    if any(not _named(writers.get(e["task_id"])) for e in said_yes):
        unclear.append("writers")
    settled = _settlements(events)
    if any(not _ran(settled, e["task_id"], e.get("attempt")) for e in said_yes):
        unclear.append("accepted_work")
    missing = [*(["unsettled_attempts"] if unsettled else []), *unclear]
    parts = _parts(attempts, reviews, rates, missing)
    total = None if unsettled or any(v is None for v in parts.values()) else whole(sum(parts.values()))
    unknown = total is None or bool(unclear)
    latency = {"wall": "wall_ms", "queue": "queue_ms", "ttft": "ttft_ms", "decode": "decode_ms"}
    return {
        "currency": rates.get("currency"), "parts_micros": parts, "total_micros": total, "missing": sorted(set(missing)),
        "attempts": len(attempts), "unsettled_attempts": unsettled, "failed_attempts": sum(1 for e in attempts if e["outcome"] != "completed"),
        "tasks": len({e["task_id"] for e in attempts}), "accepted": len(accepted),
        "per_accepted_micros": None if unknown or not accepted else rounded(total / len(accepted)),
        "per_accepted_status": "unknown" if unknown else "known" if accepted else "undefined",
        "latency_ms": {k: _stat(attempts, name) for k, name in latency.items()},
        "synthetic": any(e.get("synthetic") is True for e in attempts),
    }
