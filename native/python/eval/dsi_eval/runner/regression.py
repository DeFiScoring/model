"""One repeatable check of everything that runs without a model, compared with a recorded baseline.

    python3 -m dsi_eval.runner.regression            compare; exit 1 unless nothing got worse
    python3 -m dsi_eval.runner.regression --record   print a new baseline for review

A changed criterion is reported as a change, not as a regression: whoever edits a baseline or a criterion has to say so
in the review.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, loads, order, pretty, same, seal
from ..core.errors import ROOT
from ..protocol.stages import criteria_digest
from ..protocol.suite import development_records, suite
from ..protocol.values import get
from ..protocol.zones import UNCONNECTED, Reader, exposure_report
from .answers import load
from .cli import arms_report
from .role_suite import BENCHMARKS, main_suite, role_suite

Json = dict[str, Any]
SCHEMA = "dsi.regression-snapshot/1"
BASELINE = ROOT / "evaluation" / "runner" / "regression-baseline.v1.json"
#: Criteria whose text was rewritten for the port, from the digest in the baseline to the reviewed new one. The solver got
#: names and types; a test shows that its answers did not change. Any other digest is a changed criterion.
RENEWED: Mapping[str, tuple[str, str]] = MappingProxyType(
    {"solver": ("e2f68f95dd16f998d368ee2a7e83e78855af3512fb5c5f696e703a84d0349e21", "3421215012646e56c0f5b017dbe47c47b8a5a72c91385732349a4ed5d104cf1d")}
)
_UNREAD = "exposure:reader_unavailable:"


def baseline() -> Json:
    found: Json = loads(BASELINE.read_bytes())
    return found


def _worktree_files() -> list[Json]:
    """Every file that Git knows or would add. One that is not text counts as empty, but stays in the list."""
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "-co", "--exclude-standard"], capture_output=True, check=True, timeout=60).stdout
    files = []
    for path in filter(None, listed.decode("utf-8", "replace").split("\0")):
        try:
            text = (ROOT / path).read_text("utf-8", errors="replace")
        except OSError:
            text = ""
        files.append({"path": path, "text": text})
    return files


def snapshot(*, readers: Mapping[str, Reader | None] = UNCONNECTED, per_family: int = 25) -> Json:
    """`readers` are the path rules of the runtime, see `protocol.zones`. One that is not connected is reported as such."""
    answers = load("adjudicate")
    cases = main_suite()
    exposure = exposure_report(revision="worktree", files=_worktree_files(), cases=development_records(), answers=cases.answers, readers=readers)
    third = answers.adjudicate(per_family=per_family)
    arms = arms_report(cases)
    tool = next(a for a in arms["report"]["arms"] if a["arm"] == "tool")
    measured = next(m for m in arms["measures"] if m["arm"] == "tool")
    problems = [f"exposure:{p}" for p in exposure["problems"]]
    problems += [f"disputed_answer:{x}" for x in third["disputed"]] + [f"disputed_family:{x}" for x in third["disputed_families"]]
    problems += [f"repair_not_executed:{x}" for x in third.get("not_executed", ())]
    return {
        "schema": SCHEMA,
        "criteria": {
            "stages": criteria_digest(),
            "roles": digest(BENCHMARKS),
            "suite": digest(suite().manifest["slots"]),
            "role_suite": digest(role_suite().slots),
            "solver": answers.solver_digest(),
        },
        "problems": sorted(problems, key=order),
        "tool_arm": {
            "passed": tool["results"]["overall"]["passed"],
            "of": tool["results"]["overall"]["eligible"],
            "exact_numbers": measured["numbers"]["exact"],
            "wrong_citations": measured["citations"]["wrong"],
            "answered_without_basis": measured["abstention"]["answered_without_basis"],
        },
        "unrun": sorted((a["arm"] for a in arms["report"]["arms"] if a["status"] == "unrun"), key=order),
    }


def _worse(before: Json, now: Json) -> list[str]:
    found = [k for k in ("passed", "exact_numbers") if now[k] < before[k]]
    found += [k for k in ("wrong_citations", "answered_without_basis") if now[k] > before[k]]
    return [f"tool_arm:{k}:{before[k]}->{now[k]}" for k in found]


def regressions(before: Any, now: Any) -> Json:
    """Status: regressed, incomplete (something could not be checked), criteria_changed, no_regression or not_comparable."""
    report: Json = {"schema": "dsi.regression-report/1", "regressions": [], "resolved": [], "criteria_changed": [], "differs": []}
    if get(before, "schema") != SCHEMA or get(now, "schema") != SCHEMA:
        return seal({**report, "status": "not_comparable"})
    fresh = [p for p in now["problems"] if p not in before["problems"]]
    unread = [p for p in fresh if p.startswith(_UNREAD) or p.startswith("repair_not_executed:")]
    bad = [p for p in fresh if p not in unread] + _worse(before["tool_arm"], now["tool_arm"])
    changed = {k: (before["criteria"].get(k), now["criteria"].get(k)) for k in {**before["criteria"], **now["criteria"]}}
    changed = {k: pair for k, pair in changed.items() if pair[0] != pair[1]}
    renewed = sorted((k for k, pair in changed.items() if RENEWED.get(k) == pair), key=order)
    criteria = sorted((k for k in changed if k not in renewed), key=order)
    # What was not looked at is not resolved: an unread reader may still have its old gap.
    unread_names = {p.removeprefix(_UNREAD) for p in unread}
    gone = [p for p in before["problems"] if p not in now["problems"]]
    report |= {
        "status": "regressed" if bad else "incomplete" if unread else "criteria_changed" if criteria else "no_regression",
        "regressions": bad,
        "resolved": [p for p in gone if p.rpartition(":")[2] not in unread_names],
        "criteria_changed": criteria,
        "differs": [k for k in ("tool_arm", "unrun") if not same(before[k], now[k])],
    }
    if renewed:
        report["criteria_renewed"] = renewed
    if unread:
        report["not_checked"] = unread
    return seal(report)


def main(argv: Sequence[str]) -> int:
    now = snapshot()
    if argv[:1] == ["--record"]:
        print(pretty(now), end="")
        return 0
    report = regressions(baseline(), now)
    print(pretty(report), end="")
    return 0 if report["status"] == "no_regression" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
