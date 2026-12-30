"""Offline refund replay against provided captures, permissions and reviewed policy."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Literal

from ..core.kit import is_int

DAY_MS = 86_400_000
CURRENCY = re.compile(r"[A-Z]{3}")
SUPPORT_EVENTS = ("request", "retry", "audit_failed")
PROVIDER_EFFECTS = ("accepted", "pending", "settled")
PROVIDER_AMOUNT_EVENTS = (*PROVIDER_EFFECTS, "failed")
NEXT = {
    "requested": ("accepted", "pending", "unknown", "failed", "settled"),
    "accepted": ("pending", "unknown", "failed", "settled"),
    "pending": ("unknown", "failed", "settled"),
    "unknown": ("accepted", "pending", "failed", "settled", "reconciled_absent"),
    "retryable": PROVIDER_AMOUNT_EVENTS,
    "failed": (),
    "settled": (),
}


@dataclass(frozen=True)
class Payment:
    workspace: str
    account: str
    order: str
    invoice: str
    id: str
    currency: str
    captured_minor: int
    captured_ms: int
    market: str
    disputed: bool = False


@dataclass(frozen=True)
class Intent:
    id: str
    key: str
    workspace: str
    account: str
    order: str
    invoice: str
    payment: str
    currency: str
    amount_minor: int
    market: str


@dataclass(frozen=True)
class Policy:
    market: str
    reviewer: str
    starts_at_ms: int
    expires_at_ms: int
    days: int
    timezone: str
    inclusive: bool


@dataclass(frozen=True)
class Event:
    id: str
    sequence: int
    at_ms: int
    kind: str
    intent: Intent
    actor: str
    provider_ref: str | None = None
    audit_complete: bool = True
    observed_amount_minor: int | None = None
    observed_currency: str | None = None


@dataclass(frozen=True)
class Operation:
    intent: Intent
    state: str
    sequence: int
    at_ms: int
    attempts: int = 1
    provider_ref: str | None = None
    audit_complete: bool = True


@dataclass(frozen=True)
class Replay:
    operations: tuple[Operation, ...]
    settled: tuple[tuple[str, int], ...]
    duplicates: int
    reasons: tuple[str, ...]
    disputed_evidence: tuple[tuple[str, str, str, str, str], ...] = ()


def _scope(x: Intent | Payment | Invoice) -> tuple[str, str, str, str, str]:
    return x.workspace, x.account, x.order, x.invoice, x.currency


def eligibility(intent: Intent, payment: Payment, policy: Policy | None, at_ms: int, verified_reviewers: frozenset[str]) -> str:
    """Apply one supplied policy for elapsed UTC days. Ambiguous local-calendar rules require review."""
    if (
        not all(_scope(intent))
        or _scope(intent) != _scope(payment)
        or intent.payment != payment.id
        or intent.market != payment.market
        or not CURRENCY.fullmatch(intent.currency)
    ):
        return "payment_scope_mismatch"
    if not is_int(intent.amount_minor, 1) or not is_int(payment.captured_minor, 1):
        return "minor_units_unverified"
    if intent.amount_minor > payment.captured_minor:
        return "refundable_balance_exceeded"
    if not is_int(at_ms, 0) or not is_int(payment.captured_ms, 0) or payment.captured_ms > at_ms:
        return "capture_unverified"
    if payment.disputed is not False:
        return "payment_disputed"
    if (
        policy is None
        or policy.market != intent.market
        or not intent.market
        or policy.reviewer not in verified_reviewers
        or not is_int(policy.starts_at_ms, 0)
        or not is_int(policy.expires_at_ms, 0)
        or not policy.starts_at_ms <= at_ms < policy.expires_at_ms
        or policy.timezone != "UTC"
        or not is_int(policy.days, 1)
        or type(policy.inclusive) is not bool
    ):
        return "policy_unverified"
    elapsed = at_ms - payment.captured_ms
    cutoff = policy.days * DAY_MS
    return "eligible" if elapsed < cutoff or (elapsed == cutoff and policy.inclusive) else "outside_window"


def _transition(before: Operation, event: Event, provider_refs: Mapping[str, str]) -> Operation | str:
    if before.intent != event.intent:
        return "intent_binding_changed"
    if event.sequence == before.sequence:
        return "event_sequence_conflict"
    if event.sequence < before.sequence or event.at_ms < before.at_ms:
        return "late_event"
    if event.kind in PROVIDER_AMOUNT_EVENTS and (
        not is_int(event.observed_amount_minor, 1)
        or event.observed_amount_minor != before.intent.amount_minor
        or event.observed_currency != before.intent.currency
    ):
        return "provider_amount_unverified"
    audit = before.audit_complete and event.audit_complete
    next_state = event.kind
    attempts = before.attempts
    ref = before.provider_ref
    if event.kind == "audit_failed":
        return replace(before, sequence=event.sequence, at_ms=event.at_ms, audit_complete=False)
    if event.kind == "retry":
        if before.state != "retryable":
            return "reconciliation_required"
        if not event.audit_complete:
            return "audited_intent_required"
        if event.provider_ref is not None:
            return "provider_reference_conflict"
        next_state, attempts = "requested", attempts + 1
    elif event.kind not in NEXT[before.state]:
        return "unverified_transition"
    elif event.kind == "reconciled_absent":
        if ref is not None or event.provider_ref is not None:
            return "provider_reference_conflict"
        next_state = "retryable"
    elif event.kind in PROVIDER_AMOUNT_EVENTS:
        if event.kind == "failed" and ref is None and event.provider_ref is None and before.state == "requested":
            return Operation(event.intent, next_state, event.sequence, event.at_ms, attempts, ref, audit)
        ref = event.provider_ref
        if not ref or (before.provider_ref is not None and before.provider_ref != ref) or provider_refs.get(ref, event.intent.id) != event.intent.id:
            return "provider_reference_conflict"
    elif event.provider_ref is not None and event.provider_ref != ref:
        return "provider_reference_conflict"
    return Operation(event.intent, next_state, event.sequence, event.at_ms, attempts, ref, audit)


def replay(
    events: Iterable[Event],
    payments: Iterable[Payment],
    *,
    policy: Policy | None,
    now_ms: int,
    authorized_support: frozenset[str],
    verified_provider: frozenset[str],
    verified_reviewers: frozenset[str],
) -> Replay:
    """Replay authenticated synthetic observations. Unknown outcomes keep the original amount reserved."""
    captured: dict[str, Payment] = {}
    ambiguous: set[str] = set()
    for payment in payments:
        if payment.id in captured:
            ambiguous.add(payment.id)
        captured[payment.id] = payment
    seen: dict[str, Event] = {}
    operations: dict[str, Operation] = {}
    keys: dict[str, str] = {}
    refs: dict[str, str] = {}
    reserved: Counter[str] = Counter()
    duplicates = 0
    reasons: set[str] = set()
    disputed_evidence: set[tuple[str, str, str, str, str]] = set()
    for e in events:
        permitted = authorized_support if e.kind in SUPPORT_EVENTS else verified_provider
        if not e.actor or e.actor not in permitted:
            reasons.add("permission_denied")
            continue
        if not e.id or not is_int(e.sequence, 1) or not is_int(e.at_ms, 0) or not is_int(now_ms, e.at_ms) or type(e.audit_complete) is not bool:
            reasons.add("event_unverified")
            continue
        if e.id in seen:
            if seen[e.id] == e:
                duplicates += 1
            else:
                reasons.add("event_id_conflict")
                disputed_evidence.update((_scope(e.intent), _scope(seen[e.id].intent)))
            continue
        seen[e.id] = e
        intent = e.intent
        before = operations.get(intent.id)
        if e.kind == "request":
            selected_payment = captured.get(intent.payment)
            if before is not None:
                reasons.add("reconciliation_required" if before.intent == intent else "intent_binding_changed")
                continue
            if not intent.id or not intent.key or e.provider_ref is not None or not e.audit_complete:
                reasons.add("audited_intent_required")
                continue
            if intent.key in keys:
                reasons.add("idempotency_key_reused")
                continue
            if selected_payment is None or intent.payment in ambiguous:
                reasons.add("capture_unverified")
                continue
            allowed = eligibility(intent, selected_payment, policy, e.at_ms, verified_reviewers)
            if allowed != "eligible":
                reasons.add(allowed)
                continue
            if intent.amount_minor > selected_payment.captured_minor - reserved[selected_payment.id]:
                reasons.add("refundable_balance_exceeded")
                continue
            reserved[selected_payment.id] += intent.amount_minor
            keys[intent.key] = intent.id
            operations[intent.id] = Operation(intent, "requested", e.sequence, e.at_ms)
            continue
        if before is None:
            del seen[e.id]
            reasons.add("intent_unverified")
            continue
        if e.kind == "retry" and _scope(before.intent) in disputed_evidence:
            reasons.add("reconciliation_required")
            continue
        after = _transition(before, e, refs)
        if isinstance(after, str):
            reasons.add(after)
            if e.kind in PROVIDER_AMOUNT_EVENTS and after in (
                "provider_reference_conflict",
                "intent_binding_changed",
                "event_sequence_conflict",
                "provider_amount_unverified",
            ):
                disputed_evidence.update((_scope(intent), _scope(before.intent)))
                if e.provider_ref is not None and e.provider_ref in refs:
                    disputed_evidence.add(_scope(operations[refs[e.provider_ref]].intent))
            if before.state == "retryable" and e.kind in PROVIDER_EFFECTS and after == "late_event":
                disputed_evidence.add(_scope(before.intent))
            continue
        operations[intent.id] = after
        if after.provider_ref is not None:
            refs[after.provider_ref] = intent.id
        if before.state != "failed" and after.state == "failed":
            reserved[intent.payment] -= intent.amount_minor
    ordered = tuple(operations[k] for k in sorted(operations))
    settled: Counter[str] = Counter()
    for op in ordered:
        if op.state == "settled" and _scope(op.intent) not in disputed_evidence:
            settled[op.intent.currency] += op.intent.amount_minor
    return Replay(ordered, tuple(sorted(settled.items())), duplicates, tuple(sorted(reasons)), tuple(sorted(disputed_evidence)))


@dataclass(frozen=True)
class Invoice:
    workspace: str
    account: str
    order: str
    invoice: str
    currency: str
    subtotal_minor: int
    tax_minor: int | None
    prepayment_credit_minor: int
    total_due_minor: int


@dataclass(frozen=True)
class Reconciliation:
    status: Literal["matched", "unverified"]
    reason: str
    captured_minor: int | None = None
    pending_minor: int | None = None
    refunded_minor: int | None = None
    net_minor: int | None = None
    audit_complete: bool | None = None


def reconcile_invoice(invoice: Invoice, payments: Iterable[Payment], report: Replay) -> Reconciliation:
    """A prepayment invoice credit reduces amount due. Pending refunds do not reduce cash already captured."""
    amounts = invoice.subtotal_minor, invoice.tax_minor, invoice.prepayment_credit_minor, invoice.total_due_minor
    if any(not is_int(n, 0) for n in amounts) or not CURRENCY.fullmatch(invoice.currency):
        return Reconciliation("unverified", "minor_units_unverified")
    assert invoice.tax_minor is not None
    if invoice.subtotal_minor + invoice.tax_minor - invoice.prepayment_credit_minor != invoice.total_due_minor:
        return Reconciliation("unverified", "invoice_total_mismatch")
    if _scope(invoice) in report.disputed_evidence:
        return Reconciliation("unverified", "refund_evidence_conflict")
    captured: dict[str, int] = {}
    for payment in payments:
        if _scope(invoice) != _scope(payment) or not is_int(payment.captured_minor, 1) or payment.disputed is not False:
            return Reconciliation("unverified", "payment_scope_mismatch")
        if payment.id in captured:
            return Reconciliation("unverified", "duplicate_payment")
        captured[payment.id] = payment.captured_minor
    if sum(captured.values()) != invoice.total_due_minor:
        return Reconciliation("unverified", "paid_total_unreconciled")
    pending: Counter[str] = Counter()
    settled: Counter[str] = Counter()
    audit_complete = True
    for op in report.operations:
        if op.intent.invoice != invoice.invoice:
            continue
        if _scope(invoice) != _scope(op.intent) or op.intent.payment not in captured:
            return Reconciliation("unverified", "refund_payment_unmatched")
        audit_complete = audit_complete and op.audit_complete
        if op.state == "failed":
            continue
        counters = settled if op.state == "settled" else pending
        counters[op.intent.payment] += op.intent.amount_minor
    if any(settled[p] + pending[p] > n for p, n in captured.items()):
        return Reconciliation("unverified", "refund_total_exceeds_capture")
    refunded = sum(settled.values())
    return Reconciliation(
        "matched",
        "cash_reconciled",
        invoice.total_due_minor,
        sum(pending.values()),
        refunded,
        invoice.total_due_minor - refunded,
        audit_complete,
    )
