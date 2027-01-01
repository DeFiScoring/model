from dataclasses import asdict, replace
from json import dumps

import pytest

from dsi_intelligence.commercial.service import (
    Build,
    DeploymentObservation,
    Event,
    Objectives,
    Receipt,
    ReviewedCI,
    Snapshot,
    Timing,
    Watermark,
    assess_release,
    event_digest,
    replay,
    timing,
)

A = "1" * 64
B = "2" * 64
BUILD = Build("a" * 40, A, B, "b" * 40, "3" * 64, "synthetic", "c" * 40)
RECEIPT = Receipt(BUILD, "4" * 64, "fixture-ops", 980, 990, 1010, "fixture-writer")
CI = ReviewedCI(BUILD, "4" * 64, "passed")
START = Snapshot(BUILD, 5, 800, ("fixture-allow", "fixture-withdrawn"), ("fixture-payment-old",), ())
VERIFY = frozenset({"fixture-ops"})


def release(receipt=RECEIPT, faults=()):
    return assess_release(BUILD, receipt, faults, now_ms=1000, heartbeat_max_age_ms=30, reviewers=VERIFY, verified_ci=CI)


def test_release_is_bound_to_every_build_component_and_current_ci():
    assert release().findings == ()
    for field in ("revision", "schema", "contracts", "pricing", "evaluation", "environment", "rollback"):
        result = release(replace(RECEIPT, build=replace(BUILD, **{field: "different"})))
        assert result.findings[0].reason == "build_mismatch"
    assert release(replace(RECEIPT, ci=None)).findings[0].reason == "ci_unavailable"
    assert release(replace(RECEIPT, heartbeat_ms=None)).findings[0].reason == "heartbeat_unverified"
    assert release(replace(RECEIPT, expires_ms=1000)).findings[0].reason == "receipt_stale"
    assert release(replace(RECEIPT, reviewer="candidate-writer")).findings[0].reason == "reviewer_unverified"


@pytest.mark.parametrize(
    ("fault", "feature"),
    (
        ("provider_stale", "reports"),
        ("finality_delayed", "reports"),
        ("chain_reorg", "reports"),
        ("snapshot_inconsistent", "reports"),
        ("queue_backlog", "new_work"),
        ("schema_missing", "new_work"),
        ("storage_outage", "exports"),
        ("billing_timeout", "billing"),
        ("withdrawal_restore", "exports"),
    ),
)
def test_isolated_faults_and_dated_historical_results(fault, feature):
    assessment = release(faults=(fault,))
    assert any(feature in f.features for f in assessment.findings)
    assert assessment.environment == "synthetic"
    assert len(assessment.affected_features) < 4
    if fault == "provider_stale":
        assert assessment.findings[0].user_state == "dated_only"


def test_timeout_cannot_erase_an_attestation_discrepancy():
    r = release(replace(RECEIPT, build=replace(BUILD, pricing="x")), ("billing_timeout", "attestation_mismatch", "provider_timeout"))
    assert {f.reason for f in r.findings} == {"build_mismatch", "billing_timeout", "attestation_mismatch", "provider_timeout"}
    assert r.environment == "unknown"


def event(sequence, kind, key):
    return Event(f"fixture-event.{sequence}", sequence, 800 + sequence, kind, key)


def mark(snapshot, events, now=1000):
    return Watermark(BUILD, snapshot.sequence + len(events), event_digest(snapshot, events), now)


def test_restore_needs_independent_withdrawal_and_billing_horizon():
    events = (
        event(6, "withdraw", "fixture-withdrawn"),
        event(7, "billing_settled", "fixture-payment-new"),
        event(8, "billing_settled", "fixture-payment-new"),
        event(9, "correction", "fixture-report"),
    )
    trusted = mark(START, events)
    r = replay(START, (*reversed(events), events[-1]), trusted, now_ms=1000)
    assert (r.status, r.remaining_grants, r.billing_effects, r.corrections, r.duplicates) == ("ready_for_review", 1, 1, 1, 2)
    assert r.snapshot_ms == 800
    assert "fixture-" not in dumps(asdict(r))
    assert replay(START, events[1:], trusted, now_ms=1000).reason == "sequence_gap"
    assert replay(START, events[:-1], trusted, now_ms=1000).reason == "watermark_mismatch"
    assert replay(START, (*events, replace(events[1], key="other")), trusted, now_ms=1000).reason == "event_id_conflict"
    assert replay(replace(START, grants=("injected",)), events, trusted, now_ms=1000).reason == "watermark_mismatch"


@pytest.mark.parametrize("size", (1, 100, 10000))
def test_reproducible_recovery_sizes_and_unknown_objectives(size):
    events = tuple(event(6 + i, "correction", f"fixture-report.{i}") for i in range(size))
    trusted = mark(START, events, now=820 + size)
    for _ in range(2):
        result = replay(START, events, trusted, now_ms=820 + size)
        assert result.corrections == size and result.status == "ready_for_review"
    observed = Timing(100, 101, 105, 117, 95)
    unknown = timing(observed, None)
    assert (unknown.detection_ms, unknown.containment_ms, unknown.recovery_ms, unknown.lost_ms, unknown.objectives) == (1, 5, 17, 5, "unknown")
    assert timing(observed, Objectives(17, 5)).objectives == "met"
    assert timing(observed, Objectives(16, 5)).objectives == "missed"
    assert timing(replace(observed, contained_ms=119), Objectives(20, 10)).objectives == "unknown"


def test_green_ci_wrong_candidate_skipped_and_self_review_remain_blocked():
    for ci in (replace(CI, build=replace(BUILD, revision="d" * 40)), replace(CI, conclusion="skipped"), None):
        result = assess_release(BUILD, RECEIPT, (), now_ms=1000, heartbeat_max_age_ms=30, reviewers=VERIFY, verified_ci=ci)
        assert result.findings[0].reason == "ci_unavailable"
    assert release(replace(RECEIPT, producer=RECEIPT.reviewer)).findings[0].reason == "reviewer_unverified"


def test_live_candidate_fixture_alone_cannot_decide_deployment():
    build = replace(BUILD, environment="live")
    receipt, ci = replace(RECEIPT, build=build), replace(CI, build=build)

    def assess(observation=None):
        return assess_release(build, receipt, (), now_ms=1000, heartbeat_max_age_ms=30, reviewers=VERIFY, verified_ci=ci, verified_deployment=observation)

    assert assess().deployment == "unknown"
    assert assess(DeploymentObservation(build, A, 900)).deployment == "unknown"
    assert assess(DeploymentObservation(build, A, 999)).deployment == "independently_observed"


def test_cached_watermark_cannot_resume_and_restored_snapshot_keeps_its_warning():
    events = (event(6, "withdraw", "fixture-withdrawn"), event(7, "billing_settled", "fixture-payment-old"))
    current = mark(START, events)
    assert replay(START, events, current, now_ms=1001).reason == "watermark_unverified"
    result = replay(START, events, current, now_ms=1000)
    assert result.snapshot_ms == 800 and result.billing_effects == 0
    assert result.warnings == ("dated_snapshot", "current_rights_recheck_required")
    backwards = (events[0], replace(events[1], observed_ms=805))
    assert replay(START, backwards, mark(START, backwards), now_ms=1000).reason == "event_time_regression"
