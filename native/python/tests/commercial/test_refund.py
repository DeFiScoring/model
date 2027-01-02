from dataclasses import replace
from json import loads
from pathlib import Path

import pytest

from dsi_intelligence.commercial.refund import (
    DAY_MS,
    PROVIDER_AMOUNT_EVENTS,
    Event,
    Intent,
    Invoice,
    Payment,
    Policy,
    eligibility,
    reconcile_invoice,
    replay,
)

PAID = 1_800_000_000_000
NOW = PAID + 13 * DAY_MS
SCOPE = ("fixture-workspace", "fixture-account")
PAYMENT = Payment(*SCOPE, "order.older", "invoice.older", "pay.older", "XTS", 100, PAID, "fixture-market")
OTHER = replace(PAYMENT, order="order.new", invoice="invoice.new", id="pay.new", captured_ms=PAID + DAY_MS)
POLICY = Policy("fixture-market", "fixture-finance", PAID - DAY_MS, PAID + 30 * DAY_MS, 14, "UTC", False)
INTENT = Intent("refund.one", "key.one", *SCOPE, "order.older", "invoice.older", PAYMENT.id, "XTS", 35, "fixture-market")


def event(seq, kind, *, intent=INTENT, actor=None, ref=None, audit=True):
    return Event(
        f"fixture-event.{seq}",
        seq,
        NOW + seq,
        kind,
        intent,
        actor or ("support" if kind in ("request", "retry", "audit_failed") else "provider-fixture"),
        ref,
        audit,
        intent.amount_minor if kind in PROVIDER_AMOUNT_EVENTS else None,
        intent.currency if kind in PROVIDER_AMOUNT_EVENTS else None,
    )


def run(events, payments=(PAYMENT, OTHER)):
    return replay(
        events,
        payments,
        policy=POLICY,
        now_ms=NOW + 100,
        authorized_support=frozenset({"support"}),
        verified_provider=frozenset({"provider-fixture"}),
        verified_reviewers=frozenset({"fixture-finance"}),
    )


@pytest.mark.parametrize(("day", "expected"), ((13, "eligible"), (14, "outside_window"), (15, "outside_window")))
def test_reviewed_utc_policy_has_an_explicit_boundary(day, expected):
    end = PAID + day * DAY_MS
    assert eligibility(INTENT, PAYMENT, POLICY, end, frozenset({"fixture-finance"})) == expected
    assert eligibility(INTENT, PAYMENT, None, end, frozenset()) == "policy_unverified"
    assert eligibility(INTENT, PAYMENT, replace(POLICY, timezone="unreviewed"), end, frozenset({"fixture-finance"})) == "policy_unverified"
    if day == 14:
        assert eligibility(INTENT, PAYMENT, replace(POLICY, inclusive=True), end, frozenset({"fixture-finance"})) == "eligible"


def test_timeout_requires_provider_reconciliation_before_stable_retry():
    r = run([event(1, "request"), event(2, "unknown"), event(3, "retry")])
    assert (r.operations[0].state, r.operations[0].attempts, r.reasons) == ("unknown", 1, ("reconciliation_required",))
    r = run(
        [
            event(1, "request"),
            event(2, "unknown"),
            event(3, "reconciled_absent"),
            event(4, "retry"),
            event(5, "accepted", ref="provider.one"),
            event(6, "pending", ref="provider.one"),
        ]
    )
    assert (r.operations[0].state, r.operations[0].attempts, r.settled) == ("pending", 2, ())


def test_replay_one_thousand_retries_and_multiple_partial_payments():
    request, lost, absent, retry = [event(i, k) for i, k in enumerate(("request", "unknown", "reconciled_absent", "retry"), 1)]
    completed = event(5, "settled", ref="provider.one")
    second = replace(INTENT, id="refund.two", key="key.two", amount_minor=65)
    separate = replace(INTENT, id="refund.new", key="key.new", payment=OTHER.id, invoice=OTHER.invoice, order=OTHER.order, amount_minor=10)
    r = run(
        [
            request,
            lost,
            absent,
            retry,
            *([retry] * 1000),
            completed,
            completed,
            event(6, "request", intent=second),
            event(7, "settled", intent=second, ref="provider.two"),
            event(8, "request", intent=separate),
            event(9, "settled", intent=separate, ref="provider.new"),
        ]
    )
    assert r.duplicates == 1001 and r.reasons == ()
    assert r.settled == (("XTS", 110),)
    assert next(op for op in r.operations if op.intent.id == INTENT.id).attempts == 2


def test_retries_charge_association_and_caps_fail_closed():
    too_much = replace(INTENT, id="refund.two", key="key.two", amount_minor=66)
    crossed = replace(INTENT, id="refund.crossed", key="key.crossed", account="wrong")
    mismatch = replace(INTENT, id="refund.currency", key="key.currency", currency="XOT")
    reused = replace(INTENT, id="refund.reused")
    r = run(
        [
            event(1, "request"),
            event(2, "pending", ref="provider.one"),
            event(3, "request", intent=too_much),
            event(4, "request", intent=crossed),
            event(5, "request", intent=mismatch),
            event(6, "request", intent=reused),
            event(7, "settled", actor="outsider", ref="provider.one"),
        ]
    )
    assert r.settled == ()
    assert r.reasons == ("idempotency_key_reused", "payment_scope_mismatch", "permission_denied", "refundable_balance_exceeded")
    assert run([event(1, "request")], (replace(PAYMENT, disputed=True),)).reasons == ("payment_disputed",)
    assert run([event(1, "request")], (replace(PAYMENT, market="different"),)).reasons == ("payment_scope_mismatch",)


def test_late_pending_and_audit_failure_cannot_undo_settlement():
    r = run([event(1, "request"), event(5, "settled", ref="provider.one", audit=False), event(4, "pending", ref="provider.one"), event(6, "audit_failed")])
    assert r.operations[0].state == "settled"
    assert not r.operations[0].audit_complete
    assert r.settled == (("XTS", 35),) and r.reasons == ("late_event",)


def test_invoice_reconciles_integer_credits_partial_captures_and_settlement():
    bill = Invoice(*SCOPE, PAYMENT.order, PAYMENT.invoice, "XTS", 105, 15, 20, 100)
    split = replace(PAYMENT, captured_minor=60)
    part = replace(PAYMENT, id="payment.part", captured_minor=40)
    report = run([event(1, "request"), event(2, "settled", ref="provider.one")], (split, part))
    result = reconcile_invoice(bill, (split, part), report)
    assert (result.status, result.captured_minor, result.pending_minor, result.refunded_minor, result.net_minor) == ("matched", 100, 0, 35, 65)
    assert reconcile_invoice(replace(bill, total_due_minor=101), (split, part), report).reason == "invoice_total_mismatch"
    assert reconcile_invoice(bill, (split, split), report).reason == "duplicate_payment"
    assert reconcile_invoice(replace(bill, tax_minor=None), (split, part), report).reason == "minor_units_unverified"
    assert reconcile_invoice(replace(bill, tax_minor=True), (split, part), report).reason == "minor_units_unverified"
    assert reconcile_invoice(bill, (split,), report).reason == "paid_total_unreconciled"


def test_full_settlement_then_later_dispute_requires_review():
    full = replace(INTENT, amount_minor=PAYMENT.captured_minor)
    settlement = event(2, "settled", intent=full, ref="provider.full")
    report = run([event(1, "request", intent=full), settlement, settlement])
    bill = Invoice(*SCOPE, PAYMENT.order, PAYMENT.invoice, "XTS", 100, 0, 0, 100)
    assert reconcile_invoice(bill, (PAYMENT,), report).net_minor == 0
    result = reconcile_invoice(bill, (replace(PAYMENT, disputed=True),), report)
    assert result.status == "unverified" and result.net_minor is None


def test_lost_reply_and_recovered_settlement_do_not_trigger_second_attempt():
    settled = event(5, "settled", ref="provider.one")
    report = run([settled, event(1, "request"), event(2, "unknown"), event(3, "retry"), settled])
    assert report.reasons == ("intent_unverified", "reconciliation_required")
    assert report.settled == (("XTS", 35),) and report.operations[0].attempts == 1


def test_reconciled_retry_requires_its_own_audit_entry():
    report = run([event(1, "request"), event(2, "unknown"), event(3, "reconciled_absent"), event(4, "retry", audit=False)])
    assert report.reasons == ("audited_intent_required",)
    assert report.operations[0].attempts == 1 and report.operations[0].state == "retryable"


def test_settlement_without_observed_amount_and_currency_cannot_confirm_a_refund():
    r = run([event(1, "request"), Event("settlement", 2, NOW + 2, "settled", INTENT, "provider-fixture", "provider.one")])
    assert r.settled == ()
    assert r.reasons == ("provider_amount_unverified",)


@pytest.mark.parametrize("changes", ({"observed_amount_minor": 36}, {"observed_currency": "XOT"}, {"observed_amount_minor": True}))
def test_provider_amount_conflict_blocks_invoice_reconciliation(changes):
    bill = Invoice(*SCOPE, PAYMENT.order, PAYMENT.invoice, "XTS", 100, 0, 0, 100)
    settlement = replace(event(2, "settled", ref="provider.one"), **changes)
    r = run([event(1, "request"), settlement])
    assert r.settled == ()
    assert reconcile_invoice(bill, (PAYMENT,), r).reason == "refund_evidence_conflict"


def test_conflicting_redelivery_does_not_confirm_a_cash_total():
    bill = Invoice(*SCOPE, PAYMENT.order, PAYMENT.invoice, "XTS", 100, 0, 0, 100)
    settled = event(2, "settled", ref="provider.one", audit=False)
    good = run([event(1, "request"), settled, settled])
    assert good.duplicates == 1
    result = reconcile_invoice(bill, (PAYMENT,), good)
    assert (result.refunded_minor, result.audit_complete) == (35, False)
    disputed = run([event(1, "request"), settled, replace(settled, observed_amount_minor=36)])
    assert disputed.settled == ()
    assert reconcile_invoice(bill, (PAYMENT,), disputed).reason == "refund_evidence_conflict"


def test_lost_reply_after_known_acceptance_cannot_be_reconciled_as_absent():
    accepted = event(2, "accepted", ref="provider.one")
    r = run([event(1, "request"), accepted, event(3, "unknown"), event(4, "reconciled_absent"), event(5, "retry"), event(6, "settled", ref="provider.one")])
    assert (r.operations[0].attempts, r.settled) == (1, (("XTS", 35),))
    assert r.reasons == ("provider_reference_conflict", "reconciliation_required")


def test_provider_acceptance_supersedes_absence_before_retry():
    r = run([event(1, "request"), event(2, "unknown"), event(3, "reconciled_absent"), event(4, "accepted", ref="provider.one"), event(5, "retry")])
    assert (r.operations[0].state, r.operations[0].attempts, r.reasons) == ("accepted", 1, ("reconciliation_required",))


def test_conflicting_late_acceptance_pauses_a_retry():
    late = replace(event(2, "accepted", ref="provider.one"), id="late-acceptance")
    r = run([event(1, "request"), event(2, "unknown"), event(3, "reconciled_absent"), late, event(4, "retry")])
    assert r.operations[0].attempts == 1
    assert r.reasons == ("late_event", "reconciliation_required")


def test_unbound_failure_does_not_release_an_accepted_reservation():
    new = replace(INTENT, id="refund.two", key="key.two", amount_minor=66)
    r = run([event(1, "request"), event(2, "accepted", ref="provider.one"), event(3, "failed"), event(4, "request", intent=new)])
    assert len(r.operations) == 1 and r.operations[0].state == "accepted"
    assert r.reasons == ("provider_reference_conflict", "refundable_balance_exceeded")


def test_pinned_refund_helper_observation_requires_reconciled_retry():
    artifact = loads(Path(__file__).with_name("refund_website_observed.json").read_text())
    assert artifact["website_revision"] == "cd2ae32530765360e5ebe5626f2a2e4c8bad7a59"
    assert artifact["observed"] == {"idempotency_header_present": False}
    report = run([event(1, "request"), event(2, "unknown"), event(3, "retry")])
    assert report.reasons == ("reconciliation_required",) and report.settled == ()
