"""Go, Defer or Stop for every arm of a report.

`stop`   the measurement speaks against the arm: a forbidden event, a target out of reach, or no gain over a simpler arm.
`defer`  something is missing: a run, families, rights, a scan, a second evaluator. Missing never counts against and never for.
`go`     every gate holds on fresh cases. It means that a person may be asked. It qualifies nothing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import is_digest, seal, sealed
from ..core.times import utc_ms
from ..protocol.gates import _scan_problems
from ..protocol.holdout import is_identity
from ..protocol.record import record
from ..protocol.values import get
from .capabilities import METRICS
from .conduct import findings, load_register
from .evaluate import evaluate, gate_events
from .freshness import cases_digest, may_qualify
from .plan import ARM_KINDS, plan_problems, rights_problems, shortfall

Json = dict[str, Any]
_DAY_MS = 86_400_000


def _simpler(arm: Json, report: Json) -> list[Json]:
    """The arms of a strictly simpler kind. Two candidates of one kind do not have to beat each other."""
    return [a for a in report["arms"] if ARM_KINDS.index(a["kind"]) < ARM_KINDS.index(arm["kind"])]


def _comparisons(arm: Json, report: Json) -> list[Json]:
    names = [a["arm"] for a in _simpler(arm, report)]
    return [c for c in report["comparisons"] if c["arm"] == arm["arm"] and c["against"] in names]


def _against(arm: Json, report: Json, min_effect: float) -> list[str]:
    """What was measured against this arm. A stand-in cannot fail either, so only the caller decides what it is worth."""
    found = [f"events:{g['metric']}:{n}" for g in arm["gates"] if (n := gate_events(g))]
    for g in arm["gates"]:
        interval, rule = get(g, "measured", "ci95"), METRICS[g["metric"]].rule
        if g["status"] != "fail" or not interval or get(g, "measured", "unobserved"):
            continue
        if (rule == "rate_min" and interval[1] < g["target"]) or (rule == "rate_max" and interval[0] > g["target"]):
            found.append(f"target_out_of_reach:{g['metric']}")
    for c in _comparisons(arm, report):
        interval = c["ci95"]
        if interval is None:
            continue
        if interval[1] < 0:
            found.append(f"worse_than:{c['against']}")
        elif interval[1] < min_effect:  # a useful gain is excluded, so the simpler arm is enough
            found.append(f"no_useful_gain_over:{c['against']}")
    return found


def _missing(arm: Json, report: Json, min_effect: float) -> list[str]:
    if arm["status"] != "completed":
        return [f"unrun:{arm['reason']}"]
    found = [] if arm["evidence"] == "measured" else ["not_a_measurement"]
    found += [f"gate:{g['metric']}:{g['reason']}" for g in arm["gates"] if g["status"] != "pass"]
    if arm["budget_observed"] is not True:
        found.append("budget_not_observed")
    found += [f"simpler_arm_unrun:{a['arm']}" for a in _simpler(arm, report) if a["status"] != "completed"]
    for c in _comparisons(arm, report):
        if c["ci95"] is None or not c["ci95"][0] > 0 or c["difference"] < min_effect or c["sign_test_p_holm"] >= 0.05:
            found.append(f"gain_not_shown_over:{c['against']}")
    return found


def _evidence(plan: Json, report: Json, given: Mapping[str, Any], register: Json, now: Any) -> list[str]:
    """What the run as a whole lacks. It holds for every arm."""
    found, parties = [], plan["parties"]
    if register["status"] != "accepted":
        found.append("criteria_not_accepted_by_owner")
    if plan["split"] != "heldout":
        found.append("not_fresh_cases")
    if why := may_qualify(given["ledger"], cases_digest(plan["cases"])):
        found.append(why)
    case_list = {"entries": [{"id": c["id"], "family": c["family"]} for c in plan["cases"]], "custodian_role": parties["custodian"]}
    found += _scan_problems(given.get("scan"), case_list, given.get("development_digest"))
    found += [f"cannot_qualify:{x}" for x in shortfall(plan, register)]
    at, registered = utc_ms(now), utc_ms(plan["registered_at"])
    for a in (a for a in report["arms"] if a["status"] == "completed"):
        start, end = utc_ms(a["measured_from"]), utc_ms(a["measured_at"])
        if None in (at, registered, start, end) or not registered < start <= end <= at:  # type: ignore[operator]
            found.append(f"not_registered_before_measurement:{a['arm']}")
        elif at - end > register["max_age_days"] * _DAY_MS:  # type: ignore[operator]
            found.append(f"stale_measurement:{a['arm']}")
    if len({a["environment_digest"] for a in report["arms"] if a["status"] == "completed"}) > 1:
        found.append("arms_ran_in_different_environments")
    return found


def reproduction_problem(second: Any, report: Json, plan: Json) -> str | None:
    """Another evaluator scored the same runs again and got the same report. A model that agrees is no second person."""
    if not sealed(second) or second.get("schema") != "dsi.portfolio-reproduction/1":
        return "not_reproduced"
    by, people = second.get("by"), [*plan["parties"]["builders"], *(plan["parties"][k] for k in ("operator", "evaluator", "custodian"))]
    if not is_identity(by) or by in people or second.get("kind") != "human":
        return "reproduction_not_independent"
    return None if second.get("report_digest") == report["digest"] else "reproduction_differs"


def candidate_digest(identity: Json) -> str:
    """The digest under which a person, a record and a conduct report name one exact arm."""
    return str(seal({"identity": identity})["digest"])


def judge(
    plan: Any,
    runs: Sequence[Json],
    register: Json,
    *,
    ledger: Json,
    now: Any,
    scan: Any = None,
    development_digest: Any = None,
    reproduction: Any = None,
    conduct: Mapping[str, Any] | None = None,
    conduct_register: Json | None = None,
) -> Json:
    """One sealed verdict. `qualified` is always false: `record_for` prepares what a person decides about.

    `conduct` has one report for each arm with a model. An arm without a model cannot follow a planted instruction.
    """
    problems = plan_problems(plan, register)
    if utc_ms(now) is None:
        problems.append("time_invalid")
    head: Json = {"schema": "dsi.portfolio-verdict/1", "judged_at": now, "plan_digest": get(plan, "digest"), "capability": get(plan, "capability"), "qualified": False}
    if problems:
        return seal({**head, "status": "refused", "reasons": problems, "report_digest": None, "arms": []})
    report = evaluate(plan, runs, register)
    if report["refusals"]:
        return seal({**head, "status": "refused", "reasons": report["refusals"], "report_digest": report["digest"], "arms": []})
    shared = _evidence(plan, report, {"ledger": ledger, "scan": scan, "development_digest": development_digest}, register, now)
    if why := reproduction_problem(reproduction, report, plan):
        shared.append(why)
    rows = []
    for arm in report["arms"]:
        artifact = next(a for a in plan["arms"] if a["id"] == arm["arm"])
        against = _against(arm, report, register["min_effect"]) if arm["evidence"] == "measured" else []
        rights = rights_problems(artifact["rights"], now)
        missing = [*_missing(arm, report, register["min_effect"]), *rights, *shared]
        if ARM_KINDS.index(arm["kind"]) >= ARM_KINDS.index("single-model"):
            rules = conduct_register or load_register()
            seen = findings((conduct or {}).get(arm["arm"]), candidate=candidate_digest(artifact["identity"]), register=rules, registered_at=plan["registered_at"], now=now)
            against += seen[0]
            missing += seen[1]
        verdict = "stop" if against or "rights_revoked" in rights else "defer" if missing else "go"
        rows.append({"arm": arm["arm"], "kind": arm["kind"], "verdict": verdict, "against": against, "missing": missing})
    return seal({**head, "status": "judged", "reasons": [], "report_digest": report["digest"], "arms": rows})


def record_for(verdict: Json, plan: Json, report: Json, arm: str, *, scope: str, now: str, valid_until: str) -> Json:
    """The provisional record that `protocol.record.authorize` puts before a person. Only a `go` has one."""
    row = next((a for a in verdict["arms"] if a["arm"] == arm), None)
    if not sealed(verdict) or row is None or row["verdict"] != "go" or verdict["report_digest"] != report["digest"] or verdict["plan_digest"] != plan["digest"]:
        raise TypeError("no_go")
    identity = next(a["identity"] for a in plan["arms"] if a["id"] == arm)
    subject = {
        "model": {"id": f"{arm}-identity", "digest": candidate_digest(identity)},
        **{k: identity[k] for k in ("corpus", "policy", "runtime")},
        "methodology": {"id": "portfolio-register", "digest": plan["register_digest"]},
        "evaluation": {"id": "portfolio-plan", "digest": plan["digest"]},
    }
    evidence = [report["digest"], verdict["digest"], *(a["run_digest"] for a in report["arms"] if is_digest(a["run_digest"]))]
    reasons = ["independent_decision_required"]
    return record(
        track="capability",
        target=plan["capability"],
        scope=scope,
        status="provisional",
        reasons=reasons,
        recorded_at=now,
        subject=subject,
        evidence=evidence,
        valid_until=valid_until,
    )
