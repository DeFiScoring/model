"""The performance figures that #4, #25, #26, #28 and #33 ask for, at a fixed size and at twice that size, on generated input.

    python3 -m dsi_eval.runner.performance [REPEATS]

`reference_ms` is the time of a fixed amount of hashing in the same process. Compare two machines or two versions by the
ratio to it, not by milliseconds. The figures of the JavaScript evaluator are of another runtime and not comparable.
"""

from __future__ import annotations

import hashlib
import math
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from ..core.canonical import digest, pretty, seal
from ..finance.walk_forward import walk_forward
from ..learning.experiment import GUARDED_KINDS, choose, option_result
from ..learning.options import OPTIONS
from ..learning.rights import trace
from ..monitoring.detection import compare_detection
from ..monitoring.timeline import incidents
from ..protocol.split import assign_splits
from .arms import empty_answer
from .cli import BUDGET, environment, monotonic_ms
from .figures import nearest
from .role_suite import main_suite
from .run import run_arm
from .score import score_run

Json = dict[str, Any]
RULE: Mapping[str, Any] = {
    "id": "r",
    "tenant": "t",
    "subject": "s",
    "direction": "above",
    "trigger": "80",
    "clear": "75",
    "grace_s": 600,
    "dwell": {"breach": {"ticks": 1, "secs": 0}, "clear": {"ticks": 1, "secs": 0}},
}


@dataclass(frozen=True)
class Job:
    """`go` is timed. `says` gives the result of the work, so that a fast wrong answer is seen. `per` divides the time."""

    go: Callable[[], Any]
    says: Callable[[Any], Json]
    per: float = 1


def _day(d: int) -> str:
    return (datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _minute(m: int) -> str:
    return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _words(name: str) -> str:
    return " ".join(hashlib.sha256(f"{name}:{i}".encode()).hexdigest()[:7] for i in range(14))


def _split(n: int) -> Job:
    """#4: assign n case records to splits, with the contamination scan of the result. Per thousand records."""
    cases: list[Json] = [
        {
            "id": f"c{i}",
            "split": "development",
            "family": f"f{i}",
            "root_cause": f"r{i}",
            "lineage": f"l{i}",
            "as_of": "2026-05-01T00:00:00Z" if i % 2 else "2026-01-01T00:00:00Z",
            "text": _words(f"c{i}"),
            "code": [],
        }
        for i in range(n)
    ]
    return Job(lambda: assign_splits(cases, cutoff="2026-03-01T00:00:00Z"), lambda r: {"clean": r["scan"]["clean"]}, n / 1000)


def _fold(n: int) -> Job:
    """#25: a walk-forward study of n entities over 20 dates. Per fold."""
    names, dates = [f"e{i}" for i in range(n)], [_day(10 * i) for i in range(20)]
    member = {"eligible_from": _day(0), "listing_known_at": _day(0), "delisted_at": None, "delisting_known_at": None}
    rows = [
        {
            "entity": entity,
            "as_of": as_of,
            "features_known_at": as_of,
            "label_known_at": _day(10 * i + 5),
            "label": 0 if (i + j) % 3 else 1,
            "features": {"x": j},
        }
        for i, as_of in enumerate(dates)
        for j, entity in enumerate(names)
    ]
    plan = {
        "dates": dates,
        "features": ["x"],
        "evaluated_at": _day(400),
        "label_horizon_s": 432_000,
        "test_starts": [_day(100), _day(150)],
        "test_length_s": 50 * 86_400,
        "embargo_s": 0,
    }
    cohort = {"members": [{"entity": entity, **member} for entity in names]}
    return Job(lambda: walk_forward(rows=rows, cohort=cohort, plan=plan, predictors={"incumbent": lambda _train, _row: "0.3"}, min_events=2), lambda r: {"status": r["status"]}, 2)


def _detection(n: int) -> Job:
    """#26: delay and duplicates of a check every 30 minutes against one every minute, over n minutes."""
    path = [{"at": _minute(i), "value": "85" if i % 97 < 20 else "70", "status": "observed"} for i in range(n)]
    arms = {"every_minute": [p["at"] for p in path], "every_30": [p["at"] for p in path[::30]]}
    shown = ("median_delay_s", "duplicates", "missed", "incidents")
    return Job(lambda: compare_detection(RULE, path, arms), lambda r: {k: r["arms"]["every_30"][k] for k in shown})


def _history(n: int) -> Job:
    """#26: the incident history of n readings, each of which arrives on its own."""
    readings = [{"at": _minute(i), "known_at": _minute(i), "revision": 0, "value": "85" if i % 7 < 3 else "70", "status": "observed"} for i in range(n)]
    return Job(lambda: incidents(RULE, readings), lambda r: {"incidents": len(r)})


def _run(k: int) -> Job:
    """#28: run and score the 100 public cases k times with the empty answer, so that only the harness is measured. Per case."""
    public = main_suite()
    slots, tasks, answers = [], [], []
    for i in range(k):
        for slot, task, answer in zip(public.slots, public.tasks, public.answers, strict=True):
            name = {"id": f"{task['id']}-{i}"}
            tasks.append({**task, **name})
            answers.append({**answer, **name})
            slots.append({**slot, **name, "task_digest": digest(tasks[-1]), "answer_digest": digest(answers[-1])})

    def go() -> Json:
        run = run_arm(empty_answer(), tasks, budget=dict(BUDGET), environment=environment(), monotonic=monotonic_ms)
        return score_run(run, slots=slots, tasks=tasks, answers=answers)

    return Job(go, lambda r: {"cases": len(r["rows"])}, len(tasks))


def _option(option: str, difference: float, families: int, half: float = 0.02) -> Json:
    """The result of one option with invented numbers."""
    accuracy = {"difference": difference, "ci95": [difference - half, difference + half], "families": families}
    return option_result(
        option=option,
        gap="example",
        evidence="synthetic",
        comparison={"baseline": "control", "accuracy": accuracy},
        by_kind={k: {"lost": 0} for k in GUARDED_KINDS},
        mandatory_lost=0,
        min_effect=0.05,
    )


def _decision(n: int) -> Job:
    """#33: trace n records of one ancestry and choose among all options."""
    right = {"purpose": "retrieve", "granted": True, "reference": "x", "expires_at": "2027-01-01T00:00:00Z"}
    fixed: Json = {
        "origin": "synthetic",
        "split": "development",
        "author": "writer",
        "admitted_by": "reviewer",
        "admission": "admitted",
        "classification": "synthetic",
        "licence": "own-work",
        "consent": "not_required",
        "revoked_at": None,
        "rights": [right],
    }
    records: list[Json] = [{"id": f"r{i}", **fixed, "content_digest": digest(i), "parents": [f"r{i - 1}"] if i else []} for i in range(n)]
    few = [r["id"] for r in records[:50]]

    def go() -> Json:
        usable = trace(records, few, purpose="retrieve", now="2026-06-01T00:00:00Z")["usable"]
        return {"usable": len(usable), "choice": choose([_option(o, 0.01, 80) for o in OPTIONS])["winner"]}

    return Job(go, lambda r: dict(r))


def budget_sensitivity() -> list[Json]:
    """#33: how the verdict on one option moves with the number of families that the budget pays for. Invented numbers."""

    def verdicts(difference: float) -> Json:
        return {str(n): _option("retrieval", difference, n, 0.45 / math.sqrt(n))["verdict"] for n in (20, 40, 80, 160)}

    return [{"what": what, "verdicts": verdicts(difference)} for difference, what in ((0.1, "a gain of 10 points"), (0.0, "no gain"))]


#: issue, measure, job and fixed size.
SIZES: tuple[tuple[int, str, Callable[[int], Job], int], ...] = (
    (4, "split_ms_per_1000_records", _split, 250),
    (25, "walk_forward_ms_per_fold", _fold, 40),
    (26, "detection_ms", _detection, 1000),
    (26, "incident_history_ms", _history, 200),
    (28, "run_and_score_ms_per_case", _run, 1),
    (33, "decision_ms", _decision, 1000),
)


def _r3(x: float) -> float:
    return nearest(x * 1000) / 1000


def _measure(make: Callable[[int], Job], size: int, repeats: int) -> Json:
    job, times, out = make(size), [], None
    for _ in range(repeats):
        start = time.perf_counter()
        out = job.go()
        times.append((time.perf_counter() - start) * 1000 / job.per)
    return {"size": size, "median": _r3(median(times)), "min": _r3(min(times)), "max": _r3(max(times)), "result": job.says(out)}


def _reference_ms() -> float:
    block, start = bytes([7]) * (1 << 20), time.perf_counter()
    for _ in range(32):
        hashlib.sha256(block).digest()
    return _r3((time.perf_counter() - start) * 1000)


def performance_report(*, repeats: int = 3, scale: float = 1) -> Json:
    if not isinstance(repeats, int) or isinstance(repeats, bool) or repeats < 1:
        raise TypeError("repeats")
    reference_ms, rows = _reference_ms(), []
    for issue, measure, make, size in SIZES:
        fixed, doubled = (_measure(make, max(1, nearest(n * scale)), repeats) for n in (size, 2 * size))
        rows.append({"issue": issue, "measure": measure, "fixed": fixed, "doubled": doubled, "growth": _r3(doubled["median"] / max(fixed["median"], 0.001))})
    return seal(
        {
            "schema": "dsi.performance-report/1",
            "repeats": repeats,
            "environment": environment(),
            "reference_ms": reference_ms,
            "rows": rows,
            "budget_sensitivity": budget_sensitivity(),
        }
    )


if __name__ == "__main__":
    print(pretty(performance_report(repeats=int(sys.argv[1]) if len(sys.argv) > 1 else 3)), end="")
