"""Synthetic gate records with independent reviewer and scope substitutions."""

from dataclasses import asdict, replace
from random import Random

import pytest

from dsi_intelligence.commercial.decision import (
    EXTRA_REQUIREMENTS,
    PRO_REGISTER,
    Evidence,
    Policy,
    Scope,
    assess,
    evidence_digest,
)
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.times import utc_ms

CAPABILITIES = (
    "core_portfolio",
    "pro_report",
    "news_metadata",
    "news_summary",
    "news_fulltext_in_analysis",
    "news_quote",
    "news_redistribution",
    "model_route_gpt_oss_20b",
    "model_route_gpt_oss_120b",
    "billing_settlement",
    "scheduled_review",
    "chatgpt",
    "claude",
    "local_mcp",
    "offline_file",
)
CLOCK = "2026-12-31T00:00:00Z"
NOW = utc_ms(CLOCK)
assert NOW is not None
PRODUCT = "1" * 40
MODEL = "2" * 40


def snapshot(*, stale=False):
    body = {
        "schema": "dsi.commercial-rehearsal.v1",
        "at": CLOCK,
        "product_revision": PRODUCT,
        "model_revision": MODEL,
        "audience": "reviewer",
        "region": "synthetic",
        "product_pending_owner": 15,
        "pro_proposals": list(PRO_REGISTER),
        "inferred_authorizations": 0,
        "product_snapshot_requires_refresh": stale,
        "capabilities": [
            {"capability": cap, "product_decision": "pending_owner", "deployment": "unverified", "gates": [{"gate": "verified_scope"}]} for cap in CAPABILITIES
        ],
    }
    return {**body, "digest": digest(body)}


def policy(capability):
    return Policy(Scope(capability, capability, "reviewer", "synthetic", PRODUCT, MODEL, "3" * 64), "product_owner", "hold_if_stale", "release_operator")


def proof(capability, gate, **changes):
    default = Evidence(
        policy(capability).scope, gate, "producer", "reviewer", "product_owner", "reviewed_main", "passed", "support", NOW - 1, NOW + 100, False, "4" * 64
    )
    return replace(default, **changes)


def review(records=(), *, base=None, verified=None):
    base = snapshot() if base is None else base
    if verified is None:
        verified = frozenset(evidence_digest(record) for record in records)
    evidence = tuple(records)
    return assess(
        base,
        snapshot_digest=base["digest"],
        policies=[policy(cap) for cap in (*CAPABILITIES, *EXTRA_REQUIREMENTS)],
        evidence=evidence,
        verified=verified,
        now_ms=NOW,
    )


def states(result):
    return {row.capability: row for row in result.capabilities}


def test_frozen_register_has_fifteen_pending_and_nineteen_separate_proposals():
    baseline = review()
    assert baseline.pending_owner_rows == 15
    assert baseline.inferred_authorizations == 0
    assert len(baseline.pro_register) == 19
    assert len(baseline.capabilities) == 18
    assert all(row.state == "pending" and row.deployment == "unknown" for row in baseline.capabilities)
    base = snapshot()
    base["capabilities"].pop()
    base["digest"] = digest({k: v for k, v in base.items() if k != "digest"})
    with pytest.raises(ValueError, match="launch_snapshot_requires_reconciliation"):
        review(base=base)


@pytest.mark.parametrize(
    ("changes", "reason", "state"),
    [
        ({"expires_ms": NOW}, "expired", "expired"),
        ({"withdrawn": True}, "withdrawn", "blocked"),
        ({"test": "skipped"}, "test_not_passed", "blocked"),
        ({"source": "synthetic"}, "synthetic_only", "blocked"),
        ({"source": "draft"}, "unreviewed_source", "blocked"),
        ({"reviewer": "producer"}, "self_review", "blocked"),
        ({"scope": replace(policy("news_summary").scope, audience="other")}, "wrong_scope", "blocked"),
        ({"scope": replace(policy("news_summary").scope, build_digest="b" * 64)}, "wrong_revision", "blocked"),
    ],
)
def test_bad_optional_evidence_does_not_change_deterministic_readiness(changes, reason, state):
    records = (proof("core_portfolio", "verified_scope"), proof("core_portfolio", "owner"), proof("news_summary", "verified_scope", **changes))
    found = states(review(records))
    assert found["news_summary"].state == state
    assert found["news_summary"].gates[0].reason == reason
    assert found["core_portfolio"].state == "ready_for_human_review"
    assert found["core_portfolio"].deployment == "unknown"
    assert found["news_metadata"].state == "pending"


def test_duplicate_owner_evidence_defer_and_current_reconciliation():
    p = proof("pro_report", "owner")
    assert states(review((p, p)))["pro_report"].state == "conflicting"
    assert states(review((replace(p, disposition="defer"),)))["pro_report"].state == "deferred"
    sources = (p, proof("pro_report", "verified_scope"))
    stale = states(review(sources, base=snapshot(stale=True)))
    assert stale["pro_report"].next_verification == "refresh_product_reconciliation"
    assert states(review(sources, verified=frozenset()))["pro_report"].state == "blocked"


def test_continuation_can_only_satisfy_expansion_after_entry():
    evidence = tuple(proof(cap, gate) for cap in EXTRA_REQUIREMENTS for gate in (*EXTRA_REQUIREMENTS[cap], "owner"))
    actual = states(review(evidence))
    assert actual["expansion"].state == "ready_for_human_review"
    assert actual["pro_report"].state == "pending"
    blocked = states(review(tuple(p for p in evidence if p.scope.capability != "pilot_entry")))
    assert blocked["expansion"].next_verification == "verify_pilot_entry_first"
    assert blocked["professional_delivery"].state == "ready_for_human_review"


def test_ten_thousand_evidence_records_are_order_invariant_and_diagnostics_bounded():
    evidence = [proof("news_quote", "verified_scope", reference=digest(str(i))) for i in range(10_000)]
    verified = frozenset(evidence_digest(record) for record in evidence)
    first = review(evidence, verified=verified)
    Random(331).shuffle(evidence)
    assert first == review(evidence, verified=verified)
    assert states(first)["news_quote"].gates[0].observations == 10_000
    assert len(str(asdict(first))) < 20_000
    with pytest.raises(ValueError, match="launch_evidence_limit"):
        review([*evidence, evidence[0]], verified=verified)


def test_unknown_candidate_build_keeps_owner_handoff_but_cannot_lift_gate():
    cap = "pro_report"
    base = snapshot()
    assigned = replace(policy(cap), scope=replace(policy(cap).scope, build_digest=None))
    record = proof(cap, "verified_scope")
    report = assess(base, snapshot_digest=base["digest"], policies=(assigned,), evidence=(record,), verified=frozenset({evidence_digest(record)}), now_ms=NOW)
    row = states(report)[cap]
    assert row.owner == "product_owner" and row.rollback_owner == "release_operator"
    assert row.gates[0].reason == "build_identity_unverified"
    assert row.state == "blocked" and row.deployment == "unknown"
