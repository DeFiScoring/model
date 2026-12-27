"""Compares the third solutions with the expected answers of the public suite, and with the reference of every
calculation family on new inputs.

Agreement makes a shared slip less likely. It is work of an AI session, so it does not change `adjudication` in the
manifest: that needs a person outside the work.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from ...core.canonical import canonical, digest, loads, seal
from ...core.errors import ROOT
from ...core.prng import Rng
from ...protocol.exec import run_trusted_repair
from ...protocol.suite import families, suite
from ..process import run_process

Json = dict[str, Any]
SOLVER = Path(__file__).parent / "solver.py"
PATCHES = ROOT / "evaluation" / "runner" / "eval-answers" / "repairs.v1.json"
TIMEOUT_S = 120.0
MAX_OUTPUT = 1 << 28


def solver_digest() -> str:
    """SHA-256 of the solver's text, so that a changed solver is seen."""
    return hashlib.sha256(SOLVER.read_bytes()).hexdigest()


def third_patches() -> Json:
    patches: Json = loads(PATCHES.read_bytes())["patches"]
    return patches


def solve_all(tasks: Sequence[Mapping[str, Any]], solver: Path = SOLVER) -> list[Any]:
    """One process for all tasks. It raises `ProcessFailure` when the solver fails, and never fills a gap."""
    lines = "".join(json.dumps(t, separators=(",", ":")) + "\n" for t in tasks)
    out = run_process(["python3", "-I", str(solver)], lines.encode("ascii"), timeout_s=TIMEOUT_S, max_output=MAX_OUTPUT)
    answers = [loads(line) for line in out.splitlines()]
    if len(answers) != len(tasks):
        raise TypeError("solver_lines")
    return answers


def _agrees(expected: Any, given: Any) -> bool:
    want = {"abstain": expected["abstain"]} if isinstance(expected.get("abstain"), str) else {"answer": expected}
    return canonical(want) == canonical(given)


def _new_inputs(per_family: int, seed: str) -> list[Json]:
    known, rows = families(), []
    for category in ("quant", "chain", "protocol", "engineering"):
        for f in known[category]:
            for i in range(per_family):
                made = f.make(Rng(f"{seed}:{f.family}:{i}"), i % max(1, f.count))
                rows.append({"family": f.family, "input": made, "expected": f.reference(deepcopy(made))})
    return rows


def adjudicate(*, per_family: int = 100, seed: str = "adjudication/1", patches: Mapping[str, Any] | None = None) -> Json:
    """`disputed` names the cases on which the third solution differs.

    A patch that could not be run here, because Node is absent, is listed under `not_executed`. It is no agreement.
    """
    patches = third_patches() if patches is None else patches
    public = suite()
    tasks, answers = public.tasks["tasks"], public.answers["answers"]
    disputed: list[str] = []
    not_executed: list[str] = []
    repairs = 0
    for task, answer, given in zip(tasks, answers, solve_all(tasks), strict=True):
        if answer["type"] == "json":
            if not _agrees(answer["expected"], given):
                disputed.append(answer["id"])
            continue
        repairs += 1
        files = patches.get(answer["id"])
        if not files:
            disputed.append(answer["id"])
            continue
        spec = {"files": task["input"]["files"], **{k: answer[k] for k in ("imports", "f2p", "p2p")}}
        result = run_trusted_repair(spec, files)
        if result["status"] == "unavailable":
            not_executed.append(answer["id"])
        elif not result["resolved"]:
            disputed.append(answer["id"])
    rows = _new_inputs(per_family, seed)
    differ = [r["family"] for r, given in zip(rows, solve_all(rows), strict=True) if not _agrees(r["expected"], given)]
    report = {
        "schema": "dsi.third-solution/1",
        "solver_digest": solver_digest(),
        "patches_digest": digest(patches),
        "calculations": len(answers) - repairs,
        "repairs": repairs,
        "disputed": disputed,
        "new_inputs": len(rows),
        "disputed_families": list(dict.fromkeys(differ)),
        "human_adjudication": "pending",
    }
    return seal({**report, "not_executed": not_executed} if not_executed else report)
