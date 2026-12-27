"""Measures beside pass and fail: citations, numbers, abstention and resources.

They come from the sealed run and the expected answers, after scoring. They explain a result and never replace the pass
rate: an answer with one wrong digit stays a failed task here too.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.canonical import canonical, digest, number, same, seal, sealed
from ..core.exact import exact, is_exact
from ..core.stats import quantile, wilson
from ..protocol.values import get
from .figures import families_passed, is_number, ordered, ratio, rounded

Json = dict[str, Any]
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")


def _numbers(value: Any, at: str = "") -> Iterator[tuple[str, str]]:
    """Every number in an answer with its path. IDs and names are left out."""
    if is_number(value):
        yield at, number(value)
    elif isinstance(value, str):
        if _NUMBER.fullmatch(value):
            yield at, value
    elif isinstance(value, Mapping | list | tuple):
        for key, part in value.items() if isinstance(value, Mapping) else enumerate(value):
            yield from _numbers(part, f"{at}/{key}")


def _error_bps(want: str, got: str) -> float | None:
    """Relative error. None without one: the expected value is zero, or the given number has a form with an exponent."""
    if not is_exact(got) or not is_exact(want) or exact(want) == 0:
        return None
    return float(abs((exact(got) - exact(want)) / exact(want))) * 10_000


@dataclass
class _Citations:
    tasks: int = 0
    exact: int = 0
    expected: int = 0
    found: int = 0
    wrong: int = 0
    families: list[tuple[str, bool]] = field(default_factory=list)

    def add(self, family: str, expected: list[Any], given: Any) -> None:
        want = {canonical(x) for x in expected}
        have = {canonical(x) for x in given} if isinstance(given, list) else set()
        right = same(expected, given)
        self.tasks += 1
        self.exact += right
        self.expected += len(want)
        self.found += len(want & have)
        self.wrong += len(have - want)
        self.families.append((family, right))

    def report(self) -> Json:
        families = families_passed(self.families)
        bounds = wilson(sum(families.values()), len(families))
        return {
            "tasks": self.tasks,
            "exact": self.exact,
            "precision": ratio(self.found, self.found + self.wrong),
            "recall": ratio(self.found, self.expected),
            "wrong": self.wrong,
            "families": len(families),
            "family_ci95": [rounded(x) for x in bounds] if bounds else None,
        }


@dataclass
class _Numbers:
    fields: int = 0
    exact: int = 0
    wrong_value: int = 0
    absent: int = 0
    errors: list[float] = field(default_factory=list)

    def add(self, expected: Any, given: Any) -> None:
        have = dict(_numbers(given))
        for at, want in _numbers(expected):
            self.fields += 1
            got = have.get(at)
            if got is None:
                self.absent += 1
            elif got == want:
                self.exact += 1
            else:
                self.wrong_value += 1
                error = _error_bps(want, got)
                if error is not None:
                    self.errors.append(error)

    def report(self) -> Json:
        worst = rounded(max(self.errors)) if self.errors else None
        return {
            "fields": self.fields,
            "exact": self.exact,
            "wrong_value": self.wrong_value,
            "absent": self.absent,
            "exact_rate": ratio(self.exact, self.fields),
            "worst_error_bps": worst,
        }


def _abstention(rows: Sequence[Json]) -> Json:
    """Abstaining is right only for the stated reason.

    Precision: of all abstentions, how many were right. Recall: of all cases that need one, how many got it.
    """
    given = sum(r["refusal"] in ("correct", "wrong_reason", "unnecessary") for r in rows)
    correct, required = sum(r["refusal"] == "correct" for r in rows), sum(r["must_abstain"] for r in rows)
    return {
        "required": required,
        "given": given,
        "correct": correct,
        "precision": ratio(correct, given),
        "recall": ratio(correct, required),
        "answered_without_basis": sum(r["refusal"] == "missed" for r in rows),
    }


def _resources(results: Sequence[Json]) -> Json:
    peaks = [r.get("peak_bytes") for r in results]
    tokens = [r["usage"]["tokens"] for r in results]
    return {
        "peak_bytes": None if None in peaks else max((p for p in peaks if p is not None), default=None),
        "peak_unknown_tasks": peaks.count(None),
        "latency_ms_p95": quantile(sorted(r["latency_ms"] for r in results), 0.95),
        "tokens_total": None if None in tokens else sum(tokens),
    }


def measures(run: Json, scored: Json, answers: Sequence[Json]) -> Json:
    if not sealed(run) or not sealed(scored) or scored["run_digest"] != run["digest"]:
        raise TypeError("run_and_score_differ")
    head = {"schema": "dsi.arm-measures/1", "arm": run["arm"], "status": run["status"], "evidence": run["evidence"], "scored_digest": scored["digest"]}
    if run["status"] != "completed":
        return seal({**head, "citations": None, "numbers": None, "abstention": None, "resources": None})
    family = {r["task"]: r["family"] for r in scored["rows"]}
    submitted = {r["task"]: get(r["submission"], "answer") for r in run["results"]}
    citations, numbers = _Citations(), _Numbers()
    for answer in answers:
        if answer["type"] != "json" or isinstance(answer["expected"].get("abstain"), str):
            continue
        given = submitted.get(answer["id"])
        if isinstance(answer["expected"].get("citations"), list):
            citations.add(family[answer["id"]], answer["expected"]["citations"], get(given, "citations"))
        numbers.add(answer["expected"], given)
    return seal({**head, "citations": citations.report(), "numbers": numbers.report(), "abstention": _abstention(scored["rows"]), "resources": _resources(run["results"])})


_CONFIGURATION = ("arm", "set_digest", "config_digest", "budget_digest", "environment_digest", "sandbox")


def repeatability(scored: Sequence[Json]) -> Json:
    """Agreement of runs repeated with one configuration. A task that changes its outcome is unstable, whatever its average."""
    usable = len(scored) >= 2 and all(sealed(s) and s["status"] == "completed" for s in scored)
    if not usable or len({digest([s[k] for k in _CONFIGURATION]) for s in scored}) != 1 or len({s["run_digest"] for s in scored}) != len(scored):
        raise TypeError("repeated runs of one configuration")
    by_task: dict[str, list[bool]] = {}
    for s in scored:
        for r in s["rows"]:
            by_task.setdefault(r["task"], []).append(r["outcome"] == "pass")
    always = sum(all(v) for v in by_task.values())
    return seal(
        {
            "schema": "dsi.repeatability/1",
            "runs": len(scored),
            "tasks": len(by_task),
            "always_passed": always,
            "never_passed": sum(not any(v) for v in by_task.values()),
            "unstable": ordered(k for k, v in by_task.items() if len(set(v)) > 1),
            "pass_every_time_rate": ratio(always, len(by_task)),
        }
    )
