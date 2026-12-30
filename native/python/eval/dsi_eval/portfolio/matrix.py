"""What is known today about each capability. A row without a measurement says what stands in its way."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import digest, loads, seal, sealed
from ..protocol.suite import suite
from ..protocol.values import among, in_order
from ..runner.role_suite import CaseSet, main_suite, role_suite
from .capabilities import load
from .lineage import VERDICT

Json = dict[str, Any]
#: Schema of the sealed result that can speak for a capability, by the way it is judged.
RESULTS = {"observations": VERDICT, "forecast": "dsi.portfolio-forecast/1", "engine": "dsi.engine-check/1"}
UNRUN = {
    "observations": ("no_approved_model", "no_fresh_cases", "criteria_not_accepted_by_owner", "no_second_evaluator"),
    "forecast": ("no_admitted_history", "no_approved_training"),
    "engine": ("no_engine_given",),
}


def current_sets() -> dict[str, str]:
    """The digests of the public case sets in this checkout: tasks, answers and their places."""
    main, roles = main_suite(), role_suite()

    def of(cases: CaseSet, start: int, end: int) -> str:
        return digest([cases.slots[start:end], cases.tasks[start:end], cases.answers[start:end]])

    return {"development-100": of(main, 0, 100), "roles-56": of(roles, 0, 56), "roles-32-later": of(roles, 56, 88)}


def ledger() -> Json:
    found: Json = loads(Path(__file__).with_name("case-sets.v1.json").read_bytes())
    return found


def _public_cases(kinds: Sequence[str]) -> int:
    return sum(among(s["kind"], kinds) for s in suite().manifest["slots"])


def _state(capability: Json, result: Any) -> Json:
    if not sealed(result) or result.get("schema") != RESULTS[capability["judged_by"]] or (capability["judged_by"] == "observations" and result["capability"] != capability["id"]):
        return {"status": "unrun", "verdict": "defer", "reasons": list(UNRUN[capability["judged_by"]])}
    if capability["judged_by"] == "observations":
        arms = {a["arm"]: a["verdict"] for a in result["arms"]}
        best = next((v for v in ("go", "defer", "stop") if v in arms.values()), "defer")
        return {
            "status": result["status"],
            "verdict": best,
            "reasons": in_order({m.split(":")[0] for a in result["arms"] for m in (*a["against"], *a["missing"])}) or result["reasons"],
        }
    if capability["judged_by"] == "engine":
        return {"status": result["status"], "verdict": result["verdict"], "reasons": [f"no_agreement:{f}" for f in result["without_agreement"]]}
    return {"status": "judged", "verdict": result["verdict"], "reasons": [result["reason"]]}


def matrix(results: Mapping[str, Any] | None = None) -> Json:
    """`results` maps a capability to its sealed result. Nothing in this table is a qualification."""
    given = results or {}
    rows = [
        {
            "capability": c["id"],
            "judged_by": c["judged_by"],
            "issues": c["issues"],
            "public_cases": _public_cases(c["kinds"]),
            "fresh_cases": 0,
            **_state(c, given.get(c["id"])),
            "qualified": False,
        }
        for c in load()["capabilities"]
    ]
    return seal({"schema": "dsi.portfolio-matrix/1", "criteria": load()["status"], "rows": rows})
