"""Public aggregate evidence issued from an independent portfolio judgement."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from ..core.canonical import is_digest, seal, sealed
from .capabilities import register_digest
from .lineage import EVALUATOR, VERDICT, IdentityVerifier, arm_binding, arm_reference, candidate_digest, cohort, expiry, proof_reference, scan_lineage
from .plan import plan_problems

Json = dict[str, Any]
SCHEMA = "dsi.portfolio-receipt/2"
LEGACY = "dsi.portfolio-receipt/1"


def linkage(receipt: Any) -> str:
    """Classify a receipt's format for inspection. Consumers must verify evidence independently."""
    if not sealed(receipt):
        return "invalid"
    if receipt.get("schema") == LEGACY:
        return "legacy_unresolved"
    return "bound_references" if receipt.get("schema") == SCHEMA and receipt.get("linkage") == "bound_references" else "invalid"


def _gate(gate: Json) -> Json:
    measured = gate.get("measured") or {}
    kept = ("families", "families_passed", "cases", "events", "unobserved", "rate", "ci95")
    return {
        "metric": gate["metric"],
        "status": gate["status"],
        "target": gate["target"],
        "measured": {k: measured[k] for k in kept if k in measured},
    }


def _codes(reasons: Sequence[str]) -> list[str]:
    # Detail can contain private arm labels and the operator's unrun reason.
    return sorted({reason.partition(":")[0] for reason in reasons})


def _indexes(plan: Json, report: Json, verdict: Json) -> tuple[dict[str, Json], dict[str, Json], dict[str, Json], dict[str, list[Json]]]:
    artifacts = {a["id"]: a for a in plan["arms"]}
    measured = {a["arm"]: a for a in report["arms"]}
    judged = {a["arm"]: a for a in verdict["arms"]}
    if (
        artifacts.keys() != measured.keys()
        or artifacts.keys() != judged.keys()
        or any(len(index) != len(rows) for index, rows in ((artifacts, plan["arms"]), (measured, report["arms"]), (judged, verdict["arms"])))
    ):
        raise TypeError("receipt_arms")
    comparisons: dict[str, list[Json]] = defaultdict(list)
    candidates = {name: candidate_digest(a["identity"]) for name, a in artifacts.items()}
    for row in report["comparisons"]:
        against, arm = row["against"], row["arm"]
        if against not in measured or arm not in measured or against == arm:
            raise TypeError("receipt_comparison")
        comparisons[arm].append(
            {
                **row,
                "arm": arm_reference(plan["digest"], arm),
                "against": arm_reference(plan["digest"], against),
                "against_candidate": candidates[against],
                "against_run": measured[against]["run_digest"],
            }
        )
    return artifacts, measured, judged, comparisons


def receipts(
    plan: Json,
    report: Json,
    verdict: Json,
    arms: Sequence[str],
    *,
    register: Json,
    scan: Any,
    verifier: IdentityVerifier | None = None,
) -> list[Json]:
    """Issue a batch from aggregate report rows. The issuer does not open candidate outputs."""
    if verdict.get("schema") == "dsi.portfolio-verdict/1":
        raise TypeError("legacy_unresolved")
    if (
        plan_problems(plan, register)
        or not sealed(report)
        or not sealed(verdict)
        or report.get("schema") != "dsi.portfolio-report/1"
        or report.get("refusals") != []
        or verdict.get("schema") != VERDICT
        or verdict.get("status") != "judged"
        or report.get("plan_digest") != plan["digest"]
        or verdict.get("plan_digest") != plan["digest"]
        or verdict.get("report_digest") != report["digest"]
        or report.get("capability") != plan["capability"]
        or verdict.get("capability") != plan["capability"]
    ):
        raise TypeError("receipt_parts")
    context = verdict["lineage"]
    cases = cohort(plan)
    age = register["max_age_days"]
    contamination, _ = scan_lineage(plan, report, scan, context["development"], verdict["judged_at"], age)
    expected = {
        "evaluator": EVALUATOR,
        "judged_at": verdict["judged_at"],
        "capability": plan["capability"],
        "task_kind": plan.get("task_kind"),
        "specialist_role": plan.get("specialist_role"),
        "plan": plan["digest"],
        "report": report["digest"],
        "criteria": register_digest(register),
        "max_age_days": age,
        "cohort": cases,
        "scan": contamination,
    }
    if any(context.get(k) != v for k, v in expected.items()):
        raise TypeError("receipt_lineage")
    artifacts, measured, judged, comparisons = _indexes(plan, report, verdict)
    output = []
    for arm in arms:
        if arm not in artifacts:
            raise TypeError("receipt_arm")
        artifact, row, judgement = artifacts[arm], measured[arm], judged[arm]
        bound = judgement["binding"]
        registry_profile = bound["profile"]["registry"]
        binding = arm_binding(plan["digest"], artifact, row, registry_profile)
        if (
            (registry_profile is not None and not is_digest(registry_profile))
            or bound != {**binding, "conduct": bound["conduct"], "conduct_criteria": bound["conduct_criteria"]}
            or row["kind"] != artifact["kind"]
            or judgement["kind"] != artifact["kind"]
        ):
            raise TypeError("receipt_arm_lineage")
        synthetic = row["evidence"] != "measured"
        decision = {key: judgement[key] for key in ("verdict", "against", "missing")}
        proof = None if synthetic else proof_reference(verifier, context, bound, decision)
        verified = proof is not None and proof == judgement.get("identity_proof")
        status = decision["verdict"]
        open_reasons = _codes(decision["missing"])
        if status == "go" and (not verified or contamination["status"] != "no_overlap_found"):
            status = "defer"
            open_reasons = sorted({*open_reasons, *([] if verified else ["identity_unverified"]), *([] if contamination["status"] == "no_overlap_found" else ["scan_unverified"])})
        output.append(
            seal(
                {
                    "schema": SCHEMA,
                    "linkage": "bound_references",
                    "profile": registry_profile,
                    "evaluator_profile": binding["profile"]["evaluator"],
                    "synthetic": synthetic,
                    "identity": "verified" if verified else "unverified",
                    "result": row["status"],
                    "capability": plan["capability"],
                    "task_kind": plan.get("task_kind"),
                    "specialist_role": plan.get("specialist_role"),
                    "arm": binding["arm"],
                    "arm_kind": artifact["kind"],
                    "candidate": binding["candidate"],
                    "parts": binding["parts"],
                    "cohort": cases,
                    "budget": plan["budget"],
                    "gates": [_gate(g) for g in row["gates"]],
                    "comparisons": comparisons[arm],
                    "contamination": contamination["status"],
                    "use": row["use"],
                    "measured_at": row["measured_at"],
                    "expires_at": expiry(row["measured_at"], age),
                    "evidence": {
                        "plan": plan["digest"],
                        "report": report["digest"],
                        "verdict": verdict["digest"],
                        "criteria": expected["criteria"],
                        "run": binding["run"],
                        "environment": binding["environment"],
                        "outcomes": binding["outcomes"],
                        "evaluator": EVALUATOR,
                        "judged_at": context["judged_at"],
                        "scan": contamination["digest"],
                        "corpus_partition": contamination["corpus_partition"],
                        "development": context["development"],
                        "reproduction": context["reproduction"],
                        "conduct": bound["conduct"],
                        "conduct_criteria": bound["conduct_criteria"],
                        "identity_proof": proof if verified else None,
                    },
                    "verdict": status,
                    "open": open_reasons,
                    "against": _codes(decision["against"]),
                    "qualified": False,
                }
            )
        )
    return output


def receipt(
    plan: Json,
    report: Json,
    verdict: Json,
    arm: str,
    *,
    register: Json,
    scan: Any,
    profile: str | None = None,
    identity: str = "unverified",
    verifier: IdentityVerifier | None = None,
) -> Json:
    """Issue one aggregate. The optional profile asserts the already-judged registry mapping."""
    if identity != "unverified":
        raise TypeError("receipt_identity")
    made = receipts(plan, report, verdict, [arm], register=register, scan=scan, verifier=verifier)[0]
    if profile is not None and made["profile"] != profile:
        raise TypeError("receipt_profile")
    return made


def verify_receipt(
    aggregate: Any,
    plan: Json,
    report: Json,
    verdict: Json,
    arm: str,
    *,
    register: Json,
    scan: Any,
    verifier: IdentityVerifier | None = None,
) -> bool:
    """Compare a stored aggregate against its trusted evaluator inputs for the selected arm.

    Callers obtain the judgement inputs from evaluator custody, independently of the aggregate.
    A verified receipt also needs the same proof to be valid when checked again.
    """
    if linkage(aggregate) != "bound_references":
        return False
    try:
        expected = receipt(plan, report, verdict, arm, register=register, scan=scan, verifier=verifier)
    except (LookupError, TypeError, ValueError):
        return False
    return aggregate["digest"] == expected["digest"]
