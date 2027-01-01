"""Offline release and recovery rehearsal over a candidate build and independent watermarks."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from itertools import pairwise
from typing import Literal

from ..core.canonical import digest
from ..core.kit import is_digest, is_int

REVISION = re.compile(r"[a-f0-9]{40}")
FEATURES = ("billing", "exports", "new_work", "reports")
KINDS = frozenset({"withdraw", "billing_settled", "correction"})


@dataclass(frozen=True)
class Build:
    revision: str
    schema: str
    contracts: str
    pricing: str
    evaluation: str
    environment: str
    rollback: str


@dataclass(frozen=True)
class Receipt:
    build: Build
    ci: str | None
    reviewer: str
    issued_ms: int
    heartbeat_ms: int | None
    expires_ms: int
    producer: str


@dataclass(frozen=True)
class ReviewedCI:
    build: Build
    digest: str
    conclusion: Literal["passed", "failed", "skipped"]


@dataclass(frozen=True)
class DeploymentObservation:
    build: Build
    digest: str
    observed_ms: int


@dataclass(frozen=True)
class Finding:
    reason: str
    features: tuple[str, ...]
    user_state: str
    containment: str
    owner: str
    recovery: str


FAULTS = {
    "provider_stale": (("reports",), "dated_only", "hold_new_conclusions", "data", "fresh_verified_observation"),
    "provider_timeout": (("reports",), "verification_pending", "pause_affected_provider", "data", "fresh_verified_observation"),
    "finality_delayed": (("reports",), "verification_pending", "hold_chain_claims", "chain", "finality_verified"),
    "chain_reorg": (("reports", "exports"), "correction_pending", "withhold_affected_lineage", "chain", "replacement_lineage_verified"),
    "snapshot_inconsistent": (("reports", "exports"), "verification_pending", "quarantine_snapshot", "data", "coherent_snapshot_verified"),
    "queue_backlog": (("new_work",), "delayed", "bound_intake", "service", "backlog_inside_reviewed_budget"),
    "schema_missing": (("new_work", "exports"), "unavailable", "hold_writes_and_exports", "release", "schema_rehearsed"),
    "storage_outage": (("exports", "reports"), "unavailable", "hold_unverified_reads", "service", "storage_and_rights_rechecked"),
    "attestation_mismatch": (("new_work", "reports", "exports"), "verification_pending", "quarantine_candidate", "release", "current_attestation_verified"),
    "billing_timeout": (("billing",), "payment_pending", "hold_retries", "billing", "payment_reconciled"),
    "withdrawal_restore": (("exports", "reports"), "access_withheld", "hold_restored_access", "steward", "current_withdrawals_replayed"),
}


@dataclass(frozen=True)
class Release:
    environment: str
    affected_features: tuple[str, ...]
    findings: tuple[Finding, ...]
    deployment: Literal["unknown", "independently_observed"] = "unknown"


def _valid_build(build: Build) -> bool:
    return (
        build.environment in ("synthetic", "pilot", "live")
        and all(REVISION.fullmatch(value) for value in (build.revision, build.pricing, build.rollback))
        and all(is_digest(value) for value in (build.schema, build.contracts, build.evaluation))
    )


def assess_release(
    build: Build,
    receipt: Receipt | None,
    faults: Iterable[str],
    *,
    now_ms: int,
    heartbeat_max_age_ms: int,
    reviewers: frozenset[str],
    verified_ci: ReviewedCI | None,
    verified_deployment: DeploymentObservation | None = None,
) -> Release:
    """Compare supplied evidence. Each active fault retains its own containment and recovery condition."""
    reason = None
    if receipt is None or not _valid_build(build) or receipt.build != build:
        reason = "build_mismatch"
    elif receipt.reviewer not in reviewers or not receipt.reviewer or not receipt.producer or receipt.producer == receipt.reviewer:
        reason = "reviewer_unverified"
    elif (
        verified_ci is None
        or verified_ci.build != build
        or verified_ci.conclusion != "passed"
        or not is_digest(verified_ci.digest)
        or receipt.ci != verified_ci.digest
    ):
        reason = "ci_unavailable"
    elif not all(is_int(t, 0) for t in (receipt.issued_ms, receipt.expires_ms, now_ms)) or not receipt.issued_ms <= now_ms < receipt.expires_ms:
        reason = "receipt_stale"
    elif (
        receipt.heartbeat_ms is None
        or not is_int(receipt.heartbeat_ms, receipt.issued_ms)
        or not is_int(heartbeat_max_age_ms, 1)
        or not 0 <= now_ms - receipt.heartbeat_ms <= heartbeat_max_age_ms
    ):
        reason = "heartbeat_unverified"
    findings = []
    if reason:
        findings.append(Finding(reason, FEATURES, "verification_pending", "hold_candidate", "release", "current_build_evidence_verified"))
    for fault in sorted(set(faults)):
        if fault in FAULTS:
            findings.append(Finding(fault, *FAULTS[fault]))
        elif not any(f.reason == "fault_unverified" for f in findings):
            findings.append(Finding("fault_unverified", FEATURES, "verification_pending", "hold_candidate", "service", "scope_and_impact_verified"))
    affected = tuple(sorted({feature for f in findings for feature in f.features}))
    deployment: Literal["unknown", "independently_observed"] = "unknown"
    if (
        reason is None
        and build.environment in ("pilot", "live")
        and verified_deployment is not None
        and verified_deployment.build == build
        and is_digest(verified_deployment.digest)
        and is_int(verified_deployment.observed_ms, 0)
        and 0 <= now_ms - verified_deployment.observed_ms <= heartbeat_max_age_ms
    ):
        deployment = "independently_observed"
    return Release("unknown" if reason else build.environment, affected, tuple(findings), deployment)


@dataclass(frozen=True)
class Snapshot:
    build: Build
    sequence: int
    observed_ms: int
    grants: tuple[str, ...]
    payments: tuple[str, ...]
    corrections: tuple[str, ...]


@dataclass(frozen=True)
class Event:
    id: str
    sequence: int
    observed_ms: int
    kind: str
    key: str


@dataclass(frozen=True)
class Watermark:
    build: Build
    sequence: int
    digest: str
    checked_at_ms: int


def event_digest(snapshot: Snapshot, ordered: Iterable[Event]) -> str:
    """Bind the baseline and ordered replay to an independently supplied watermark."""
    base = [
        list(astuple(snapshot.build)),
        snapshot.sequence,
        snapshot.observed_ms,
        sorted(snapshot.grants),
        sorted(snapshot.payments),
        sorted(snapshot.corrections),
    ]
    return digest(["dsi.commercial-restore.v1", base, [list(astuple(e)) for e in ordered]])


@dataclass(frozen=True)
class Replay:
    status: Literal["held", "ready_for_review"]
    reason: str
    snapshot_ms: int | None = None
    remaining_grants: int = 0
    billing_effects: int = 0
    corrections: int = 0
    duplicates: int = 0
    warnings: tuple[str, ...] = ()


def replay(snapshot: Snapshot, events: Iterable[Event], watermark: Watermark | None, *, now_ms: int) -> Replay:
    """Older snapshots never restore access without matching the current independent stream horizon."""
    if (
        watermark is None
        or watermark.build != snapshot.build
        or not _valid_build(snapshot.build)
        or not is_digest(watermark.digest)
        or not is_int(snapshot.sequence, 0)
        or not is_int(watermark.sequence, snapshot.sequence)
        or not is_int(snapshot.observed_ms, 0)
        or not is_int(now_ms, snapshot.observed_ms)
        or not is_int(watermark.checked_at_ms, snapshot.observed_ms)
        or watermark.checked_at_ms != now_ms
    ):
        return Replay("held", "watermark_unverified")
    seen: dict[str, Event] = {}
    duplicates = 0
    for e in events:
        if (
            not e.id
            or not e.key
            or e.kind not in KINDS
            or not is_int(e.sequence, snapshot.sequence + 1)
            or not is_int(e.observed_ms, snapshot.observed_ms)
            or e.observed_ms > now_ms
        ):
            return Replay("held", "event_unverified")
        if e.id in seen:
            if e != seen[e.id]:
                return Replay("held", "event_id_conflict")
            duplicates += 1
        else:
            seen[e.id] = e
    ordered = sorted(seen.values(), key=lambda event: event.sequence)
    if any(e.sequence != index for index, e in enumerate(ordered, snapshot.sequence + 1)):
        return Replay("held", "sequence_gap")
    if any(left.observed_ms > right.observed_ms for left, right in pairwise(ordered)):
        return Replay("held", "event_time_regression")
    if watermark.sequence != snapshot.sequence + len(ordered) or watermark.digest != event_digest(snapshot, ordered):
        return Replay("held", "watermark_mismatch")
    grants, paid, corrections = set(snapshot.grants), set(snapshot.payments), set(snapshot.corrections)
    for e in ordered:
        if e.kind == "withdraw":
            grants.discard(e.key)
        elif e.kind == "billing_settled":
            if e.key in paid:
                duplicates += 1
            paid.add(e.key)
        else:
            corrections.add(e.key)
    return Replay(
        "ready_for_review",
        "watermark_reconciled",
        snapshot.observed_ms,
        len(grants),
        len(paid) - len(set(snapshot.payments)),
        len(corrections) - len(set(snapshot.corrections)),
        duplicates,
        ("dated_snapshot", "current_rights_recheck_required"),
    )


@dataclass(frozen=True)
class Timing:
    fault_ms: int
    detected_ms: int
    contained_ms: int
    recovered_ms: int
    restored_through_ms: int


@dataclass(frozen=True)
class Objectives:
    recovery_ms: int
    lost_ms: int


@dataclass(frozen=True)
class TimingResult:
    objectives: Literal["met", "missed", "unknown"]
    detection_ms: int | None = None
    containment_ms: int | None = None
    recovery_ms: int | None = None
    lost_ms: int | None = None


def timing(observation: Timing, objectives: Objectives | None) -> TimingResult:
    t = observation
    if not all(is_int(v, 0) for v in astuple(t)) or not t.restored_through_ms <= t.fault_ms <= t.detected_ms <= t.contained_ms <= t.recovered_ms:
        return TimingResult("unknown")
    recovery = t.recovered_ms - t.fault_ms
    lost = t.fault_ms - t.restored_through_ms
    standing: Literal["met", "missed", "unknown"] = "unknown"
    if objectives is not None and is_int(objectives.recovery_ms, 0) and is_int(objectives.lost_ms, 0):
        standing = "met" if recovery <= objectives.recovery_ms and lost <= objectives.lost_ms else "missed"
    return TimingResult(standing, t.detected_ms - t.fault_ms, t.contained_ms - t.fault_ms, recovery, lost)
