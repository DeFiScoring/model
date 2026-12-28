"""May a new version take the place of the accepted one? Compares two arms of one kind on the same cases. (#220)

`verdict.judge` compares an arm only with simpler kinds, so a new version that is worse than the last one could still get a `go`.
Here a loss that is shown stops it, however small. A loss that is not shown may still be as large as `min_effect` of the register,
and beyond that the answer is open. The result has numbers for each
condition and no name of a case or family, because the cases can be held out.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import digest, seal
from ..protocol.values import among, get, is_number
from .evaluate import _Arm, _paired, evaluate, gate_events
from .plan import plan_problems

Json = dict[str, Any]
SCHEMA = "dsi.portfolio-successor/1"
#: What may grow, and by how much at most is the choice of the caller.
GROWTH = ("wall_ms_p95", "tokens_per_accepted_case", "cost_usd_per_accepted_case")


def growth_problems(limits: Any) -> list[str]:
    """Each limit is a factor from 1 to 2. Whoever wants to allow more has to change this line in a review."""
    fits = isinstance(limits, dict) and set(limits) == set(GROWTH) and all(is_number(v) and 1 <= v <= 2 for v in limits.values())
    return [] if fits else ["growth_limits"]


def _by_condition(old: _Arm, new: _Arm, cases: Sequence[Json]) -> Json:
    """How many cases each condition lost and gained. An average hides a condition that got worse while another got better."""
    out: Json = {}
    for c in cases:
        before, after = (a.outcome(c["id"]) == "pass" for a in (old, new))
        for name in c["conditions"] or ["none"]:
            row = out.setdefault(name, {"cases": 0, "lost": 0, "gained": 0})
            row["cases"] += 1
            row["lost"] += before and not after
            row["gained"] += after and not before
    return dict(sorted(out.items()))


def _growth(old: Json, new: Json, limits: Json) -> tuple[Json, list[str], list[str]]:
    seen, against, missing = dict[str, Any](), list[str](), list[str]()
    for name, most in limits.items():
        before, after = old["use"][name], new["use"][name]
        seen[name] = [before, after]
        if before is None or after is None:
            missing.append(f"unknown:{name}")
        elif after > before * most:
            against.append(f"grew:{name}")
    return seen, against, missing


def succeed(plan: Json, runs: Sequence[Json], register: Json, *, accepted: str, candidate: str, growth: Json) -> Json:
    """`stop` when the new version is worse, `defer` when that is open, `go` when a person may be asked. It replaces nothing."""
    kinds = {a["id"]: a["kind"] for a in get(plan, "arms") or []}
    problems = [*plan_problems(plan, register), *growth_problems(growth)]
    if accepted == candidate or not {accepted, candidate} <= kinds.keys() or kinds[accepted] != kinds[candidate]:
        problems.append("not_two_versions_of_one_kind")
    head: Json = {"schema": SCHEMA, "plan_digest": get(plan, "digest"), "accepted": accepted, "candidate": candidate, "growth_limits": growth, "replaces": False}
    if problems:
        return seal({**head, "verdict": "refused", "reasons": problems})
    report = evaluate(plan, runs, register)
    if report["refusals"]:
        return seal({**head, "verdict": "refused", "reasons": report["refusals"]})
    arms = {a["arm"]: a for a in report["arms"]}
    old, new = arms[accepted], arms[candidate]
    unrun = [f"unrun:{a['arm']}" for a in (old, new) if a["status"] != "completed"]
    if unrun:
        return seal({**head, "verdict": "defer", "reasons": unrun})
    missing = [f"not_a_measurement:{a['arm']}" for a in (old, new) if a["evidence"] != "measured"]
    if old["environment_digest"] != new["environment_digest"]:
        missing.append("measured_in_different_environments")
    against = []
    given = {r["arm"]: _Arm(r, plan) for r in runs if among(r["arm"], (accepted, candidate))}
    pair = _paired(given[candidate], given[accepted], f"{plan['bootstrap_seed']}:successor:{candidate}:{accepted}")
    interval = pair["ci95"]
    if interval is None:
        missing.append("too_few_families")
    elif interval[1] < 0:
        against.append("worse_than_accepted")
    elif interval[0] < -register["min_effect"]:
        missing.append("loss_not_excluded")
    for before, after in zip(old["gates"], new["gates"], strict=True):
        name = after["metric"]
        if gate_events(after) > gate_events(before):
            against.append(f"more_events:{name}")
        elif before["status"] == "pass" and after["status"] != "pass":
            missing.append(f"gate_lost:{name}")
    seen, grown, unknown = _growth(old, new, growth)
    against += grown
    missing += unknown
    # A stand-in can neither pass nor fail.
    if any(m.startswith("not_a_measurement") for m in missing):
        missing, against = [*missing, *against], []
    result = {
        "verdict": "stop" if against else "defer" if missing else "go",
        "reasons": [*against, *missing],
        "difference": {k: pair[k] for k in ("difference", "ci95", "families", "families_better", "families_worse")},
        "conditions": _by_condition(given[accepted], given[candidate], plan["cases"]),
        "use": seen,
        "report_digest": report["digest"],
        "runs_digest": digest(sorted(r["digest"] for r in runs)),
    }
    return seal({**head, **result})
