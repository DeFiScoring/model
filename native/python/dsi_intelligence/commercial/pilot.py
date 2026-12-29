"""Audit preregistered commercial evidence and exact cohort contribution offline."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from typing import Literal

from ..core.canonical import digest
from ..core.kit import is_digest, is_int

WEEK_MS = 604_800_000
SCENARIOS = ("low", "central", "high")
COSTS = ("setup", "licence", "provider", "storage", "replay", "rendering", "human_review", "support")
KINDS = frozenset({"scope", "eligible", "review", "download", "failed", "reminder", "support", "continued", "withdrawn", "excluded", "canceled", "dropout"})
CURRENCY = re.compile(r"[A-Z]{3}")
Basis = Literal["synthetic", "proposed", "actual"]


@dataclass(frozen=True)
class Study:
    id: str
    job: str
    basis: Basis
    currency: str
    weeks: int
    starts_ms: int
    minimum_cell: int
    maximum_support_minutes_per_completion: int
    rights_verified: bool
    service_verified: bool


@dataclass(frozen=True)
class Event:
    id: str
    org: str
    week: int
    kind: str
    observed_ms: int
    buyer: str | None = None
    review: str | None = None
    evidence: str | None = None
    disposition: str | None = None
    retrievable: bool | None = None
    assisted: bool | None = None
    payment: str | None = None
    minutes: int = 0


@dataclass(frozen=True)
class Payment:
    id: str
    org: str
    currency: str
    state: Literal["settled", "pending", "failed"]
    recognized_minor: int
    credits_minor: int
    refunds_minor: int
    charges_minor: int
    kind: Literal["initial", "continuation"]
    observed_ms: int


@dataclass(frozen=True)
class Cost:
    scenario: str
    category: str
    currency: str
    minor: int | None


def record_digest(study: Study, record: Event | Payment | Cost) -> str:
    """Bind the normalized record to its frozen job, cohort basis and measurement policy."""
    return digest(["dsi.commercial-pilot.v1", list(astuple(study)), type(record).__name__, list(astuple(record))])


@dataclass(frozen=True)
class Ratio:
    numerator: int
    denominator: int


@dataclass(frozen=True)
class Metrics:
    independent_buyers: int
    teams_with_four_eligible_weeks: int
    paid_continuations: int
    eligible_weeks: int
    completions: int
    repeat_orgs: Ratio
    assisted_quality: Ratio | None
    unassisted_quality: Ratio | None
    assisted_return: Ratio | None
    unassisted_return: Ratio | None
    withdrawals: int
    dropouts: int
    failed_attempts: int
    reminders: int
    support_touches: int
    support_minutes: int


@dataclass(frozen=True)
class Economics:
    scenario: str
    currency: str
    period_weeks: int
    recognized_minor: int
    payment_charges_minor: int
    recurring_minor: int
    setup_minor: int
    cost_per_completion: Ratio
    workspace_contribution: Ratio


@dataclass(frozen=True)
class Assessment:
    basis: Basis
    recommendation: Literal["continue", "narrow", "stop", "insufficient_evidence"] = "insufficient_evidence"
    reasons: tuple[str, ...] = ()
    metrics: Metrics | None = None
    economics: tuple[Economics, ...] = ()


def _payment_valid(p: Payment, study: Study) -> bool:
    return (
        bool(p.id and p.org)
        and p.currency == study.currency
        and p.state in ("settled", "pending", "failed")
        and p.kind in ("initial", "continuation")
        and is_int(p.observed_ms, study.starts_ms)
        and p.observed_ms < study.starts_ms + (study.weeks + 1) * WEEK_MS
        and all(is_int(n, 0) for n in (p.recognized_minor, p.credits_minor, p.refunds_minor, p.charges_minor))
        and p.credits_minor + p.refunds_minor <= p.recognized_minor
    )


def _economics(study: Study, costs: Iterable[Cost], money: Iterable[Payment], completed: int, organizations: int) -> tuple[Economics, ...]:
    rates: dict[tuple[str, str], int] = {}
    for c in costs:
        key = c.scenario, c.category
        if key in rates or c.scenario not in SCENARIOS or c.category not in COSTS or c.currency != study.currency or not is_int(c.minor, 0):
            return ()
        assert c.minor is not None
        rates[key] = c.minor
    if len(rates) != len(SCENARIOS) * len(COSTS):
        return ()
    net, charges = 0, 0
    for p in money:
        net += p.recognized_minor - p.credits_minor - p.refunds_minor
        charges += p.charges_minor
    scenarios = []
    for scenario in SCENARIOS:
        recurring = sum(rates[scenario, category] for category in COSTS if category != "setup")
        cost = recurring + charges
        scenarios.append(
            Economics(
                scenario,
                study.currency,
                study.weeks,
                net,
                charges,
                recurring,
                rates[scenario, "setup"],
                Ratio(cost, completed),
                Ratio(net - cost, organizations),
            )
        )
    return tuple(scenarios)


def _study_valid(s: Study) -> bool:
    return (
        bool(s.id and s.job)
        and s.basis in ("synthetic", "proposed", "actual")
        and CURRENCY.fullmatch(s.currency) is not None
        and is_int(s.weeks, 4)
        and is_int(s.starts_ms, 0)
        and is_int(s.minimum_cell, 3)
        and is_int(s.maximum_support_minutes_per_completion, 0)
        and type(s.rights_verified) is bool
        and type(s.service_verified) is bool
    )


def assess(
    study: Study,
    events: Iterable[Event],
    payments: Iterable[Payment],
    costs: Iterable[Cost],
    *,
    verified: frozenset[str],
) -> Assessment:
    """A positive recommendation is a cohort-specific advisory result, never offer or pilot authorization."""
    if not _study_valid(study):
        return Assessment(study.basis, reasons=("study_unverified",))
    if study.basis == "proposed":
        return Assessment(study.basis, reasons=("proposal_has_no_outcomes",))
    by_id: dict[str, Event] = {}
    for e in events:
        if (
            not e.id
            or not e.org
            or e.kind not in KINDS
            or not is_int(e.week, 0)
            or e.week > study.weeks
            or not is_int(e.minutes, 0)
            or not is_int(e.observed_ms, study.starts_ms)
            or (e.observed_ms - study.starts_ms) // WEEK_MS != e.week
        ):
            return Assessment(study.basis, reasons=("event_unverified",))
        if e.id in by_id:
            if by_id[e.id] != e:
                return Assessment(study.basis, reasons=("event_id_conflict",))
            continue
        if record_digest(study, e) not in verified:
            return Assessment(study.basis, reasons=("record_unverified",))
        by_id[e.id] = e
    by_payment: dict[str, Payment] = {}
    for p in payments:
        if not _payment_valid(p, study) or (p.id in by_payment and p != by_payment[p.id]):
            return Assessment(study.basis, reasons=("payment_unverified",))
        if record_digest(study, p) not in verified:
            return Assessment(study.basis, reasons=("record_unverified",))
        by_payment[p.id] = p

    records = by_id.values()
    withdrawn = {e.org for e in records if e.kind == "withdrawn"}
    dropouts = {e.org for e in records if e.kind == "dropout"}
    cutoffs: dict[str, int] = {}
    for e in records:
        if e.kind in ("dropout", "canceled"):
            cutoffs[e.org] = min(cutoffs.get(e.org, study.weeks), e.week)
    excluded = {(e.org, e.week) for e in records if e.kind == "excluded"}
    eligible: dict[tuple[str, int], bool] = {}
    for e in records:
        scope = e.org, e.week
        if e.kind != "eligible" or e.org in withdrawn or scope in excluded or e.week >= cutoffs.get(e.org, study.weeks):
            continue
        if type(e.assisted) is not bool or eligible.get(scope, e.assisted) != e.assisted:
            return Assessment(study.basis, reasons=("eligibility_conflict",))
        eligible[scope] = e.assisted
    weeks = Counter(org for org, _ in eligible)
    if study.basis == "actual" and len(weeks) < study.minimum_cell:
        return Assessment(study.basis, reasons=("small_cohort_suppressed",))

    review_keys: dict[str, tuple[str, int, str, str]] = {}
    accepted: set[tuple[str, int]] = set()
    completions: set[tuple[str, int]] = set()
    buyers: dict[str, set[str]] = {}
    paid_orgs: set[str] = set()
    linked = {p.id for p in by_payment.values() if p.org in weeks and p.kind == "initial" and p.state == "settled"}
    support_minutes = 0
    support_touches = reminders = failures = 0
    for e in records:
        if e.org not in weeks:
            continue
        if e.kind == "scope" and e.buyer and is_digest(e.evidence):
            buyers.setdefault(e.org, set()).add(e.buyer)
        elif e.kind == "review" and (e.org, e.week) in eligible:
            if not e.review or not is_digest(e.evidence) or e.retrievable is not True or e.disposition not in ("accepted", "refer", "abstain"):
                continue
            identity = e.org, e.week, e.evidence, e.disposition
            if e.review in review_keys and review_keys[e.review] != identity:
                return Assessment(study.basis, reasons=("review_identity_conflict",))
            review_keys[e.review] = identity
            completions.add((e.org, e.week))
            if e.disposition == "accepted":
                accepted.add((e.org, e.week))
        elif e.kind == "continued" and e.week == study.weeks and e.org not in cutoffs:
            p = by_payment.get(e.payment or "")
            if p is None or p.org != e.org or p.kind != "continuation" or not study.starts_ms + study.weeks * WEEK_MS <= p.observed_ms <= e.observed_ms:
                return Assessment(study.basis, reasons=("continuation_payment_unverified",))
            if p.state == "settled" and p.recognized_minor > p.credits_minor + p.refunds_minor:
                paid_orgs.add(e.org)
                linked.add(p.id)
        elif e.kind == "support":
            support_touches += 1
            support_minutes += e.minutes
        elif e.kind == "reminder":
            reminders += 1
        elif e.kind == "failed":
            failures += 1
    # A buyer or organization may contribute at most one dated acceptance.
    unique_buyers = Counter(next(iter(found)) for found in buyers.values() if len(found) == 1)
    independent = len(unique_buyers)
    complete_weeks = Counter(org for org, _ in completions)
    arm_opportunities = Counter((org, arm) for (org, _), arm in eligible.items())
    arm_completions = Counter((org, eligible[org, week]) for org, week in completions)
    arm_members = {arm: {org for (org, _), assigned in eligible.items() if assigned is arm} for arm in (True, False)}
    arm_counts = Counter(eligible.values())
    quality_counts = Counter(eligible[key] for key in accepted)
    publish_arms = study.basis != "actual" or all(len(orgs) >= study.minimum_cell for orgs in arm_members.values())

    def return_rate(arm: bool) -> Ratio | None:
        opportunities = [org for org in arm_members[arm] if arm_opportunities[org, arm] >= 2]
        if study.basis == "actual" and len(opportunities) < study.minimum_cell:
            return None
        return Ratio(sum(arm_completions[org, arm] >= 2 for org in opportunities), len(opportunities))

    completion_count = len(review_keys)
    metrics = Metrics(
        independent,
        sum(count >= 4 for count in weeks.values()),
        len(paid_orgs),
        len(eligible),
        completion_count,
        Ratio(sum(count >= 2 for count in complete_weeks.values()), len(weeks)),
        Ratio(quality_counts[True], arm_counts[True]) if publish_arms else None,
        Ratio(quality_counts[False], arm_counts[False]) if publish_arms else None,
        return_rate(True),
        return_rate(False),
        len(withdrawn),
        len(dropouts),
        failures,
        reminders,
        support_touches,
        support_minutes,
    )
    distinct_costs = set(costs)
    if any(not is_int(c.minor, 0) or record_digest(study, c) not in verified for c in distinct_costs):
        return Assessment(study.basis, reasons=("cost_unverified",), metrics=metrics)
    economics = _economics(study, distinct_costs, (by_payment[p] for p in linked), completion_count, len(weeks))
    if not economics:
        return Assessment(study.basis, reasons=("cost_unverified",), metrics=metrics)
    if not study.rights_verified or not study.service_verified or not completions:
        return Assessment(study.basis, reasons=("prerequisites_unverified",), metrics=metrics, economics=economics)
    if all(s.workspace_contribution.numerator < 0 for s in economics):
        return Assessment(study.basis, "stop", ("negative_contribution",), metrics, economics)
    primary_gates = independent >= 2 and metrics.teams_with_four_eligible_weeks >= 3 and metrics.paid_continuations >= 2
    within_support = support_minutes <= study.maximum_support_minutes_per_completion * completion_count
    within_cost = all(s.workspace_contribution.numerator >= 0 for s in economics)
    if primary_gates and within_support and within_cost:
        return Assessment(study.basis, "continue", metrics=metrics, economics=economics)
    return Assessment(study.basis, "narrow", ("cohort_or_servicing_threshold_unmet",), metrics, economics)
