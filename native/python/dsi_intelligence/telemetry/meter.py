"""Reservations and budgets for local work.

reserve() is called before every dispatch and settle() exactly once after it. Both are ledger events, so the counters are
a pure replay of the ledger and a restart sees the same totals.

- Memory pools are separate: simulation cannot use inference memory. The weights of a model (shared_bytes) count once
  however many requests use them, and each request adds its own cache (own_bytes). A pool belongs to one machine.
- Running out of memory refuses one dispatch. Going over a task or run budget is a breach: it is recorded, and every later
  dispatch for that task, or for the whole run, is refused.
- If the backend gave no token counts, the full reservation is charged.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from ..core.errors import DsiError
from ..core.kit import is_int
from .ledger import Ledger, LedgerError

_LIMITS = (("tokens", "max_tokens"), ("wall", "max_wall_ms"), ("steps", "max_steps"))


def _check_budget(name: str, budget: Any) -> None:
    if not isinstance(budget, dict) or not all(is_int(budget.get(limit), 1) for _, limit in _LIMITS):
        raise ValueError(f"{name} budget needs positive {', '.join(limit for _, limit in _LIMITS)}")


def _no(code: str, reason: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "reason": reason}


def _nothing_used() -> dict[str, Any]:
    return {"tokens": 0, "wall": 0, "steps": 0}


class Meter:
    """Use create_meter()."""

    def __init__(self, ledger: Ledger, pools: dict[str, dict[str, Any]], task_budget: dict[str, int], run_budget: dict[str, int], owner: str) -> None:
        _check_budget("task", task_budget)
        _check_budget("run", run_budget)
        for name, pool in pools.items():
            if not is_int(pool.get("memory_bytes"), 1) or not pool.get("machine"):
                raise ValueError(f"pool {name} needs memory_bytes and machine")
        self.owner = owner
        self._ledger, self._pools = ledger, pools
        self._task_budget, self._run_budget = task_budget, run_budget
        self._open: dict[str, dict[str, Any]] = {}
        self._holding: dict[str, dict[str, Any]] = {}
        self._settled: set[str] = set()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._breached: dict[str, str] = {}
        self._run = _nothing_used()
        self._halted: str | None = None
        self._run_breach: str | None = None
        self._listeners: list[Callable[[str], object]] = []
        for e in ledger.events():
            self._apply(e)

    # The counters are only ever changed here, from an event that the ledger holds.
    def _apply(self, e: dict[str, Any]) -> None:
        kind = e["kind"]
        if kind == "reserve":
            self._open[e["reservation_id"]] = self._holding[e["reservation_id"]] = e
            for used in (self._usage(e["task_id"]), self._run):
                used["tokens"] += e["tokens_reserved"]
                used["wall"] += e["wall_reserved_ms"]
                used["steps"] += e["steps"]
        elif kind == "settle":
            r = self._open.pop(e["reservation_id"], None)
            if r is None:
                return
            self._settled.add(e["reservation_id"])
            for used in (self._usage(r["task_id"]), self._run):
                used["tokens"] += e["tokens_charged"] - r["tokens_reserved"]
                used["wall"] += e["wall_ms"] - r["wall_reserved_ms"]
        elif kind == "memory_released":
            self._holding.pop(e["reservation_id"], None)
        elif kind == "breach":
            if e["limit"].startswith("run_"):
                self._run_breach = e["reason"]
            else:
                self._breached[e["task_id"]] = e["reason"]
        elif kind == "halt":
            self._halted = e["reason"]
        elif kind == "resume":
            self._halted = None

    def _usage(self, task_id: str) -> dict[str, Any]:
        return self._tasks.setdefault(task_id, _nothing_used())

    def _write(self, event: dict[str, Any]) -> dict[str, Any]:
        r = self._ledger.append(event)
        if not r["duplicate"]:
            self._apply(r["event"])
        return r

    def _memory(self, pool: str) -> tuple[int, dict[str, int]]:
        """Bytes in use, and the part of it that each loaded model shares."""
        shared: dict[str, int] = {}
        own = 0
        for r in self._holding.values():
            if r["pool"] == pool:
                own += r["own_bytes"]
                key = r.get("model_id", r["reservation_id"])
                shared[key] = max(shared.get(key, 0), r["shared_bytes"])
        return own + sum(shared.values()), shared

    def _breach(self, task_id: str, limit: str, reason: str) -> dict[str, Any]:
        self._write({"event_id": f"breach:{limit}:{task_id}", "kind": "breach", "task_id": task_id, "limit": limit, "reason": reason})
        return _no("budget_exceeded", reason)

    def _stopped(self, task_id: str) -> dict[str, Any] | None:
        if not self._ledger.available():
            return _no("meter_unavailable", "ledger_unavailable")
        if self._halted:
            return _no("halted", self._halted)
        if self._run_breach:
            return _no("budget_exceeded", self._run_breach)
        if task_id in self._breached:
            return _no("budget_exceeded", self._breached[task_id])
        return None

    def reserve(
        self, *, task_id: str, attempt: int, pool: str = "inference", model_id: str | None = None, backend: str | None = None,
        context_tokens: int | None = None, tokens: int, wall_ms: int, steps: int = 1, shared_bytes: int = 0, own_bytes: int = 0,
    ) -> dict[str, Any]:
        """{ok: True, reservation_id} or {ok: False, code, reason}."""
        if stopped := self._stopped(task_id):
            return stopped
        if pool not in self._pools:
            return _no("insufficient_memory", "unknown_pool")
        reservation_id = f"{task_id}:{attempt}"
        if reservation_id in self._open or reservation_id in self._settled:
            return _no("duplicate_attempt", "already_reserved")
        want = {"tokens": tokens, "wall": wall_ms, "steps": steps}
        if not all(is_int(v, 0) for v in (attempt, *want.values(), shared_bytes, own_bytes)):
            return _no("invalid_request", "field_invalid")
        for scope, used, budget in (("task", self._usage(task_id), self._task_budget), ("run", self._run, self._run_budget)):
            for k, limit in _LIMITS:
                if used[k] + want[k] > budget[limit]:
                    return self._breach(task_id, f"{scope}_{k}", f"{scope}_{k}_budget")
        total, shared = self._memory(pool)
        if total + own_bytes + max(0, shared_bytes - shared.get(model_id, 0)) > self._pools[pool]["memory_bytes"]:
            return _no("insufficient_memory", "pool_full")
        event = {
            "event_id": f"reserve:{reservation_id}", "kind": "reserve", "task_id": task_id, "attempt": attempt, "reservation_id": reservation_id,
            "owner": self.owner, "pool": pool, "tokens_reserved": tokens, "wall_reserved_ms": wall_ms, "steps": steps, "shared_bytes": shared_bytes,
            "own_bytes": own_bytes, "retry": attempt > 0,
        }
        event |= {k: v for k, v in (("model_id", model_id), ("backend", backend)) if v}
        if context_tokens is not None:
            event["context_tokens"] = context_tokens
        try:
            self._write(event)
        except LedgerError as e:
            return _no("meter_unavailable" if e.code == "ledger_unavailable" else "invalid_request", e.code)
        return {"ok": True, "reservation_id": reservation_id}

    def settle(
        self, reservation_id: str, *, outcome: str | None = None, error_code: str | None = None, tokens_in: int | None = None,
        tokens_out: int | None = None, dispatched: bool = True, wall_ms: float = 0, memory_held: bool = False,
        reserve_on_mismatch: bool = False, **measured: Any,
    ) -> dict[str, Any]:
        """Idempotent. The first settlement wins and later ones change nothing. Unknown counts stay None in the ledger."""
        r = self._open.get(reservation_id)
        if r is None:
            known = reservation_id in self._settled
            return {"ok": known, "duplicate": known}
        actual = tokens_in is not None and tokens_out is not None
        basis = "none" if not dispatched else "actual" if actual else "reserved"
        charged = 0 if basis == "none" else tokens_in + tokens_out if actual else r["tokens_reserved"]
        if dispatched and reserve_on_mismatch and charged < r["tokens_reserved"]:
            basis, charged = "reserved", r["tokens_reserved"]
        self._write({
            "event_id": f"settle:{reservation_id}", "kind": "settle", "task_id": r["task_id"], "attempt": r["attempt"], "reservation_id": reservation_id,
            "outcome": outcome, "error_code": error_code, "tokens_in": tokens_in, "tokens_out": tokens_out, "tokens_charged": charged,
            "tokens_basis": basis, "wall_ms": wall_ms, **{k: r[k] for k in ("model_id", "backend") if k in r}, **measured,
        })
        if not memory_held:
            self.release_memory(reservation_id)
        used = self._usage(r["task_id"])
        if used["tokens"] > self._task_budget["max_tokens"] or used["wall"] > self._task_budget["max_wall_ms"]:
            self._breach(r["task_id"], "task_actual", "task_actual_over_budget")
        return {"ok": True, "duplicate": False, "tokens_charged": charged}

    def release_memory(self, reservation_id: str) -> bool:
        if reservation_id not in self._holding:
            return False
        self._write({"event_id": f"memory:{reservation_id}", "kind": "memory_released", "reservation_id": reservation_id})
        return True

    def recover(self, is_alive: Callable[[str], bool] | None = None) -> list[str]:
        """After a crash: closes what a dead owner left open, at full charge."""
        alive = is_alive or (lambda owner: owner == self.owner)
        orphans = [r for r in self._open.values() if not alive(r["owner"])]
        for r in orphans:
            self.settle(r["reservation_id"], outcome="orphaned", error_code="owner_gone", wall_ms=r["wall_reserved_ms"])
        for r in list(self._holding.values()):
            if r["reservation_id"] not in self._open and not alive(r["owner"]):
                self.release_memory(r["reservation_id"])
        return [r["reservation_id"] for r in orphans]

    def halt(self, reason: str = "operator") -> None:
        # Stopping must work even when the ledger cannot be written.
        self._halted = reason
        try:
            self._ledger.append({"event_id": f"halt:{uuid.uuid4()}", "kind": "halt", "reason": reason})
        except DsiError:
            pass  # still halted in this process
        for f in list(self._listeners):
            f(reason)

    def resume(self, *, actor: str | None = None, reason: str | None = None) -> None:
        """Needs a named person. Without one the ledger refuses the event."""
        self._write({"event_id": f"resume:{uuid.uuid4()}", "kind": "resume", "actor": actor, "reason": reason})

    def on_halt(self, f: Callable[[str], object]) -> Callable[[], None]:
        self._listeners.append(f)
        return lambda: self._listeners.remove(f) if f in self._listeners else None

    def review(self, *, task_id: str, attempt: int | None = None, actor: str, decision: str, review_minutes: float | None = None) -> dict[str, Any]:
        """attempt: the attempt that was reviewed. Without it the review is about the whole task, and one reviewer can give only one."""
        part, of = ("", {}) if attempt is None else (f"{attempt}:", {"attempt": attempt})
        return self._write({
            "event_id": f"review:{task_id}:{part}{actor}", "kind": "review", "task_id": task_id, **of, "actor": actor, "decision": decision,
            "review_minutes": review_minutes,
        })

    def snapshot(self) -> dict[str, Any]:
        return {
            "halted": self._halted, "run": dict(self._run), "run_breach": self._run_breach, "open": len(self._open), "breached": dict(self._breached),
            "pools": {k: {"machine": p["machine"], "used_bytes": self._memory(k)[0], "memory_bytes": p["memory_bytes"]} for k, p in self._pools.items()},
        }


def create_meter(
    *, ledger: Ledger, pools: dict[str, dict[str, Any]], task_budget: dict[str, int], run_budget: dict[str, int], owner: str | None = None
) -> Meter:
    return Meter(ledger, pools, task_budget, run_budget, owner or f"run-{uuid.uuid4()}")
