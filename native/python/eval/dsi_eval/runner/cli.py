"""Commands of the runner.

    python3 -m dsi_eval.runner floor | roles | arms | third | status [--open N,N|none]

floor   run the two floor baselines on the public suite and print aggregates. The arms that need a model are unrun.
roles   print the evidence gap of every specialist role.
arms    run arm A, a local tool process, on both public suites. The arms that need a model stay unrun. The tool was
        written for these public cases, so its rate says nothing about other tasks.
third   compare the third solutions with every expected answer.
status  print one line per stage, level, role and arm. --open 8,9 names the issues without verified acceptance; without
        it every one counts as open.
"""

from __future__ import annotations

import hashlib
import platform
import re
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from ..core.canonical import digest, pretty
from ..protocol.stages import STAGES
from ..protocol.suite import suite
from .answers import FOLDER, load
from .arms import Member, always_abstain, deterministic, empty_answer, unavailable
from .measures import measures
from .members import evidence_of, tool_process
from .report import comparison_report
from .role_suite import BENCHMARKS, CaseSet, assess_role, cases_of, main_suite, role_suite
from .roles import role_plan
from .run import Arm, Json, run_arm
from .score import score_run
from .workflows import stage_overview

BUDGET: Mapping[str, Any] = {"max_ms": 60_000, "max_output_bytes": 65_536, "max_calls": 8, "max_tokens": 32_000, "max_cost_usd": 0}
MODEL_ARMS = ("local-model", "retrieval", "specialists")
NO_MODEL = "no local model runtime is qualified or installed (issues 6 and 10)"
TOOL = FOLDER / "solver.py"


def environment() -> Json:
    return {"python": platform.python_version(), "platform": sys.platform, "arch": platform.machine()}


def monotonic_ms() -> float:
    return time.monotonic() * 1000


def _without_model() -> list[Arm]:
    return [unavailable(kind, kind, NO_MODEL) for kind in MODEL_ARMS]


def _run_all(arms: Sequence[Arm], cases: CaseSet) -> tuple[Json, list[Json]]:
    """The comparison of these arms on one set of cases under one budget, and the measures of each run."""
    scored, extra = [], []
    for arm in arms:
        run = run_arm(arm, cases.tasks, budget=dict(BUDGET), environment=environment(), monotonic=monotonic_ms)
        scored.append(score_run(run, slots=cases.slots, tasks=cases.tasks, answers=cases.answers))
        extra.append(measures(run, scored[-1], cases.answers))
    return comparison_report(scored, baseline="empty-answer", registered=digest(cases.slots)), extra


def floor_report() -> Json:
    return _run_all([empty_answer(), always_abstain(reason="evidence_stale"), *_without_model()], main_suite())[0]


def tool_member() -> Member:
    return tool_process(id="third-solver", command=["python3", "-I", str(TOOL)], source_digest=hashlib.sha256(TOOL.read_bytes()).hexdigest())


def arms_report(cases: CaseSet, *, member: Member | None = None) -> Json:
    """Arm A for real, and the other three as unrun, on one set of cases."""
    tool = member or tool_member()
    report, extra = _run_all([empty_answer(), deterministic("tool", tool, evidence_of(tool)), *_without_model()], cases)
    return {"report": report, "measures": extra}


def status_table(*, open_prerequisites: Sequence[int], now: str) -> list[Json]:
    """The levels of the tracker and of the website are separate scales with the same labels."""
    rows = stage_overview(open_prerequisites=open_prerequisites, now=now)

    def add(track: str, target: str, name: str, status: str, reasons: list[str]) -> None:
        rows.append({"track": track, "target": target, "name": name, "status": status, "reasons": reasons})

    for track, name in (("tracker-level", "DSI tracker scale"), ("website-level", "website contract scale")):
        for level in range(6):
            add(track, f"L{level}", name, "blocked", ["no_private_cases", "criteria_not_accepted"])
    for role in BENCHMARKS["roles"]:
        assessed, slots = assess_role(role), cases_of(role).slots
        add("role", role, f"{len(slots)} public cases in {len({s['family'] for s in slots})} families", assessed["status"], assessed["reasons"])
    for arm in MODEL_ARMS:
        add("capability", f"arm-{arm}", "comparison arm", "blocked", ["no_qualified_local_model"])
    return rows


def _table(rows: Sequence[Json]) -> str:
    names = list(rows[0])
    cells = [names, *([str(r[n]) for n in names] for r in rows)]
    widths = [max(len(row[i]) for row in cells) for i in range(len(names))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in cells)


def _third() -> int:
    report = load("adjudicate").adjudicate()
    print(pretty(report), end="")
    return 1 if report["disputed"] or report["disputed_families"] or report.get("not_executed") else 0


def _open_issues(args: Sequence[str]) -> list[int] | None:
    """None when the arguments are not usable."""
    if not args:
        return [i for s in STAGES["stages"] for i in s["prerequisites"]]
    if len(args) != 2 or args[0] != "--open" or not re.fullmatch(r"[0-9]+(?:,[0-9]+)*|none", args[1]):
        return None
    return [] if args[1] == "none" else [int(x) for x in args[1].split(",")]


def main(argv: Sequence[str]) -> int:
    command, args = (argv[0] if argv else None), argv[1:]
    if command == "status" and (issues := _open_issues(args)) is not None:
        rows = status_table(open_prerequisites=issues, now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
        print(_table([{**r, "reasons": " ".join(r["reasons"]).replace("prerequisite_open:", "#")} for r in rows]))
        return 0
    if command == "floor":
        print(pretty(floor_report()), end="")
    elif command == "roles":
        shown = ("role", "cases", "families", "families_needed", "evidence_gap")
        print(_table([{k: r[k] for k in shown} for r in role_plan(suite().manifest["slots"])]))
    elif command == "arms":
        print(pretty({"suite": arms_report(main_suite()), "roles": arms_report(role_suite())}), end="")
    elif command == "third":
        return _third()
    else:
        print("usage: floor | roles | arms | third | status [--open N,N|none]", file=sys.stderr)
        return 2
    return 0
