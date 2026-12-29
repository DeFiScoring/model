"""References shared by the independent judgement and the aggregate issuer."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from ..core.canonical import digest, is_digest, order, sealed
from ..core.times import utc_ms
from ..protocol.contamination import partition_digest
from ..protocol.gates import _scan_problems
from ..protocol.values import get
from .freshness import cases_digest

Json = dict[str, Any]
VERDICT = "dsi.portfolio-verdict/2"
EVALUATOR = "dsi.portfolio-evaluator/2"
DAY_MS = 86_400_000

# The deployment injects this evaluator-controlled verifier. It checks an independent proof for
# the exact subject and returns its digest. An input document cannot install a verifier.
IdentityVerifier = Callable[[Json], str | None]


def candidate_digest(identity: Json) -> str:
    return digest({"identity": identity})


def cohort(plan: Json) -> Json:
    return {
        "digest": cases_digest(plan["cases"]),
        "partition": partition_digest(plan["cases"]),
        "split": plan["split"],
        "cases": len(plan["cases"]),
        "families": len({c["family"] for c in plan["cases"]}),
        "repeats": plan["repeats"],
    }


def scan_lineage(plan: Json, report: Json, scan: Any, development: Any, now: Any, max_age_days: int) -> tuple[Json, list[str]]:
    registry = {"entries": plan["cases"], "custodian_role": plan["parties"]["custodian"]}
    problems = _scan_problems(scan, registry, development)
    if "contamination_scan_missing" in problems:
        return {"digest": reference(scan), "corpus_partition": None, "status": "not_scanned"}, problems
    expected = digest([[c["id"], c["content_digest"]] for c in sorted(plan["cases"], key=lambda c: order(c["id"]))])
    checked = scan["checked"]
    if checked.get("protected_digest") != expected:
        problems.append("contamination_scan_for_other_case_content")
    at, registered, judged = (utc_ms(t) for t in (scan.get("scanned_at"), plan["registered_at"], now))
    starts = [utc_ms(a["measured_from"]) for a in report["arms"] if a["status"] == "completed"]
    if at is None or registered is None or judged is None or not registered <= at <= judged or any(t is not None and at > t for t in starts):
        problems.append("contamination_scan_time_invalid")
    elif judged - at > max_age_days * DAY_MS:
        problems.append("contamination_scan_stale")
    corpora = checked.get("corpora")
    valid_corpora = isinstance(corpora, list) and all(isinstance(row, list) and len(row) == 2 and isinstance(row[0], str) and is_digest(row[1]) for row in corpora)
    if not valid_corpora or not corpora or len({row[0] for row in corpora}) != len(corpora) or len(corpora) != checked.get("corpus_count"):
        problems.append("contamination_scan_corpus_invalid")
    else:
        covered = {digest(corpora), *(row[1] for row in corpora)}
        if any(required not in covered for arm in plan["arms"] if (required := arm["identity"]["corpus"].get("digest")) is not None):
            problems.append("contamination_scan_for_other_corpus")
    status = "overlap_found" if "contaminated" in problems else "unverified" if problems else "no_overlap_found"
    return {"digest": scan["digest"], "corpus_partition": digest(corpora) if valid_corpora else None, "status": status}, problems


def arm_reference(plan_digest: str, arm: str) -> str:
    return digest([plan_digest, arm])


def arm_binding(plan_digest: str, artifact: Json, measured: Json, profile: Any) -> Json:
    identity = artifact["identity"]
    return {
        "arm": arm_reference(plan_digest, artifact["id"]),
        "candidate": candidate_digest(identity),
        "parts": {k: v.get("digest") for k, v in identity.items()},
        "profile": {"registry": profile, "evaluator": get(identity, "profile", "digest")},
        "run": measured["run_digest"],
        "environment": measured["environment_digest"],
        "outcomes": digest(measured),
    }


def proof_reference(verifier: IdentityVerifier | None, context: Json, binding: Json, decision: Json) -> str | None:
    if verifier is None or context["task_kind"] is None or not is_digest(binding["profile"]["registry"]):
        return None
    subject = {"schema": "dsi.portfolio-identity-subject/1", "context": context, "arm": binding, "decision": decision}
    try:
        proof = verifier(deepcopy(subject))
    except Exception:
        return None
    return proof if is_digest(proof) else None


def reference(doc: Any) -> str | None:
    return doc["digest"] if isinstance(doc, Mapping) and sealed(doc) else None


def expiry(measured_at: Any, max_age_days: int) -> str | None:
    when = utc_ms(measured_at)
    if when is None:
        return None
    try:
        return (datetime.fromtimestamp(when / 1000, UTC) + timedelta(days=max_age_days)).isoformat()[:-6] + "Z"
    except OverflowError as error:
        raise TypeError("receipt_expiry") from error
