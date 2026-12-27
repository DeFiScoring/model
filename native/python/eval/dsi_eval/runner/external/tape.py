"""What all anomaly sets share: names, times and the shape of one record. The record format is that of the classifier (#50)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from ...core.times import iso as _iso

TICK = 60_000
NETWORK = "net.synthetic"
MARKETS = ("market.one", "market.two")
FEEDS: Mapping[str, str] = {"feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.d": "up.four"}
NODES: Mapping[str, str] = {"x": "up.node-x", "y": "up.node-y"}

Record = dict[str, Any]
#: A filter returns the record, a changed one, several, or None when the record never arrives.
Filtered = Record | list[Record] | None


@dataclass(frozen=True)
class Case:
    family: str
    seed: int


def iso(ms: int) -> str:
    """UTC text without empty milliseconds."""
    return _iso(ms).replace(".000Z", "Z")


def subject_key(market: str) -> str:
    return f"{NETWORK}|{market}|metric.level"


def during(tick: int, start: int, end: int) -> bool:
    return start <= tick < end


def cases(families: Mapping[str, Any], seeds: tuple[int, ...]) -> tuple[Case, ...]:
    return tuple(Case(family, seed) for family in families for seed in seeds)


def slot_of(all_cases: tuple[Case, ...], case: Case) -> int:
    if case not in all_cases:
        raise TypeError("case")
    return all_cases.index(case)


def kept(filtered: Filtered) -> Iterator[Record]:
    if filtered is None:
        return
    yield from filtered if isinstance(filtered, list) else [filtered]


def chain_record(*, node: str, upstream: str, event: str, serial: int, block: Record, collected: int) -> Record:
    return {
        "type": "chain",
        "id": f"chain.{node}.{event}.{serial}",
        "network": NETWORK,
        "event": event,
        "source": f"node.{node}",
        "upstream": upstream,
        "basis": "reported",
        "block": block,
        "ancestor": None,
        "orphaned": [],
        "effective_at": block["time"],
        "collected_at": iso(collected),
        "first_known_at": iso(collected + 400),
    }


def observation(*, market: str, provider: str, upstream: str | None, serial: int, block: Record, collected: int, known: int, value: str, decimals: int) -> Record:
    return {
        "type": "observation",
        "id": f"obs.{market[7:]}.{provider[5:]}.{serial}",
        "network": NETWORK,
        "protocol": "protocol.synthetic",
        "subject": market,
        "metric": "metric.level",
        "provider": provider,
        "upstream": upstream,
        "block": block,
        "effective_at": block["time"],
        "collected_at": iso(collected),
        "first_known_at": iso(known),
        "revision": 0,
        "correction_of": None,
        "correction_reason": None,
        "status": "observed",
        "value": value,
        "unit": "unit.synthetic",
        "decimals": decimals,
        "missing_reason": None,
        "completeness": {"received": 100, "expected": 100},
        "schema_revision": "schema.v1",
        "model_revision": "model.m1",
        "finality": "observed",
    }


def scenario(*, start: int, calibration: int, length: int, records: list[Record]) -> Record:
    """`calibration` and `length` count ticks."""
    return {
        "schema": "dsi.anomaly-scenario/1",
        "network": NETWORK,
        "start": iso(start),
        "end": iso(start + length * TICK),
        "calibration": {"from": iso(start - calibration * TICK), "to": iso(start)},
        "records": records,
    }


def wander(unit: Callable[[], float], base: float, count: int, step: float) -> list[float]:
    """A level that moves by at most `step` ppm per tick."""
    level = base * (1 + unit())
    out = []
    for _ in range(count):
        level *= 1 + (unit() - 0.5) * 2 * step / 1e6
        out.append(level)
    return out
