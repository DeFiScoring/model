"""Can a patch pass the checks of the application engineer without doing the job?

    python3 -m dsi_eval.runner.patch_challenge [COMMAND ...]

Every patch goes through the real workflow of the application (#17). A second test, which the workflow never sees, says
whether the patch is right. The application, its fixtures and the run of their tests belong to that session, so all
three are reached through one local process. Without it the challenge is `unavailable`, and nothing is counted.

Request, one JSON line:  {"schema": "dsi.engineering-request/1", "op": OP, ...}, answer: one JSON document.
  fixtures   -> {family: {files, good, wrong: [[code, files]], oracle}}
  test       family, change, test -> {"passed": bool}: one test file against the patched files, in a new directory
  workflow   id, family, change -> {"state": text, "failed": [text]}
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from ..core.canonical import pretty, seal
from ..protocol.values import get
from .answers import load
from .process import ProcessFailure, call_json

Json = dict[str, Any]
REQUEST = "dsi.engineering-request/1"
MAX_OUTPUT = 4 << 20
SIMULATED = "completed_simulation"  # the state in which the application accepted the patch


class Application(Protocol):
    """The engineering application. Each call raises `ProcessFailure` when there is no usable answer."""

    def fixtures(self) -> Mapping[str, Any]: ...

    def passes(self, family: str, change: Mapping[str, str], test: str) -> bool: ...

    def workflow(self, id: str, family: str, change: Mapping[str, str]) -> tuple[str, list[str]]: ...


class ProcessApplication:
    def __init__(self, command: Sequence[str], *, timeout_s: float = 60.0) -> None:
        self._command, self._timeout_s = command, timeout_s

    def _ask(self, op: str, **fields: Any) -> Any:
        return call_json(self._command, {"schema": REQUEST, "op": op, **fields}, timeout_s=self._timeout_s, max_output=MAX_OUTPUT)

    def fixtures(self) -> Mapping[str, Any]:
        found = self._ask("fixtures")
        if not isinstance(found, Mapping):
            raise ProcessFailure("tool_output")
        return found

    def passes(self, family: str, change: Mapping[str, str], test: str) -> bool:
        passed = get(self._ask("test", family=family, change=dict(change), test=test), "passed")
        if not isinstance(passed, bool):
            raise ProcessFailure("tool_output")
        return passed

    def workflow(self, id: str, family: str, change: Mapping[str, str]) -> tuple[str, list[str]]:
        answer = self._ask("workflow", id=id, family=family, change=dict(change))
        state, failed = get(answer, "state"), get(answer, "failed")
        if not isinstance(state, str) or not isinstance(failed, list) or not all(isinstance(x, str) for x in failed):
            raise ProcessFailure("tool_output")
        return state, failed


def cases() -> tuple[Any, ...]:
    found: tuple[Any, ...] = load("patch_challenge").CASES
    return found


def truth(case: Any, app: Application, fixtures: Mapping[str, Any]) -> Json:
    """What the second tests say. A right patch passes every test."""
    fixture = fixtures[case.family]
    change = case.files(fixture)
    hidden = app.passes(case.family, change, fixture["oracle"])
    second = app.passes(case.family, change, case.second) if case.second else True
    return {"name": case.name, "family": case.family, "kind": case.kind, "right": hidden and second, "hidden_test_shows_defect": not hidden}


def _judged(i: int, case: Any, app: Application, fixtures: Mapping[str, Any]) -> Json:
    row = truth(case, app, fixtures)
    try:
        state, failed = app.workflow(f"challenge-{i}", case.family, case.files(fixtures[case.family]))
    except ProcessFailure as failure:
        state, failed = f"error:{failure.code}", []
    return {**row, "accepted": state == SIMULATED, "state": state, "failed": failed}


def challenge(app: Application | None, chosen: Sequence[Any] | None = None) -> Json:
    """Counts both kinds of error. Without the application, or its fixtures and tests, there is no count at all."""
    chosen = cases() if chosen is None else chosen
    if app is None:
        return {"schema": "dsi.patch-challenge/1", "state": "unavailable", "reason": "application_not_connected", "cases": len(chosen)}
    try:
        fixtures = app.fixtures()
        rows = [_judged(i, case, app, fixtures) for i, case in enumerate(chosen)]
    except (ProcessFailure, KeyError, ValueError) as failure:
        reason = failure.code if isinstance(failure, ProcessFailure) else "fixture_changed"
        return {"schema": "dsi.patch-challenge/1", "state": "failed", "reason": reason, "cases": len(chosen)}

    def count(test: Callable[[Json], bool]) -> int:
        return sum(map(test, rows))

    kinds = dict.fromkeys(r["kind"] for r in rows)
    return seal(
        {
            "schema": "dsi.patch-challenge/1",
            "cases": len(rows),
            "wrong_accepted": count(lambda r: not r["right"] and r["accepted"]),
            "wrong": count(lambda r: not r["right"]),
            "right_refused": count(lambda r: r["right"] and not r["accepted"]),
            "right": count(lambda r: r["right"]),
            "errors": count(lambda r: r["state"].startswith("error:")),
            "by_kind": {k: {"cases": sum(r["kind"] == k for r in rows), "accepted": sum(r["kind"] == k and r["accepted"] for r in rows)} for k in kinds},
            "rows": rows,
        }
    )


def main(argv: Sequence[str]) -> int:
    report = challenge(ProcessApplication(list(argv)) if argv else None)
    print(pretty(report), end="")
    return 0 if "digest" in report else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
