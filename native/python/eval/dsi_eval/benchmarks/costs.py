"""Percentiles and the evaluator's own cost per accepted task.

This is an independent calculation from the events of a ledger. The runtime has its own (#119). Money is in whole
micro-units of one currency. A missing input makes the total unknown and is named. It is never counted as zero.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from ..core.canonical import number as number_text
from ..core.canonical import order
from ..core.errors import fail
from ..core.exact import exact, is_exact, round_to
from .sheets import number, whole

Event = Mapping[str, Any]


def percentile(values: Iterable[Any], p: int) -> Any:
    """Nearest rank. Values that are not numbers are left out, and nothing left gives None."""
    ordered = sorted(v for v in values if number(v))
    return ordered[max(0, -(-p * len(ordered) // 100) - 1)] if ordered else None


def amount(value: Any) -> Fraction | None:
    """The exact amount of a number or a decimal text. None when it is missing or negative."""
    if isinstance(value, float) and number(value):
        # The shortest text of the double is the number that somebody wrote. Its binary value is not.
        value = Fraction(number_text(value))
    if not is_exact(value):
        return None
    size = exact(value)
    return size if size >= 0 else None


def _of_kind(events: Sequence[Event], kind: str) -> list[Event]:
    return [e for e in events if e.get("kind") == kind]


class _Settled:
    """Index terminal attempts once for the review and accounting passes."""

    def __init__(self, rows: Sequence[Event]) -> None:
        self.latest: dict[str, int] = {}
        self.complete: dict[tuple[str, int], bool] = {}
        for event in rows:
            task, attempt = event["task_id"], event["attempt"]
            key = task, attempt
            self.latest[task] = max(self.latest.get(task, attempt), attempt)
            self.complete[key] = self.complete.get(key, True) and event.get("outcome") == "completed"

    def ran(self, task: str, attempt: int | None) -> bool:
        wanted = self.latest.get(task) if attempt is None else attempt
        return wanted is not None and self.complete.get((task, wanted), False)


def _has_writers(writers: Mapping[str, Any], task: Any) -> bool:
    named = writers.get(task)
    return isinstance(named, list | tuple) and len(named) > 0


def _independent(review: Event, writers: Mapping[str, Any]) -> bool:
    task = review["task_id"]
    return _has_writers(writers, task) and str(review.get("actor")).lower() not in {str(w).lower() for w in writers[task]}


def _current(reviews: Sequence[Event]) -> list[Event]:
    """The reviews of the latest reviewed attempt, so that a repaired task can pass, and those of the whole task."""
    latest = max((e["attempt"] for e in reviews if e.get("attempt") is not None), default=None)
    return [e for e in reviews if e.get("attempt") is None or e["attempt"] == latest]


def accepted_tasks(events: Sequence[Event], writers: Mapping[str, Any]) -> list[str]:
    """Tasks that somebody else than their writers accepted, that nobody rejected, and that really ran."""
    return _accepted_tasks(_of_kind(events, "review"), _Settled(_of_kind(events, "settle")), writers)


def _accepted_tasks(all_reviews: Sequence[Event], settled: _Settled, writers: Mapping[str, Any]) -> list[str]:
    by_task: dict[str, list[Event]] = {}
    for review in all_reviews:
        by_task.setdefault(review["task_id"], []).append(review)

    def accepted(task: str) -> bool:
        reviews = _current(by_task[task])
        if any(e.get("decision") == "rejected" for e in reviews):
            return False
        return any(e.get("decision") == "accepted" and _independent(e, writers) and settled.ran(task, e.get("attempt")) for e in reviews)

    return sorted((t for t in by_task if accepted(t)), key=order)


def _check_events(events: Sequence[Event]) -> None:
    seen: set[Any] = set()
    for e in events:
        if e.get("kind") not in ("reserve", "settle", "review"):
            continue
        if not isinstance(e.get("task_id"), str):
            fail("usage", "bad_event")
        attempt: Any = e.get("attempt")
        if not (whole(attempt) and attempt >= 0) and not (attempt is None and e["kind"] != "settle"):
            fail("usage", "bad_event")
        if e["kind"] == "settle" and e.get("reservation_id") is not None:
            if e["reservation_id"] in seen:
                fail("usage", "settled_twice")
            seen.add(e["reservation_id"])


def _latency(attempts: Sequence[Event], key: str) -> dict[str, Any]:
    known = [e[key] for e in attempts if number(e.get(key)) and e[key] >= 0]
    return {"n": len(known), "missing": len(attempts) - len(known), "p50": percentile(known, 50), "p95": percentile(known, 95)}


class _Missing:
    """Collects the names of missing inputs."""

    def __init__(self) -> None:
        self.names: set[str] = set()

    def total(self, rows: Sequence[Event], key: str, unit: int) -> Fraction | None:
        parts = [amount(e.get(key)) for e in rows]
        if any(p is None for p in parts):
            self.names.add(key)
            return None
        return sum((p for p in parts if p is not None), Fraction(0)) / unit

    def rate(self, rates: Mapping[str, Any], key: str) -> Fraction | None:
        value = amount(rates.get(key))
        if value is None:
            self.names.add(key)
        return value


def _micros(size: Fraction | None, rate: Fraction | None) -> int | None:
    return None if size is None or rate is None else round_to(size * rate)


def cost_report(events: Sequence[Event], rates: Mapping[str, Any], writers: Mapping[str, Any]) -> dict[str, Any]:
    """Cost of all attempts, rejected and failed ones too, divided by the accepted tasks.

    rates: currency, amortization_micros_per_hour, energy_micros_per_kwh, services_micros, review_micros_per_hour,
    and an optional tokens_micros_per_million tariff for settled, charged tokens.
    """
    _check_events(events)
    attempts, reviews = _of_kind(events, "settle"), _of_kind(events, "review")
    settled = _Settled(attempts)
    accepted = _accepted_tasks(reviews, settled, writers)
    # Work that was reserved and never settled may still run. Nobody knows what it cost.
    closed = {e["reservation_id"] for e in attempts if e.get("reservation_id") is not None}
    unsettled = sum(e.get("reservation_id") not in closed for e in _of_kind(events, "reserve"))
    missing = _Missing()
    acceptances = [e for e in reviews if e.get("decision") == "accepted"]
    if unsettled:
        missing.names.add("unsettled_attempts")
    if any(not _has_writers(writers, e["task_id"]) for e in acceptances):
        missing.names.add("writers")
    if any(not settled.ran(e["task_id"], e.get("attempt")) for e in acceptances):
        missing.names.add("accepted_work")
    unclear = bool(missing.names & {"writers", "accepted_work"})
    services = missing.rate(rates, "services_micros")
    parts = {
        "amortization": _micros(missing.total(attempts, "wall_ms", 3_600_000), missing.rate(rates, "amortization_micros_per_hour")),
        "energy": _micros(missing.total(attempts, "energy_wh", 1000), missing.rate(rates, "energy_micros_per_kwh")),
        "services": None if services is None else round_to(services),
        "review": _micros(missing.total(reviews, "review_minutes", 60), missing.rate(rates, "review_micros_per_hour")),
    }
    if "tokens_micros_per_million" in rates:
        rate = missing.rate(rates, "tokens_micros_per_million")
        if any(not whole(e.get("tokens_charged")) or e["tokens_charged"] < 0 for e in attempts):
            missing.names.add("tokens_charged")
            parts["tokens"] = None
        else:
            parts["tokens"] = _micros(missing.total(attempts, "tokens_charged", 1_000_000), rate)
    known = [p for p in parts.values() if p is not None]
    total = sum(known) if len(known) == len(parts) and not unsettled else None
    each = None if total is None or unclear or not accepted else round_to(Fraction(total, len(accepted)))
    status = "unknown" if total is None or unclear else "known" if accepted else "undefined"
    return {
        "currency": rates.get("currency"),
        "parts_micros": parts,
        "total_micros": total,
        "missing": sorted(missing.names, key=order),
        "attempts": len(attempts),
        "unsettled_attempts": unsettled,
        "failed_attempts": sum(e.get("outcome") != "completed" for e in attempts),
        "tasks": len({e["task_id"] for e in attempts}),
        "accepted": len(accepted),
        "per_accepted_micros": each,
        "per_accepted_status": status,
        "latency_ms": {name: _latency(attempts, key) for name, key in (("wall", "wall_ms"), ("queue", "queue_ms"), ("ttft", "ttft_ms"), ("decode", "decode_ms"))},
        "synthetic": any(e.get("synthetic") is True for e in attempts),
    }
