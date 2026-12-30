from dataclasses import replace
from json import loads
from pathlib import Path

import pytest

from dsi_intelligence.commercial.subscription import (
    Clearance,
    Event,
    Item,
    Observation,
    Payment,
    Policy,
    Snapshot,
    assess,
    compare,
    replay,
)

END = 1_800_000_000_000
START = END - 20_000
POLICY = Policy("fixture-prices", {"fixture-price": "pro"}, frozenset({"fixture-billing"}), max_grace_ms=2_000)
SCOPE = ("fixture-workspace", "fixture-account")
STATES = {
    "active": ("allowed", "denied", "denied"),
    "trialing": ("allowed", "denied", "denied"),
    "past_due": ("allowed", "denied", "denied"),
    "unpaid": ("denied", "denied", "denied"),
    "paused": ("denied", "denied", "denied"),
    "incomplete": ("pending", "pending", "pending"),
    "incomplete_expired": ("denied", "denied", "denied"),
    "canceled": ("denied", "denied", "denied"),
}


def snapshot(state="active", format="item"):
    scope = (*SCOPE, "fixture-sub")
    return Snapshot(
        *scope,
        state,
        "fixture-prices",
        (Item("licensed-item", "fixture-price", END // 1000, START // 1000) if format == "item" else Item("licensed-item", "fixture-price", None),),
        legacy_end_seconds=END // 1000 if format == "legacy" else None,
        legacy_start_seconds=START // 1000 if format == "legacy" else None,
        payment=Payment(*scope, "licensed-item", "fixture-price", "paid", END, "fixture-invoice", START)
        if state != "incomplete"
        else Payment(*scope, "licensed-item", "fixture-price", "pending", None),
        clearance=Clearance(*scope, "licensed-item", "fixture-price", "trial", "fixture-billing", END - 20_000, END) if state == "trialing" else None,
    )


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("format", ("legacy", "item"))
@pytest.mark.parametrize("offset,index", ((-1, 0), (0, 1), (1, 2)))
def test_states_and_exact_period_boundaries(state, format, offset, index):
    decision = assess(snapshot(state, format), POLICY, END + offset)
    assert decision.status == STATES[state][index]
    assert decision.effective_plan == ("pro" if decision.status == "allowed" else None)


def test_periods_agree_and_never_choose_the_first_matching_line():
    s = snapshot()
    dual = replace(s, legacy_end_seconds=END // 1000, legacy_start_seconds=START // 1000)
    assert assess(dual, POLICY, END - 1).status == "allowed"
    assert assess(replace(dual, legacy_end_seconds=END // 1000 + 1), POLICY, END - 1).reason == "conflicting_periods"
    assert assess(replace(dual, legacy_start_seconds=START // 1000 - 1), POLICY, END - 1).reason == "conflicting_periods"
    assert assess(replace(s, items=(Item("licensed-item", "fixture-price", None),)), POLICY, END - 1).reason == "missing_period"
    multiple = replace(s, items=(Item("another-item", "fixture-price", END // 1000 + 1), *s.items))
    assert assess(multiple, POLICY, END - 1).reason == "ambiguous_item"
    assert assess(replace(multiple, selected_item="licensed-item"), POLICY, END - 1).entitled_until_ms == END
    assert assess(replace(s, mapping_version="old-map"), POLICY, END - 1).status == "pending"
    assert assess(replace(s, items=(Item("licensed-item", "fixture-price", False, START // 1000),)), POLICY, END - 1).reason == "malformed_period"


def test_payment_scope_and_grace_must_be_explicit_and_bounded():
    s = snapshot("past_due")
    grant = Clearance(*SCOPE, s.subscription, "licensed-item", "fixture-price", "grace", "fixture-billing", END, END + 2_000)
    assert assess(replace(s, clearance=grant), POLICY, END).status == "allowed"
    assert assess(replace(s, clearance=grant), POLICY, END + 2_000).status == "denied"
    assert assess(replace(s, clearance=replace(grant, expires_ms=END + 2_001)), POLICY, END).reason == "invalid_clearance"
    assert assess(replace(s, clearance=replace(grant, issuer="untrusted")), POLICY, END).status == "pending"
    assert assess(replace(s, clearance=grant, cancel_at_end=True), POLICY, END).status == "denied"
    assert assess(replace(s, payment=replace(s.payment, account="different")), POLICY, END - 1).reason == "payment_scope_mismatch"
    assert assess(replace(s, payment=replace(s.payment, item="different")), POLICY, END - 1).reason == "payment_scope_mismatch"
    assert assess(replace(s, payment=replace(s.payment, state="failed")), POLICY, END - 1).status == "denied"
    assert assess(replace(s, payment=replace(s.payment, paid_through_ms=END - 2)), POLICY, END - 1).status == "denied"


def test_observations_require_every_separate_surface_and_exact_scope():
    s = snapshot("unpaid")
    decision = assess(s, POLICY, END - 1)
    observed = [Observation(surface, *SCOPE, s.subscription, END - 1, True) for surface in ("middleware", "scheduled_sql", "membership")]
    assert compare(s, decision, observed, END - 1, checkout_reserved=True) == {
        "middleware": "mismatch",
        "scheduled_sql": "mismatch",
        "membership": "mismatch",
        "checkout": "unverified",
    }
    checkout = Observation("checkout", *SCOPE, s.subscription, END - 1, True)
    assert compare(s, decision, [checkout], END - 1, checkout_reserved=True)["checkout"] == "match"
    assert compare(s, decision, [replace(checkout, account="different")], END - 1, checkout_reserved=True)["checkout"] == "unverified"


def test_duplicate_late_reversed_and_replacement_trace():
    old = snapshot()
    paid = Event("paid", "fixture-billing", 1, END - 10, old)
    late_failure = Event("late", "fixture-billing", 2, END - 9, replace(old, state="past_due"))
    recovered = Event("recovered", "fixture-billing", 3, END - 8, old)
    new = snapshot()
    new = replace(new, subscription="replacement", payment=replace(new.payment, subscription="replacement"))
    replacement = Event("switch", "fixture-billing", 4, END - 7, new, replaces=old.subscription)
    reversed_old = Event("old_canceled", "fixture-billing", 5, END - 6, replace(old, state="canceled"))
    assert replay([paid] * 1000, POLICY, SCOPE, END - 1).applied == 1
    result = replay([paid, recovered, late_failure, replacement, reversed_old, paid], POLICY, SCOPE, END - 1)
    assert (result.snapshot, result.applied, result.duplicates, result.reasons) == (
        new,
        3,
        1,
        ("late_event", "replacement_unverified"),
    )
    assert replay([replace(paid, actor="outsider"), paid], POLICY, SCOPE, END - 1).reasons == ("event_scope_denied",)
    assert replay([paid, replace(paid, snapshot=replace(old, state="unpaid"))], POLICY, SCOPE, END - 1).reasons == ("event_id_conflict",)
    assert replay([paid], POLICY, SCOPE, END).decision.status == "denied"


def test_conflicting_account_order_cannot_confirm_paid_service():
    old = snapshot()
    paid = Event("paid", "fixture-billing", 1, END - 10, old)
    conflict = replace(paid, id="conflict", snapshot=replace(old, state="unpaid"))
    result = replay([paid, conflict], POLICY, SCOPE, END - 1)
    assert result.decision.status == "pending"
    assert result.decision.reason == "event_sequence_conflict"


def test_future_invoice_period_never_grants_service_early():
    s = snapshot()
    paid = replace(s.payment, period_start_ms=END - 10_000)
    assert assess(replace(s, payment=paid), POLICY, END - 10_001).reason == "payment_period_not_started"
    assert assess(replace(s, payment=paid), POLICY, END - 10_000).status == "allowed"
    assert assess(replace(s, payment=replace(paid, invoice=None)), POLICY, END - 1).reason == "invoice_period_unverified"
    assert assess(s, POLICY, START - 1).reason == "subscription_period_not_started"
    assert assess(replace(s, payment=replace(paid, period_start_ms=START - 10_000, paid_through_ms=START)), POLICY, START).reason == "invoice_period_disjoint"


def test_late_conflicting_sequence_still_requires_review():
    old = snapshot()
    paid = Event("paid", "fixture-billing", 1, END - 10, old)
    refreshed = Event("refreshed", "fixture-billing", 2, END - 9, old)
    conflict = replace(paid, id="other", snapshot=replace(old, state="unpaid"))
    assert replay([paid, refreshed, conflict], POLICY, SCOPE, END - 1).decision.reason == "event_sequence_conflict"


def test_pinned_observation_differences_are_explicit():
    artifact = loads(Path(__file__).with_name("subscription_website_observed.json").read_text())
    assert artifact["website_revision"] == "cd2ae32530765360e5ebe5626f2a2e4c8bad7a59"
    fixtures = {
        "unpaid": ("unpaid", "legacy", 1_000),
        "initial_payment_expired": ("incomplete_expired", "legacy", 1_000),
        "canceled_control": ("canceled", "legacy", 1_000),
        "period_item_only": ("active", "item", 0),
        "period_legacy_control": ("active", "legacy", 0),
        "active_expiry_without_cancellation": ("active", "legacy", 0),
        "period_end_checkout_boundary": ("active", "legacy", 0),
    }
    assert {row["name"] for row in artifact["observed"]} == fixtures.keys()
    assert len(artifact["observed"]) == len(fixtures)
    mismatches = set()
    for row in artifact["observed"]:
        state, source, offset = fixtures[row["name"]]
        now = END
        subject = snapshot(state, source)
        if offset:
            subject = replace(subject, legacy_end_seconds=(END - offset) // 1000)
        if row["name"] in ("period_item_only", "period_legacy_control", "period_end_checkout_boundary"):
            subject = replace(subject, cancel_at_end=True)
        observations = [
            Observation("middleware", *SCOPE, subject.subscription, now, row["middleware_paid"]),
            Observation("scheduled_sql", *SCOPE, subject.subscription, now, row["scheduled_sql_paid"]),
        ]
        report = compare(subject, assess(subject, POLICY, now), observations, now, checkout_reserved=None)
        assert report["membership"] == report["checkout"] == "unverified"
        assert report["middleware"] == report["scheduled_sql"]
        if report["middleware"] == "mismatch":
            mismatches.add(row["name"])
    assert mismatches == {"unpaid", "initial_payment_expired", "period_item_only", "active_expiry_without_cancellation"}
    by_name = {row["name"]: row for row in artifact["observed"]}
    assert not by_name["period_item_only"]["period_recorded"]
    assert by_name["period_end_checkout_boundary"]["checkout_identity_reserved"]
