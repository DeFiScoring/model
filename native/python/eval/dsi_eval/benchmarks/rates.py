"""Throughput at a fixed size and at twice that size, on one runtime.

reservations: reserve and settle through the meter, with a ledger file that is flushed to disk as in real use (#119).
answers: questions about a made-up repository with a scripted model. It measures search and checking, not a model.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol

from ..core.canonical import seal
from ..core.errors import fail
from . import host
from .costs import percentile
from .made_up import Workspace, workspace
from .served import rounded
from .sheets import whole

Infer = Callable[[Mapping[str, Any]], Mapping[str, Any]]
Ask = Callable[[str, Infer], Mapping[str, Any]]
"""A question and a model in, an answer out: status, and receipt.result after every citation was read again from Git."""

EVIDENCE = re.compile(r'<evidence label="(E[0-9]+)"[^>]*>\n(.*?)\n</evidence>', re.S)
NOTE = "The model is a script that takes no time. The answers show the cost of search, checks and receipts only."


class Reservations(Protocol):
    def reserve(self, task_id: str, *, tokens: int, wall_ms: int, shared_bytes: int, own_bytes: int) -> str | None:
        """The ID of the reservation, or None when it was refused."""

    def settle(self, reservation_id: str, *, tokens_in: int, tokens_out: int, wall_ms: int) -> bool: ...


@dataclass(frozen=True)
class Programs:
    """What the bench measures. `stub` is True for everything that is not the real meter and the real assistant."""

    stub: bool
    meter: Callable[[Path], AbstractContextManager[Reservations]]
    asker: Callable[[Workspace], AbstractContextManager[Ask]]


@dataclass(frozen=True)
class Count:
    asked: int
    done: int
    seconds: float


def reservations(programs: Programs, tasks: int, width: int = 8) -> Count:
    """Tasks are open side by side, `width` at a time, so that reservations compete for the same pool."""
    with TemporaryDirectory(prefix="dsi-rates-") as folder, programs.meter(Path(folder, "ledger.jsonl")) as meter:
        started, done = time.perf_counter(), 0
        for first in range(0, tasks, width):
            names = [f"t{i}" for i in range(first, min(first + width, tasks))]
            opened = [meter.reserve(name, tokens=100, wall_ms=1000, shared_bytes=10**9, own_bytes=10**6) for name in names]
            done += sum(meter.settle(i, tokens_in=60, tokens_out=20, wall_ms=5) for i in opened if i is not None)
        return Count(tasks, done, time.perf_counter() - started)


def _scripted(i: int) -> Infer:
    text = f"LIMIT_{i} = {i * 7 + 1}"

    def infer(request: Mapping[str, Any]) -> Mapping[str, Any]:
        label = next((m[1] for m in EVIDENCE.finditer(request["messages"][-1]["content"]) if f"{text};" in m[2]), None)
        claims = [{"text": f"`LIMIT_{i}` is {i * 7 + 1}.", "evidence": [label], "quote": text}] if label else []
        return {"ok": True, "json": {"claims": claims, "uncertainty": [], "missing": []}, "run": {"schema": "dsi.inference-run.v1"}, "tool_proposals": []}

    return infer


def answers(programs: Programs, questions: int, files: int = 100) -> Count:
    """An answer counts when its citation was read again from Git and its receipt passed."""
    made = {f"config/limit{i}.js": f"export const LIMIT_{i} = {i * 7 + 1};\n" for i in range(files)}
    with workspace(made) as place, programs.asker(place) as ask:
        started, done = time.perf_counter(), 0
        for n in range(questions):
            i = n % files
            said = ask(f"What is the value of limit {i}?", _scripted(i))
            done += said.get("status") == "answered" and (said.get("receipt") or {}).get("result") == "passed"
        return Count(questions, done, time.perf_counter() - started)


def summary(size: int, counts: Sequence[Count], per_seconds: int) -> dict[str, Any]:
    """Only finished work counts. `done_each_run` shows the runs that lost some of it."""
    rate = [c.done / c.seconds * per_seconds for c in counts if c.seconds > 0]
    known = len(rate) == len(counts) > 0
    figures = {"p50": percentile(rate, 50), "slowest": min(rate), "fastest": max(rate)} if known else dict.fromkeys(("p50", "slowest", "fastest"))
    return {"size": size, "runs": len(counts), "done_each_run": list(dict.fromkeys(c.done for c in counts)), **{k: rounded(v, 0) for k, v in figures.items()}}


def measure(programs: Programs | None, *, runs: int = 5, tasks: int = 500, questions: int = 30) -> dict[str, Any]:
    if programs is None:
        fail("unavailable", "no_meter_and_assistant_connected")
    if not all(whole(n) and n > 0 for n in (runs, tasks, questions)):
        fail("usage", "bad_count")
    reservations(programs, 50)
    answers(programs, 3)  # the first run also pays for loading code
    here = host.describe()
    return seal(
        {
            "schema": "dsi.throughput.v1",
            "state": "measured",
            **({"stub": True} if programs.stub else {}),
            "model": None,
            "machine": {"cpu": here["cpu"], "cpus": here["cpus"]},
            "reservations_per_second": [summary(n, [reservations(programs, n) for _ in range(runs)], 1) for n in (tasks, 2 * tasks)],
            "verified_answers_per_minute": [summary(n, [answers(programs, n) for _ in range(runs)], 60) for n in (questions, 2 * questions)],
            "note": NOTE,
        }
    )
