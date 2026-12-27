"""Replays a fixed mix of tasks on one machine at rising load.

Inference, simulation and node access have their own queues and workers. Inference also has memory: a model that is
not resident has to be loaded, and idle models leave to make room.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.canonical import order
from ..core.errors import fail
from ..core.exact import from_double, round_to
from .costs import percentile
from .sheets import number, positive
from .stress import Stream

QUEUES = ("inference", "simulation", "node_io")
Task = Mapping[str, Any]
Machine = Mapping[str, Any]


@dataclass
class _Running:
    task: Task
    start: float
    end: float


@dataclass
class _Memory:
    """Resident models in the order of their last use, and the caches of running requests."""

    machine: Machine
    resident: dict[str, None] = field(default_factory=dict)
    own: int = 0
    swaps: int = 0
    load_ms: float = 0.0

    def used(self) -> int:
        return self.own + sum(self.machine["models"][m]["weights_bytes"] for m in self.resident)

    def admit(self, name: str, active: set[str]) -> float | None:
        """Milliseconds to load the model, 0 when it is resident, None when running work holds the memory."""
        models, limit = self.machine["models"], self.machine["memory_bytes"]
        weights, own = models[name]["weights_bytes"], models[name]["own_bytes"]
        if name in self.resident:
            if self.used() + own > limit:
                return None
            del self.resident[name]  # it becomes the last one used
            self.resident[name] = None
            self.own += own
            return 0.0
        free, leave = limit - self.used(), []
        for other in self.resident:
            if free >= weights + own:
                break
            if other not in active:
                leave.append(other)
                free += models[other]["weights_bytes"]
        if free < weights + own:
            return None
        for other in leave:
            del self.resident[other]
        self.resident[name] = None
        self.own += own
        self.swaps += 1
        ms: float = weights / self.machine["storage_bytes_per_s"] * 1000
        self.load_ms += ms
        return ms


def _refusal(task: Task, machine: Machine, waiting: Mapping[str, list[Task]]) -> str | None:
    queue = task["queue"]
    if queue not in QUEUES:
        return "unknown_queue"
    if queue == "inference":
        model = machine["models"].get(task.get("model"))
        if model is None:
            return "unknown_model"
        if model["weights_bytes"] + model["own_bytes"] > machine["memory_bytes"]:
            return "memory_overflow"
    if machine["workers"][queue] == 0:
        return "no_worker"
    return "queue_full" if len(waiting[queue]) >= machine["max_queue"] else None


def replay(tasks: Iterable[Task], machine: Any) -> dict[str, Any]:
    """machine: memory_bytes, storage_bytes_per_s, workers, max_queue, models: {id: {weights_bytes, own_bytes}}.

    task: id, queue, at_ms, service_ms and, for inference, model.
    """
    if isinstance(machine, list | tuple):
        fail("refused", "independent_machines_cannot_pool")
    workers = machine["workers"]
    if not all(number(workers.get(q)) and workers[q] >= 0 for q in QUEUES) or not positive(machine["storage_bytes_per_s"]):
        fail("usage", "bad_machine")
    todo = sorted(tasks, key=lambda t: (t["at_ms"], order(t["id"])))
    waiting: dict[str, list[Task]] = {q: [] for q in QUEUES}
    busy = dict.fromkeys(QUEUES, 0.0)
    running: list[_Running] = []
    done: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    memory = _Memory(machine)
    now: float = 0
    peak = position = 0

    def start() -> None:
        nonlocal peak
        for queue in QUEUES:
            while waiting[queue] and sum(r.task["queue"] == queue for r in running) < workers[queue]:
                task = waiting[queue][0]
                active = {r.task["model"] for r in running if r.task["queue"] == "inference"}
                extra = memory.admit(task["model"], active) if queue == "inference" else 0.0
                if extra is None:
                    break
                waiting[queue].pop(0)
                ms = extra + task["service_ms"]
                running.append(_Running(task, now, now + ms))
                busy[queue] += ms
                peak = max(peak, memory.used())

    while position < len(todo) or running:
        arrivals = [todo[position]["at_ms"]] if position < len(todo) else []
        now = min([*arrivals, *(r.end for r in running)])
        for r in [r for r in running if r.end <= now]:
            running.remove(r)
            if r.task["queue"] == "inference":
                memory.own -= machine["models"][r.task["model"]]["own_bytes"]
            done.append({"queue": r.task["queue"], "wait_ms": r.start - r.task["at_ms"]})
        while position < len(todo) and todo[position]["at_ms"] <= now:
            task = todo[position]
            position += 1
            why = _refusal(task, machine, waiting)
            if why:
                refused.append({"id": task["id"], "queue": task["queue"], "reason": why})
            else:
                waiting[task["queue"]].append(task)
        start()
    if any(waiting.values()):
        fail("internal", "task_never_started")
    span = max(now, 1)

    def summary(queue: str) -> dict[str, Any]:
        waits = [d["wait_ms"] for d in done if d["queue"] == queue]
        return {
            "done": len(waits),
            "refused": sum(r["queue"] == queue for r in refused),
            "wait_ms_p50": percentile(waits, 50),
            "wait_ms_p95": percentile(waits, 95),
            "utilization": busy[queue] / (workers[queue] * span) if workers[queue] else 0,
        }

    return {"queues": {q: summary(q) for q in QUEUES}, "refused": refused, "swaps": memory.swaps, "load_ms": memory.load_ms, "peak_bytes": peak, "span_ms": span}


def make_mix(mix: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The same tasks for every load level. Only the gaps between arrivals shrink."""
    stream, tasks = Stream(mix["seed"], "mix", 0), []
    for shape in mix["shapes"]:
        for i in range(round_to(from_double(mix["per_hour"] * mix["hours"] * shape["share"]))):
            at_ms = stream.uniform() * mix["hours"] * 3_600_000
            service_ms = shape["service_ms"] * (0.5 + stream.uniform())
            task = {"id": f"{shape['name']}.{i}", "queue": shape["queue"], "at_ms": at_ms, "service_ms": service_ms}
            tasks.append({**task, "model": shape["model"]} if shape.get("model") else task)
    return tasks


def sweep(*, tasks: Sequence[Task], machine: Machine, levels: Sequence[float], max_wait_p95_ms: float) -> dict[str, Any]:
    """Replays the tasks at each load and names the first queue that is full or too slow."""

    def level(load: float) -> dict[str, Any]:
        result = replay([{**t, "at_ms": t["at_ms"] / load} for t in tasks], machine)
        queues = result["queues"]
        over = [q for q in QUEUES if queues[q]["refused"] > 0 or (queues[q]["wait_ms_p95"] or 0) > max_wait_p95_ms]
        return {"load": load, "saturated": over, **result, "refused": len(result["refused"])}

    rows = [level(load) for load in levels]
    first: dict[str, Any] = next((r for r in rows if r["saturated"]), {})
    busy = rows[0]["queues"]["inference"]["utilization"] * rows[0]["span_ms"] * machine["workers"]["inference"]
    return {"rows": rows, "saturates_at": first.get("load"), "bottleneck": first.get("saturated", []), "swap_share": rows[0]["load_ms"] / max(1, busy)}


def decode_ceiling(candidate: Mapping[str, Any], host: Mapping[str, Any]) -> float | None:
    """Memory bandwidth divided by the bytes that one token reads. No real system decodes faster than this."""
    bandwidth, weights = host["bandwidth_bytes_per_s"]["v"], candidate["weights_bytes"]["v"]
    active, total = candidate["parameters"]["active"]["v"], candidate["parameters"]["total"]["v"]
    if None in (bandwidth, weights, active, total):
        return None
    value: float = bandwidth / (weights * (active / total))
    return value if math.isfinite(value) else None
