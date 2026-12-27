"""Synthetic events, budgets and a disk that can fail."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from dsi_intelligence.telemetry.ledger import open_ledger
from dsi_intelligence.telemetry.meter import create_meter

GB = 10**9
BIG = {"max_tokens": 10**6, "max_wall_ms": 10**9, "max_steps": 1000}
POOLS = {"inference": {"memory_bytes": 10 * GB, "machine": "machine.a"}, "simulation": {"memory_bytes": 2 * GB, "machine": "machine.a"}}


def make(**o: Any) -> Any:
    return create_meter(**{"ledger": o.pop("ledger", None) or open_ledger(), "pools": POOLS, "task_budget": BIG, "run_budget": BIG, **o})


def want(task_id: str, **o: Any) -> dict[str, Any]:
    return {"task_id": task_id, "attempt": 0, "model_id": "m", "tokens": 100, "wall_ms": 1000, "shared_bytes": 6 * GB, "own_bytes": GB, **o}


def stop_event(n: int) -> dict[str, Any]:
    return {"event_id": f"halt:{n}", "kind": "halt", "reason": "operator"}


class Disk:
    """The functions of `os`, with another write."""

    def __init__(self, write: Callable[[int, bytes], int]) -> None:
        self.write = write

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)


def settled(task_id: str, attempt: int, **o: Any) -> dict[str, Any]:
    return {"kind": "settle", "task_id": task_id, "attempt": attempt, "outcome": "completed", "wall_ms": 3_600_000, "energy_wh": 100, **o}


def reviewed(task_id: str, actor: str, decision: str, **o: Any) -> dict[str, Any]:
    return {"kind": "review", "task_id": task_id, "actor": actor, "decision": decision, "review_minutes": 30, **o}


RATES = {
    "currency": "USD", "amortization_micros_per_hour": 100_000, "energy_micros_per_kwh": 200_000, "services_micros": 0,
    "review_micros_per_hour": 60_000_000,
}
