"""Offline paid-access oracle. Billing identity, service rights and product observations have separate inputs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from ..core.canonical import MAX_SAFE

Access = Literal["allowed", "denied", "pending"]
Surface = Literal["middleware", "scheduled_sql", "membership", "checkout"]
Comparison = Literal["match", "mismatch", "unverified"]
SURFACES: tuple[Surface, ...] = ("middleware", "scheduled_sql", "membership", "checkout")
PAID_PLANS = ("pro", "plus", "enterprise")


@dataclass(frozen=True)
class Item:
    id: str
    price: str
    period_end_seconds: int | None
    period_start_seconds: int | None = None


@dataclass(frozen=True)
class Payment:
    workspace: str
    account: str
    subscription: str
    item: str
    price: str
    state: Literal["paid", "pending", "failed"]
    paid_through_ms: int | None
    invoice: str | None = None
    period_start_ms: int | None = None


@dataclass(frozen=True)
class Clearance:
    workspace: str
    account: str
    subscription: str
    item: str
    price: str
    kind: Literal["trial", "grace"]
    issuer: str
    starts_ms: int
    expires_ms: int


@dataclass(frozen=True)
class Snapshot:
    workspace: str
    account: str
    subscription: str
    state: str
    mapping_version: str
    items: tuple[Item, ...]
    legacy_end_seconds: int | None = None
    selected_item: str | None = None
    payment: Payment | None = None
    clearance: Clearance | None = None
    cancel_at_end: bool = False
    legacy_start_seconds: int | None = None


@dataclass(frozen=True)
class Policy:
    version: str
    prices: Mapping[str, str]
    verified_issuers: frozenset[str]
    max_grace_ms: int = 0


@dataclass(frozen=True)
class Decision:
    status: Access
    reason: str
    effective_plan: str | None = None
    entitled_until_ms: int | None = None


def _integer(value: object, minimum: int = 0, maximum: int = MAX_SAFE) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _scope(s: Snapshot | Payment | Clearance | Observation) -> tuple[str, str, str]:
    return s.workspace, s.account, s.subscription


def _period(s: Snapshot, item: Item) -> tuple[int, int] | Decision:
    candidates = ((s.legacy_start_seconds, s.legacy_end_seconds), (item.period_start_seconds, item.period_end_seconds))
    periods = []
    for start, end in candidates:
        if start is None and end is None:
            continue
        if start is None or end is None:
            return Decision("pending", "missing_period")
        if not _integer(start, 0, MAX_SAFE // 1000) or not _integer(end, 1, MAX_SAFE // 1000) or start >= end:
            return Decision("pending", "malformed_period")
        periods.append((start * 1000, end * 1000))
    if not periods:
        return Decision("pending", "missing_period")
    if len(set(periods)) != 1:
        return Decision("pending", "conflicting_periods")
    return periods[0]


def _clearance(s: Snapshot, p: Policy, item: Item, kind: Literal["trial", "grace"], start: int, now_ms: int) -> int | Decision:
    c = s.clearance
    if c is None:
        return Decision("pending" if kind == "trial" else "denied", "trial_authority_missing" if kind == "trial" else "paid_access_expired")
    if (
        _scope(c) != _scope(s)
        or (c.item, c.price) != (item.id, item.price)
        or c.kind != kind
        or c.issuer not in p.verified_issuers
        or not _integer(c.starts_ms)
        or not _integer(c.expires_ms, 1)
        or c.starts_ms >= c.expires_ms
    ):
        return Decision("pending", "invalid_clearance")
    if kind == "grace" and (not _integer(p.max_grace_ms, 1) or c.starts_ms != start or c.expires_ms - start > p.max_grace_ms):
        return Decision("pending", "invalid_clearance")
    if now_ms < c.starts_ms:
        return Decision("pending", "clearance_not_effective")
    return c.expires_ms


def assess(s: Snapshot, p: Policy, now_ms: int) -> Decision:
    """Use exclusive UTC millisecond end boundaries. Provider period fields are explicitly seconds."""
    if not _integer(now_ms) or not all(_scope(s)) or type(s.cancel_at_end) is not bool:
        return Decision("pending", "invalid_context")
    if s.state in ("unpaid", "paused", "incomplete_expired", "canceled"):
        return Decision("denied", "collection_state_denied")
    if s.state == "incomplete":
        return Decision("pending", "initial_payment_unverified")
    if s.state not in ("active", "trialing", "past_due"):
        return Decision("pending", "unknown_collection_state")
    if not p.version or s.mapping_version != p.version:
        return Decision("pending", "price_mapping_unverified")

    candidates = [i for i in s.items if i.id == s.selected_item] if s.selected_item is not None else list(s.items)
    if len(candidates) != 1:
        return Decision("pending", "ambiguous_item" if candidates else "missing_item")
    item = candidates[0]
    plan = p.prices.get(item.price)
    if not item.id or not item.price or plan not in PAID_PLANS:
        return Decision("pending", "price_mapping_unverified")
    period = _period(s, item)
    if isinstance(period, Decision):
        return period
    start, end = period
    if now_ms < start:
        return Decision("pending", "subscription_period_not_started")
    if s.cancel_at_end and now_ms >= end:
        return Decision("denied", "scheduled_cancellation_reached")

    if s.state == "trialing":
        trial = _clearance(s, p, item, "trial", end, now_ms)
        if isinstance(trial, Decision):
            return trial
        until = min(end, trial)
    else:
        paid = s.payment
        if paid is None:
            return Decision("pending", "payment_unverified")
        if _scope(paid) != _scope(s) or (paid.item, paid.price) != (item.id, item.price):
            return Decision("pending", "payment_scope_mismatch")
        if paid.state == "failed":
            return Decision("denied", "payment_failed")
        if paid.state != "paid" or not _integer(paid.paid_through_ms, 1):
            return Decision("pending", "payment_unverified")
        if not isinstance(paid.invoice, str) or not paid.invoice or not _integer(paid.period_start_ms):
            return Decision("pending", "invoice_period_unverified")
        assert paid.paid_through_ms is not None
        assert paid.period_start_ms is not None
        if paid.period_start_ms >= paid.paid_through_ms:
            return Decision("pending", "invoice_period_unverified")
        if max(start, paid.period_start_ms) >= min(end, paid.paid_through_ms):
            return Decision("denied", "invoice_period_disjoint")
        if now_ms < paid.period_start_ms:
            return Decision("pending", "payment_period_not_started")
        until = min(end, paid.paid_through_ms)
        if now_ms >= until and s.state == "past_due" and not s.cancel_at_end:
            grace = _clearance(s, p, item, "grace", until, now_ms)
            if isinstance(grace, Decision):
                return grace
            until = grace
    return Decision("allowed", "dated_access", plan, until) if now_ms < until else Decision("denied", "access_expired")


@dataclass(frozen=True)
class Observation:
    surface: Surface
    workspace: str
    account: str
    subscription: str
    at_ms: int
    allowed: bool | None


def compare(
    s: Snapshot,
    decision: Decision,
    observations: Iterable[Observation],
    now_ms: int,
    *,
    checkout_reserved: bool | None = None,
) -> dict[Surface, Comparison]:
    """Checkout reservation is a separately supplied expectation, independent of paid rights."""
    result: dict[Surface, Comparison] = {}
    seen: dict[Surface, set[bool]] = {surface: set() for surface in SURFACES}
    for observation in observations:
        if observation.surface in seen and _scope(observation) == _scope(s) and observation.at_ms == now_ms and type(observation.allowed) is bool:
            seen[observation.surface].add(observation.allowed)
    for surface in SURFACES:
        expected = checkout_reserved if surface == "checkout" else None if decision.status == "pending" else decision.status == "allowed"
        if type(expected) is not bool or len(seen[surface]) != 1:
            result[surface] = "unverified"
        else:
            result[surface] = "match" if expected in seen[surface] else "mismatch"
    return result


@dataclass(frozen=True)
class Event:
    id: str
    actor: str
    sequence: int
    observed_ms: int
    snapshot: Snapshot
    replaces: str | None = None


@dataclass(frozen=True)
class Replay:
    snapshot: Snapshot | None
    decision: Decision
    applied: int
    duplicates: int
    reasons: tuple[str, ...]


def replay(events: Iterable[Event], policy: Policy, account: tuple[str, str], now_ms: int) -> Replay:
    """Event sequence is an independently verified account-wide order, rather than a delivery timestamp."""
    if not _integer(now_ms):
        return Replay(None, Decision("pending", "invalid_context"), 0, 0, ("event_order_unverified",))
    seen: dict[str, Event] = {}
    positions: dict[int, Event] = {}
    reasons: Counter[str] = Counter()
    current: Event | None = None
    applied = duplicates = 0
    for event in events:
        s = event.snapshot
        if not event.id or event.actor not in policy.verified_issuers or _scope(s)[:2] != account or not all(_scope(s)):
            reasons["event_scope_denied"] += 1
        elif not _integer(event.sequence, 1) or not _integer(event.observed_ms) or event.observed_ms > now_ms:
            reasons["event_order_unverified"] += 1
        elif event.id in seen:
            if event == seen[event.id]:
                duplicates += 1
            else:
                reasons["event_id_conflict"] += 1
        else:
            seen[event.id] = event
            first = positions.setdefault(event.sequence, event)
            if (first.snapshot, first.replaces, first.observed_ms) != (s, event.replaces, event.observed_ms):
                reasons["event_sequence_conflict"] += 1
            elif current is not None and (event.sequence <= current.sequence or event.observed_ms < current.observed_ms):
                reasons["late_event"] += 1
            elif (
                current is not None
                and s.subscription != current.snapshot.subscription
                and (event.replaces != current.snapshot.subscription or assess(s, policy, event.observed_ms).status != "allowed")
            ):
                reasons["replacement_unverified"] += 1
            else:
                current = event
                applied += 1
    snapshot = current.snapshot if current is not None else None
    decision = assess(snapshot, policy, now_ms) if snapshot is not None else Decision("pending", "no_verified_snapshot")
    for reason in ("event_id_conflict", "event_sequence_conflict"):
        if reasons[reason]:
            decision = Decision("pending", reason)
            break
    return Replay(snapshot, decision, applied, duplicates, tuple(sorted(reasons)))
