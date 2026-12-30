"""Compose independently reviewed, scoped launch evidence without granting authority."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import astuple, dataclass
from typing import Any, Literal

from ..core.canonical import digest
from ..core.kit import is_digest, is_int
from ..core.times import utc_ms

REVISION = re.compile(r"[0-9a-f]{40}")
LABEL = re.compile(r"[A-Za-z0-9._/-]{1,120}")
MAX_EVIDENCE = 10_000
PRO_REGISTER = tuple(f"R{i}" for i in range(1, 20))
EXTRA_REQUIREMENTS = {
    "professional_delivery": ("client_rights", "report_delivery", "correction_and_exit"),
    "pilot_entry": ("permitted_scope", "service_rehearsal", "dated_offer_and_approval"),
    "expansion": ("repeat_demand", "paid_continuation", "contribution"),
}
DEPENDENCIES = {"expansion": "pilot_entry"}
DecisionState = Literal["pending", "conflicting", "expired", "blocked", "deferred", "ready_for_human_review"]


@dataclass(frozen=True)
class Scope:
    capability: str
    purpose: str
    audience: str
    region: str
    product_revision: str
    model_revision: str
    build_digest: str | None


@dataclass(frozen=True)
class Policy:
    scope: Scope
    owner: str
    stop_condition: str
    rollback_owner: str


@dataclass(frozen=True)
class Evidence:
    scope: Scope
    gate: str
    producer: str
    reviewer: str
    authority: str
    source: str
    test: str
    disposition: str
    issued_ms: int
    expires_ms: int
    withdrawn: bool
    reference: str


def evidence_digest(proof: Evidence) -> str:
    return digest(["dsi.commercial-lane-evidence.v1", astuple(proof)])


@dataclass(frozen=True)
class Gate:
    name: str
    reason: str
    observations: int
    reference: str | None = None


@dataclass(frozen=True)
class Capability:
    capability: str
    state: DecisionState
    register: str
    owner: str | None
    stop_condition: str | None
    rollback_owner: str | None
    next_verification: str
    gates: tuple[Gate, ...]
    deployment: Literal["unknown"] = "unknown"


@dataclass(frozen=True)
class Report:
    product_revision: str
    model_revision: str
    pending_owner_rows: int
    pro_register: tuple[str, ...]
    capabilities: tuple[Capability, ...]
    malformed_evidence: int
    inferred_authorizations: Literal[0] = 0


def _label(value: object) -> bool:
    return isinstance(value, str) and LABEL.fullmatch(value) is not None


def _register(
    snapshot: Mapping[str, Any],
    expected_digest: str,
    now_ms: int,
) -> tuple[str, str, dict[str, tuple[str, ...]], dict[str, str]]:
    """Use the existing pinned Git review as the source of the fifteen product rows."""
    product, model = snapshot.get("product_revision"), snapshot.get("model_revision")
    if (
        snapshot.get("schema") != "dsi.commercial-rehearsal.v1"
        or snapshot.get("digest") != expected_digest
        or not is_digest(expected_digest)
        or not is_int(now_ms, 0)
        or utc_ms(snapshot.get("at")) != now_ms
        or not all(isinstance(value, str) and REVISION.fullmatch(value) for value in (product, model))
        or snapshot.get("inferred_authorizations") != 0
        or not _label(snapshot.get("audience"))
        or not _label(snapshot.get("region"))
        or snapshot.get("pro_proposals") not in (list(PRO_REGISTER), PRO_REGISTER)
        or not isinstance(snapshot.get("capabilities"), list)
        or len(snapshot["capabilities"]) != 15
        or digest({key: value for key, value in snapshot.items() if key != "digest"}) != expected_digest
    ):
        raise ValueError("launch_snapshot_requires_reconciliation")
    assert product is not None and model is not None
    requirements: dict[str, tuple[str, ...]] = {}
    standing: dict[str, str] = {}
    for row in snapshot["capabilities"]:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("gates"), list)
            or not all(isinstance(gate, dict) and _label(gate.get("gate")) for gate in row["gates"])
        ):
            raise ValueError("launch_snapshot_requires_reconciliation")
        name = row.get("capability")
        gates = tuple(gate["gate"] for gate in row["gates"])
        if (
            not isinstance(name, str)
            or not _label(name)
            or name in requirements
            or name in EXTRA_REQUIREMENTS
            or not gates
            or len(gates) != len(set(gates))
            or any(not _label(gate) or gate == "owner" for gate in gates)
            or row.get("product_decision") not in ("pending_owner", "requires_reconciliation")
            or row.get("deployment") != "unverified"
        ):
            raise ValueError("launch_snapshot_requires_reconciliation")
        requirements[name] = (*gates, "owner")
        standing[name] = row["product_decision"]
    if snapshot.get("product_pending_owner") != sum(state == "pending_owner" for state in standing.values()):
        raise ValueError("launch_snapshot_requires_reconciliation")
    return product, model, requirements, standing


def _proof_problem(proof: Evidence, policy: Policy, now: int, verified: frozenset[str]) -> str:
    scope, expected = proof.scope, policy.scope
    if expected.build_digest is None or not is_digest(scope.build_digest):
        return "build_identity_unverified"
    if (scope.product_revision, scope.model_revision, scope.build_digest) != (expected.product_revision, expected.model_revision, expected.build_digest):
        return "wrong_revision"
    if scope != expected:
        return "wrong_scope"
    if not all(_label(token) for token in (proof.producer, proof.reviewer, proof.authority)) or not is_digest(proof.reference):
        return "review_identity_unverified"
    if proof.producer == proof.reviewer or (proof.gate == "owner" and proof.producer == proof.authority):
        return "self_review"
    if proof.gate == "owner" and proof.authority != policy.owner:
        return "owner_authority_unverified"
    if not is_int(proof.issued_ms, 0) or not is_int(proof.expires_ms, 1) or not proof.issued_ms <= now or proof.expires_ms <= proof.issued_ms:
        return "invalid_effective_period"
    if type(proof.withdrawn) is not bool:
        return "withdrawal_unverified"
    if proof.withdrawn:
        return "withdrawn"
    if now >= proof.expires_ms:
        return "expired"
    if proof.source != "reviewed_main":
        return "synthetic_only" if proof.source == "synthetic" else "unreviewed_source"
    if proof.test != "passed":
        return "test_not_passed"
    if evidence_digest(proof) not in verified:
        return "independent_proof_missing"
    if proof.disposition == "defer" and proof.gate == "owner":
        return "owner_deferred"
    return "verified" if proof.disposition == "support" else "evidence_withheld"


def assess(
    snapshot: Mapping[str, Any],
    *,
    snapshot_digest: str,
    policies: Sequence[Policy],
    evidence: Sequence[Evidence],
    verified: frozenset[str],
    now_ms: int,
) -> Report:
    """Check all rows independently. A passing row only reaches human review."""
    product, model, required, standing = _register(snapshot, snapshot_digest, now_ms)
    if len(evidence) > MAX_EVIDENCE:
        raise ValueError("launch_evidence_limit")
    required.update({cap: (*gates, "owner") for cap, gates in EXTRA_REQUIREMENTS.items()})
    by_capability: dict[str, Policy] = {}
    for policy in policies:
        scope = policy.scope
        if (
            scope.capability not in required
            or scope.capability in by_capability
            or (scope.product_revision, scope.model_revision) != (product, model)
            or (scope.audience, scope.region) != (snapshot["audience"], snapshot["region"])
            or (scope.build_digest is not None and not is_digest(scope.build_digest))
            or not all(_label(value) for value in (scope.purpose, scope.audience, scope.region, policy.owner, policy.stop_condition, policy.rollback_owner))
        ):
            raise ValueError("launch_policy_scope_invalid")
        by_capability[scope.capability] = policy

    counts: Counter[tuple[str, str]] = Counter()
    checks: dict[tuple[str, str], tuple[str, str | None]] = {}
    malformed = 0
    for proof in evidence:
        if not isinstance(proof, Evidence) or proof.gate not in required.get(proof.scope.capability, ()):
            malformed += 1
            continue
        key = proof.scope.capability, proof.gate
        counts[key] += 1
        if counts[key] == 1:
            candidate = by_capability.get(proof.scope.capability)
            reason = _proof_problem(proof, candidate, now_ms, verified) if candidate else "scope_policy_missing"
            checks[key] = reason, proof.reference if reason in ("verified", "owner_deferred") else None

    rows: dict[str, Capability] = {}
    for name, lanes in required.items():
        gates = []
        for lane in lanes:
            count = counts[name, lane]
            reason, reference = ("conflicting_evidence", None) if count > 1 else checks.get((name, lane), ("missing_evidence", None))
            gates.append(Gate(lane, reason, count, reference))
        row_policy = by_capability.get(name)
        register = standing.get(name, "separate_stage")
        reasons = {gate.reason for gate in gates}
        dependency = DEPENDENCIES.get(name)
        state: DecisionState = "pending"
        next_check = "supply_current_independent_evidence"
        if "conflicting_evidence" in reasons:
            state, next_check = "conflicting", "reconcile_duplicate_gate_records"
        elif register == "requires_reconciliation":
            state, next_check = "blocked", "reconcile_product_register"
        elif "owner_deferred" in reasons:
            state, next_check = "deferred", "await_owner_revisit"
        elif "expired" in reasons:
            state, next_check = "expired", "renew_expired_evidence"
        elif reasons - {"verified", "missing_evidence"}:
            state, next_check = "blocked", "replace_unusable_evidence"
        elif reasons == {"verified"}:
            if snapshot.get("product_snapshot_requires_refresh") is not False:
                state, next_check = "blocked", "refresh_product_reconciliation"
            elif dependency and rows[dependency].state != "ready_for_human_review":
                state, next_check = "blocked", "verify_pilot_entry_first"
            else:
                state, next_check = "ready_for_human_review", "independent_release_review"
        rows[name] = Capability(
            name,
            state,
            register,
            row_policy.owner if row_policy else None,
            row_policy.stop_condition if row_policy else None,
            row_policy.rollback_owner if row_policy else None,
            next_check,
            tuple(gates),
        )
    return Report(product, model, snapshot["product_pending_owner"], PRO_REGISTER, tuple(rows.values()), malformed)
