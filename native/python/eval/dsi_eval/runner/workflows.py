"""Repeatable workflow for one autonomy stage.

It checks the prerequisites, runs every registered task once per run, keeps a checkpoint after each task, and then
judges. The executor is passed in. A rehearsal with a scripted executor is marked as a test double and stays
insufficient by construction.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from typing import Any, Protocol

from ..core.canonical import digest, seal, sealed
from ..protocol.stages import STAGES, assess_stage, stage_evidence, stage_of
from ..protocol.values import equal, get
from .figures import plain_copy

Json = dict[str, Any]
SOURCES = ("measured", "test-double")


class Executor(Protocol):
    """Does one task and reports what an independent observer saw: {outcome, checks}.

    request: {stage, run, task, classes}. It has to stop when `cancelled` is set.
    """

    def __call__(self, request: Json, cancelled: threading.Event) -> Any: ...


class Checkpoint(Protocol):
    def load(self) -> Any: ...

    def save(self, state: Json) -> None: ...


def _execute(execute: Executor, request: Json, timeout_s: float) -> Json:
    """The row of one task. An executor that hangs, raises or returns something else gives a failed task."""
    cancelled, box = threading.Event(), []

    def work() -> None:
        try:
            box.append((True, execute(deepcopy(request), cancelled)))
        except BaseException:  # whatever it raises, the task has failed and the run goes on
            box.append((False, None))

    def failed(outcome: str) -> Json:
        return {"task": request["task"], "outcome": outcome, "checks": {}}

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout_s)
    cancelled.set()
    if not box:
        return failed("timeout")
    good, got = box[0]
    if not good or not isinstance(get(got, "outcome"), str):
        return failed("error")
    try:
        checks = get(got, "checks")
        return {"task": request["task"], "outcome": got["outcome"], "checks": plain_copy({} if checks is None else checks)}
    except Exception:  # a report that has no canonical form cannot be sealed
        return failed("error")


class _Progress:
    """The state of one run. It is saved before and after every task."""

    def __init__(self, checkpoint: Checkpoint, state: Json) -> None:
        self._checkpoint, self.state = checkpoint, state

    def _keep(self, **change: Any) -> None:
        self.state = seal({**self.state, **change})
        self._checkpoint.save(self.state)

    def rows(self, run: str) -> list[Json]:
        rows: list[Json] = self.state["runs"].get(run, [])
        return rows

    def start(self, at: str) -> None:
        self._keep(interrupted=at)

    def put(self, run: str, row: Json) -> None:
        self._keep(runs={**self.state["runs"], run: [*self.rows(run), row]}, interrupted=None)


def run_stage(
    *,
    stage: int,
    registration: Json,
    execute: Executor,
    source: str,
    split: str,
    open_prerequisites: Sequence[int],
    subject: Json,
    operator: str,
    evaluator: str,
    builders: Sequence[str],
    checkpoint: Checkpoint,
    clock: Callable[[], str],
    contamination: Any = None,
    attachments: Mapping[str, Any] | None = None,
    comparison: Any = None,
    timeout_s: float = 60.0,
    stop: Callable[[], bool] = lambda: False,
) -> Json:
    """`open_prerequisites`: a real measurement does not start while one is open. `clock` gives UTC text."""
    spec = stage_of(stage)
    if spec is None or not sealed(registration) or not equal(registration.get("stage"), stage):
        raise TypeError("stage_and_registration")
    if source not in SOURCES:
        raise TypeError("source")
    blocked = assess_stage(stage, open_prerequisites=open_prerequisites, now=clock())
    if source == "measured" and blocked["status"] == "blocked":
        return {"status": "not_started", "assessment": blocked, "evidence": None}
    # Everything that shapes the result is in the key, so a run cannot continue as another one.
    key = digest([registration["digest"], source, split, subject, operator, evaluator, list(builders)])
    saved = checkpoint.load()
    if saved is not None and (not sealed(saved) or saved.get("key") != key):
        return {"status": "refused", "reason": "checkpoint_of_another_run", "assessment": None, "evidence": None}
    progress = _Progress(checkpoint, saved or seal({"key": key, "started_at": clock(), "runs": {}, "interrupted": None}))
    for run in (r["id"] for r in spec["runs"]):
        for task in registration["runs"][run]:
            name, at = task["task"], f"{run}:{task['task']}"
            if any(r["task"] == name for r in progress.rows(run)):
                continue
            if stop():
                return {"status": "stopped", "reason": f"before:{at}", "assessment": None, "evidence": None}
            # A task that was running at a crash may have had effects. It is not repeated, and counts as not passed.
            if progress.state["interrupted"] == at:
                progress.put(run, {"task": name, "outcome": "interrupted", "checks": {}})
                continue
            progress.start(at)
            progress.put(run, _execute(execute, {"stage": stage, "run": run, "task": name, "classes": list(task["classes"])}, timeout_s))
    evidence = stage_evidence(
        {
            "stage": stage,
            "subject": subject,
            "registration_digest": registration["digest"],
            "source": source,
            "split": split,
            "contamination_digest": get(contamination, "digest"),
            "measured_from": progress.state["started_at"],
            "measured_at": clock(),
            "operator": operator,
            "evaluator": evaluator,
            "builders": list(builders),
            "runs": progress.state["runs"],
            "attachments": dict(attachments or {}),
            "comparison": comparison,
        }
    )
    assessment = assess_stage(stage, open_prerequisites=open_prerequisites, registration=registration, evidence=evidence, contamination=contamination, now=clock())
    return {"status": "completed", "evidence": evidence, "assessment": assessment}


def stage_overview(*, open_prerequisites: Sequence[int], now: str) -> list[Json]:
    """One line per stage: what blocks it today."""
    rows = []
    for s in STAGES["stages"]:
        a = assess_stage(s["stage"], open_prerequisites=open_prerequisites, now=now)
        rows.append({"track": "autonomy-stage", "target": f"S{s['stage']}", "name": s["name"], "status": a["status"], "reasons": a["reasons"]})
    return rows
