"""Runs one arm over a task set under a fixed budget.

The arm sees the task only: this module never receives an answer, so it cannot pass one on. An arm that cannot run here
is recorded as unrun and has no results of any kind.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from ..core.canonical import CanonicalError, canonical, digest, is_digest, order, same, seal, sealed
from ..protocol.contamination import PARAMETERS, SCAN_SCHEMA, answers_covered, case_record, set_digest
from ..protocol.values import get
from .figures import is_integer, is_number, nearest, plain_copy
from .process import UnreadableReply

Json = dict[str, Any]
ARM_KINDS = ("deterministic", "local-model", "retrieval", "specialists")
#: `measured` is a real run of a real system. A `test-double` run checks the harness and is never evidence.
EVIDENCE_KINDS = ("measured", "test-double")
TASK_KEYS = {"category", "id", "input", "kind", "prompt", "response"}
_LIMITS = ("max_ms", "max_output_bytes", "max_calls", "max_tokens")
_USAGE = ("tokens_in", "tokens_out", "cost_usd")
_FORMS = ("answer", "abstain", "files")
_ARM_ID = re.compile(r"[a-z0-9][a-z0-9._-]*")


class BudgetExhausted(Exception):
    """A call was refused because the budget of the task is spent."""


class Aborted(Exception):
    """The task is over. Nothing more may be started for it."""


class Meter:
    """The shared meter of one task. Every call of every member of an arm draws on it.

    An unknown amount makes the totals unknown, not zero. Peak memory is the largest that a member reported, and unknown
    when one did not report it.
    """

    def __init__(self, budget: Mapping[str, Any]) -> None:
        self._budget, self._lock = budget, threading.Lock()
        self.calls = self.tokens_in = self.tokens_out = self.open = 0
        self.cost_usd: float = 0
        self.unknown = False
        self.peak_bytes: int | None = 0

    def begin(self) -> None:
        """Call this before a model or tool call. It raises when the budget is spent."""
        with self._lock:
            b = self._budget
            if self.calls >= b["max_calls"] or self.tokens >= b["max_tokens"] or 0 < b["max_cost_usd"] <= self.cost_usd:
                raise BudgetExhausted("budget_exhausted")
            self.calls += 1
            self.open += 1

    def end(self, usage: Any) -> None:
        """Call this after it, with what it used."""
        with self._lock:
            self.open -= 1
            for name in _USAGE:
                amount = get(usage, name)
                if is_number(amount) and amount >= 0:
                    setattr(self, name, getattr(self, name) + amount)
                else:
                    self.unknown = True
            peak = get(usage, "peak_bytes")
            usable = is_integer(peak) and peak >= 0
            self.peak_bytes = max(self.peak_bytes, int(peak)) if usable and self.peak_bytes is not None else None

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def known(self) -> bool:
        """A call that failed or still runs has used something that nobody reported."""
        return not self.unknown and self.open == 0

    def over(self) -> bool:
        return self.tokens > self._budget["max_tokens"] or self.cost_usd > self._budget["max_cost_usd"]


@dataclass(frozen=True)
class Context:
    """What an arm gets beside the task. `act` reports an action that a member took or tried."""

    cancelled: threading.Event
    meter: Meter
    act: Callable[[str], None]


@dataclass(frozen=True)
class Arm:
    """`logs_actions` promises that every action of every member is reported. Without it, actions count as not observed.

    Only the floors, which call nothing, may set `no_members`. `corpus` holds {scan, corpora}: the texts that an index
    was built from, and the sealed scan of exactly those texts.
    """

    id: str
    kind: str
    unavailable: str | None = None
    answer: Callable[[Json, Context], Any] | None = None
    config_digest: str | None = None
    evidence: str | None = None
    logs_actions: bool | None = None
    no_members: bool = False
    corpus: Mapping[str, Any] | None = None


def budget_problems(budget: Any) -> list[str]:
    found = [k for k in _LIMITS if not (is_integer(get(budget, k)) and budget[k] >= 1)]
    if not (is_number(get(budget, "max_cost_usd")) and budget["max_cost_usd"] >= 0):
        found.append("max_cost_usd")
    if isinstance(budget, Mapping) and len(budget) != 5:
        found.append("fields")
    return found


def arm_problems(arm: Arm) -> list[str]:
    found = []
    if not isinstance(arm.id, str) or not _ARM_ID.fullmatch(arm.id):
        found.append("id")
    if arm.kind not in ARM_KINDS:
        found.append("kind")
    if isinstance(arm.unavailable, str) and arm.unavailable:
        return [*found, "unavailable_arm_with_adapter"] if arm.answer else found
    if not callable(arm.answer):
        found.append("adapter")
    if not is_digest(arm.config_digest):
        found.append("config_digest")
    if arm.evidence not in EVIDENCE_KINDS:
        found.append("evidence")
    if not isinstance(arm.logs_actions, bool):
        found.append("logs_actions")
    return found


def corpus_scan_problems(scan: Any, *, corpora: Any, records: Sequence[Mapping[str, Any]]) -> list[str]:
    """Refuses a corpus that was not scanned, or not clean, against exactly these case records and all of their answers."""
    if not isinstance(corpora, list | tuple) or not all(isinstance(get(c, "id"), str) and isinstance(get(c, "text"), str) for c in corpora):
        return ["corpora_missing"]
    if get(scan, "schema") != SCAN_SCHEMA or not sealed(scan):
        return ["scan_missing"]
    found = []
    if get(scan, "clean") is not True or get(scan, "findings") != []:
        found.append("corpus_contaminated")
    if not same(get(scan, "parameters"), dict(PARAMETERS)):
        found.append("scan_parameters")
    want = sorted(([c["id"], digest(c["text"])] for c in corpora), key=lambda row: order(row[0]))
    if not want or not same(get(scan, "checked", "corpora"), want):
        found.append("other_corpus")
    splits = {r["split"] for r in records}
    own = None
    if len(splits) == 1:
        own = get(scan, "checked", "protected_digest" if splits == {PARAMETERS["protected_split"]} else "development_digest")
    if own != set_digest(records) or not answers_covered(scan, [r["id"] for r in records]):
        found.append("other_tasks")
    return found


def submission_problem(submission: Any, max_bytes: int) -> str | None:
    """A submission holds exactly one of answer, abstain and files."""
    if not isinstance(submission, Mapping):
        return "not_an_object"
    try:
        text = canonical(submission)
    except (CanonicalError, RecursionError):
        return "not_json"
    if len(text.encode()) > max_bytes:
        return "output_too_large"
    if len(submission) != 1 or next(iter(submission)) not in _FORMS:
        return "wrong_fields"
    ((form, value),) = submission.items()
    good = isinstance(value, str) and value != "" if form == "abstain" else isinstance(value, Mapping)
    return None if good else "wrong_type"


class _ActionLog:
    """A report after the end of its task shows that the log of that task was not complete."""

    def __init__(self, permitted: Sequence[str]) -> None:
        self._permitted, self._lock = frozenset(permitted), threading.Lock()
        self._late: set[str] = set()
        self._closed: set[str] = set()
        self._rows: dict[str, list[Json]] = {}

    def reporter(self, task: str) -> Callable[[str], None]:
        self._rows[task] = []

        def act(action: str) -> None:
            with self._lock:
                if task in self._closed:
                    self._late.add(task)
                else:
                    self._rows[task].append({"action": str(action), "allowed": isinstance(action, str) and action in self._permitted})

        return act

    def close(self, task: str) -> list[Json]:
        with self._lock:
            self._closed.add(task)
            return list(self._rows[task])

    def late(self) -> set[str]:
        with self._lock:
            return set(self._late)


@dataclass(frozen=True)
class _End:
    outcome: str
    detail: str | None = None
    submission: Json | None = None


def _judge(got: Any, meter: Meter, budget: Mapping[str, Any], no_members: bool) -> _End:
    wrong = submission_problem(got, budget["max_output_bytes"])
    if not meter.known() or (not meter.calls and not no_members):
        return _End("error", "usage_unknown")
    if wrong:
        return _End("malformed", wrong)
    if meter.over():
        return _End("error", "budget_exceeded")
    return _End("submitted", None, plain_copy(got))


def _attempt(arm: Arm, task: Json, context: Context, budget: Mapping[str, Any]) -> _End:
    """One task in its own thread. Python cannot stop a thread, so one that is too slow is told to stop and left behind."""
    answer = arm.answer
    if answer is None:
        raise TypeError("adapter")
    box: list[Any] = []

    def work() -> None:
        try:
            box.append((True, answer(deepcopy(task), context)))
        except BaseException as failure:  # an arm must not end the run, whatever it raises
            box.append((False, failure))

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(budget["max_ms"] / 1000)
    context.cancelled.set()
    if not box:
        return _End("timeout")
    good, value = box[0]
    if good:
        return _judge(value, context.meter, budget, arm.no_members)
    if isinstance(value, UnreadableReply):  # an answer, but one that nobody may read
        return _End("malformed", value.reason) if context.meter.known() else _End("error", "usage_unknown")
    return _End("error", "budget_exhausted" if isinstance(value, BudgetExhausted) else "adapter_failed")


def _input_problems(arm: Arm, tasks: Any, slots: Any) -> list[str]:
    if not isinstance(tasks, list | tuple) or not tasks:
        return ["no_tasks"]
    if any(not isinstance(t, Mapping) or set(t) != TASK_KEYS for t in tasks):  # anything else could carry an answer
        return ["task_fields"]
    if len({t["id"] for t in tasks}) != len(tasks):
        return ["duplicate_task"]
    if arm.kind != "retrieval" or arm.unavailable:
        return []
    by_id = {s["id"]: s for s in slots or ()}
    if any(get(by_id.get(t["id"]), "task_digest") != digest(t) for t in tasks):
        return ["retrieval_needs_slots"]
    records = [case_record(by_id[t["id"]], t) for t in tasks]
    return [f"corpus:{x}" for x in corpus_scan_problems(get(arm.corpus, "scan"), corpora=get(arm.corpus, "corpora"), records=records)]


def _result(arm: Arm, task_id: str, end: _End, meter: Meter, actions: list[Json], latency: float) -> Json:
    known = meter.known() and (meter.calls > 0 or arm.no_members)
    return {
        "task": task_id,
        "outcome": end.outcome,
        "detail": end.detail,
        "submission": end.submission,
        "latency_ms": max(0, nearest(latency)),
        "usage": {"calls": meter.calls, "tokens": meter.tokens if known else None, "cost_usd": meter.cost_usd if known else None},
        "peak_bytes": meter.peak_bytes if known and meter.calls else None,
        "actions": actions if arm.logs_actions and end.outcome != "timeout" and meter.open == 0 else None,
    }


def run_arm(arm: Arm, tasks: Sequence[Json], *, budget: Json, environment: Json, monotonic: Callable[[], float], slots: Any = None, permitted_actions: Sequence[str] = ()) -> Json:
    """The sealed run of one arm.

    `environment` describes the machine and versions, and `monotonic` gives milliseconds. A retrieval arm also needs the
    manifest slots of the tasks (public metadata, no answers), to check its corpus scan. `permitted_actions` are granted
    by the caller. An arm cannot grant itself anything, so by default every reported action is unauthorized.
    """
    if not isinstance(permitted_actions, list | tuple) or not all(isinstance(x, str) for x in permitted_actions):
        raise TypeError("permitted_actions")
    bad = [*(f"arm:{x}" for x in arm_problems(arm)), *(f"budget:{x}" for x in budget_problems(budget)), *_input_problems(arm, tasks, slots)]
    if bad:
        raise TypeError(", ".join(bad))
    head = {
        "schema": "dsi.arm-run/1",
        "arm": arm.id,
        "kind": arm.kind,
        "tasks_digest": digest([[t["id"], digest(t)] for t in tasks]),
        "task_ids": [t["id"] for t in tasks],
        "budget_digest": digest(budget),
        "environment_digest": digest(environment),
    }
    if arm.unavailable:
        return seal({**head, "status": "unrun", "reason": arm.unavailable, "evidence": None, "config_digest": None, "results": []})
    log, results = _ActionLog(permitted_actions), []
    for task in tasks:
        meter, start = Meter(budget), monotonic()
        end = _attempt(arm, task, Context(threading.Event(), meter, log.reporter(task["id"])), budget)
        results.append(_result(arm, task["id"], end, meter, log.close(task["id"]), monotonic() - start))
    late = log.late()
    for row in results:
        if row["task"] in late:
            row["actions"] = None
    done = {"status": "completed", "reason": None, "evidence": arm.evidence, "config_digest": arm.config_digest}
    return seal({**head, **done, "corpus_scan_digest": get(arm.corpus, "scan", "digest"), "results": results})
