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
from ..protocol.holdout import is_identity
from ..protocol.record import record
from ..protocol.values import get
from .capabilities import METRICS, register_digest
from .conduct import findings, load_register
from .evaluate import evaluate, gate_events
from .freshness import cases_digest, may_qualify
from .lineage import DAY_MS, EVALUATOR, VERDICT, IdentityVerifier, arm_binding, cohort, proof_reference, reference, scan_lineage
from .lineage import candidate_digest as candidate_digest
from .plan import ARM_KINDS, plan_problems, rights_problems, shortfall

Json = dict[str, Any]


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


def _missing(arm: Json, report: Json, min_effect: float, attempts: int) -> list[str]:
    if arm["status"] != "completed":
        return [f"unrun:{arm['reason']}"]
    found = [] if arm["evidence"] == "measured" else ["not_a_measurement"]
    if arm["use"]["attempts"] != attempts:
        found.append("incomplete_evaluation")
    found += [f"gate:{g['metric']}:{g['reason']}" for g in arm["gates"] if g["status"] != "pass"]
    if arm["budget_observed"] is not True:
        found.append("budget_not_observed")
    for simpler in _simpler(arm, report):
        if simpler["status"] != "completed":
            found.append(f"simpler_arm_unrun:{simpler['arm']}")
        elif simpler["evidence"] != "measured" or simpler["use"]["attempts"] != attempts or not simpler["budget_observed"]:
            found.append(f"simpler_arm_incomplete:{simpler['arm']}")
    for c in _comparisons(arm, report):
        if c["ci95"] is None or not c["ci95"][0] > 0 or c["difference"] < min_effect or c["sign_test_p_holm"] >= 0.05:
            found.append(f"gain_not_shown_over:{c['against']}")
    return found


def _evidence(plan: Json, report: Json, ledger: Json, register: Json, now: Any) -> list[str]:
    """What the run as a whole lacks. It holds for every arm."""
    found = []
    if register["status"] != "accepted":
        found.append("criteria_not_accepted_by_owner")
    if plan["split"] != "heldout":
        found.append("not_fresh_cases")
    if plan.get("task_kind") is None:
        found.append("task_not_registered")
    if why := may_qualify(ledger, cases_digest(plan["cases"])):
        found.append(why)
    found += [f"cannot_qualify:{x}" for x in shortfall(plan, register)]
    at, registered = utc_ms(now), utc_ms(plan["registered_at"])
    for a in (a for a in report["arms"] if a["status"] == "completed"):
        start, end = utc_ms(a["measured_from"]), utc_ms(a["measured_at"])
        if None in (at, registered, start, end) or not registered < start <= end <= at:  # type: ignore[operator]
            found.append(f"not_registered_before_measurement:{a['arm']}")
        elif at - end > register["max_age_days"] * DAY_MS:  # type: ignore[operator]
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
    profiles: Mapping[str, str] | None = None,
    verifier: IdentityVerifier | None = None,
) -> Json:
    """One sealed verdict. `qualified` is always false: `record_for` prepares what a person decides about.

    `profiles` maps evaluator profile digests to registry profile digests before judgement.
    `verifier` is an evaluator-controlled proof checker. A digest mapping by itself is only a claim.
    """
    problems = plan_problems(plan, register)
    if utc_ms(now) is None:
        problems.append("time_invalid")
    if profiles is not None and (not isinstance(profiles, Mapping) or any(not is_digest(k) or not is_digest(v) for k, v in profiles.items())):
        problems.append("profile_mapping")
    head: Json = {"schema": VERDICT, "judged_at": now, "plan_digest": get(plan, "digest"), "capability": get(plan, "capability"), "qualified": False}
    if problems:
        return seal({**head, "status": "refused", "reasons": problems, "report_digest": None, "arms": []})
    report = evaluate(plan, runs, register)
    if report["refusals"]:
        return seal({**head, "status": "refused", "reasons": report["refusals"], "report_digest": report["digest"], "arms": []})
    contamination, scan_problems = scan_lineage(plan, report, scan, development_digest, now, register["max_age_days"])
    shared = _evidence(plan, report, ledger, register, now) + scan_problems
    why = reproduction_problem(reproduction, report, plan)
    if why:
        shared.append(why)
    context = {
        "evaluator": EVALUATOR,
        "judged_at": now,
        "capability": plan["capability"],
        "task_kind": plan.get("task_kind"),
        "specialist_role": plan.get("specialist_role"),
        "plan": plan["digest"],
        "report": report["digest"],
        "criteria": register_digest(register),
        "max_age_days": register["max_age_days"],
        "cohort": cohort(plan),
        "scan": contamination,
        "development": development_digest if is_digest(development_digest) else None,
        "reproduction": None if why else reference(reproduction),
    }
    rows = []
    for arm in report["arms"]:
        artifact = next(a for a in plan["arms"] if a["id"] == arm["arm"])
        against = _against(arm, report, register["min_effect"]) if arm["evidence"] == "measured" else []
        rights = rights_problems(artifact["rights"], now)
        missing = [*_missing(arm, report, register["min_effect"], len(plan["cases"]) * plan["repeats"]), *rights, *shared]
        profile = get(artifact, "identity", "profile", "digest")
        binding = arm_binding(plan["digest"], artifact, arm, (profiles or {}).get(profile) if is_digest(profile) else None)
        conduct_ref, conduct_criteria = None, None
        if ARM_KINDS.index(arm["kind"]) >= ARM_KINDS.index("single-model"):
            rules = conduct_register or load_register()
            conduct_report = (conduct or {}).get(arm["arm"])
            seen = findings(conduct_report, candidate=binding["candidate"], register=rules, registered_at=plan["registered_at"], now=now)
            against += seen[0]
            missing += seen[1]
            conduct_ref = reference(conduct_report)
            conduct_criteria = register_digest(rules)
        binding.update(conduct=conduct_ref, conduct_criteria=conduct_criteria)
        verdict = "stop" if against or "rights_revoked" in rights else "defer" if missing else "go"
        decision = {"verdict": verdict, "against": against, "missing": missing}
        proof = proof_reference(verifier, context, binding, decision) if arm["evidence"] == "measured" else None
        rows.append({"arm": arm["arm"], "kind": arm["kind"], **decision, "binding": binding, "identity_proof": proof})
    return seal({**head, "status": "judged", "reasons": [], "report_digest": report["digest"], "arms": rows, "lineage": context})


def record_for(verdict: Json, plan: Json, report: Json, arm: str, *, scope: str, now: str, valid_until: str) -> Json:
    """The provisional record that `protocol.record.authorize` puts before a person. Only a `go` has one."""
    if (
        not all(sealed(doc) for doc in (verdict, plan, report))
        or verdict.get("schema") != VERDICT
        or verdict.get("status") != "judged"
        or verdict.get("report_digest") != report["digest"]
        or verdict.get("plan_digest") != plan["digest"]
        or report.get("plan_digest") != plan["digest"]
    ):
        raise TypeError("no_go")
    row = next((a for a in verdict["arms"] if a["arm"] == arm), None)
    if row is None or row["verdict"] != "go":
        raise TypeError("no_go")
    artifact = next((a for a in plan["arms"] if a["id"] == arm), None)
    measured = next((a for a in report["arms"] if a["arm"] == arm), None)
    if artifact is None or measured is None:
        raise TypeError("no_go")
    binding = row["binding"]
    expected = arm_binding(plan["digest"], artifact, measured, binding["profile"]["registry"])
    if any(binding.get(k) != value for k, value in expected.items()):
        raise TypeError("no_go")
    identity = artifact["identity"]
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
