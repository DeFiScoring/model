"""Audit preregistered commercial evidence and exact cohort contribution offline."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from typing import Literal, TypedDict

from ..core.canonical import digest
from ..core.kit import is_digest, is_int

WEEK_MS = 604_800_000
SCENARIOS = ("low", "central", "high")
COSTS = ("setup", "licence", "provider", "storage", "replay", "rendering", "human_review", "support")
KINDS = frozenset({"scope", "eligible", "review", "download", "failed", "reminder", "support", "continued", "withdrawn", "excluded", "canceled", "dropout"})
CURRENCY = re.compile(r"[A-Z]{3}")
NANO_USD_PER_CENT = 10_000_000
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
    cohort: tuple[str, ...] = ()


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
    registered_ms: int | None = None
    self_started: bool | None = None
    reason_digest: str | None = None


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
    nano_usd: int | None = None


def record_digest(study: Study, record: Event | Payment | Cost) -> str:
    """Bind the normalized record to its frozen job, cohort basis and measurement policy."""
    return digest(["dsi.commercial-pilot.v1", list(astuple(study)), type(record).__name__, list(astuple(record))])


@dataclass(frozen=True)
class Ratio:
    numerator: int
    denominator: int
    unit: Literal["count", "minor", "nano_usd", "minutes"] = "count"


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
    repeat_qualified_teams: int
    continuation_net_minor: int | None
    excluded_weeks: int
    cancellations: int
    awaiting_procurement: int
    refused_continuations: int
    unknown_continuations: int
    support_per_completion: Ratio | None


@dataclass(frozen=True)
class Economics:
    scenario: str
    currency: str
    period_weeks: int
    recognized_minor: int
    payment_charges_minor: int
    recurring_minor: int
    setup_minor: int
    cost_per_completion: Ratio | None
    workspace_contribution: Ratio | None
    contribution_per_completion: Ratio | None
    provider_residual_nano_usd: int


@dataclass(frozen=True)
class Assessment:
    basis: Basis
    recommendation: Literal["continue", "narrow", "stop", "insufficient_evidence"] = "insufficient_evidence"
    reasons: tuple[str, ...] = ()
    metrics: Metrics | None = None
    economics: tuple[Economics, ...] = ()
    start_gate: str = "unknown"
    repeat_gate: str = "unknown"
    renewal_gate: str = "unknown"


class _GateStatuses(TypedDict):
    start_gate: str
    repeat_gate: str
    renewal_gate: str


def _payment_valid(p: Payment, study: Study) -> bool:
    return (
        bool(p.id and p.org)
        and p.currency == study.currency
        and p.state in ("settled", "pending", "failed")
        and p.kind in ("initial", "continuation")
        and is_int(p.observed_ms, study.starts_ms)
        and p.observed_ms < study.starts_ms + (study.weeks + 1) * WEEK_MS
        and (p.observed_ms >= study.starts_ms + study.weeks * WEEK_MS) == (p.kind == "continuation")
        and all(is_int(n, 0) for n in (p.recognized_minor, p.credits_minor, p.refunds_minor, p.charges_minor))
        and p.credits_minor + p.refunds_minor <= p.recognized_minor
    )


def _economics(study: Study, costs: Iterable[Cost], money: Iterable[Payment], completed: int, organizations: int) -> tuple[Economics, ...]:
    rates: dict[tuple[str, str], int] = {}
    residuals: dict[str, int] = {}
    for c in costs:
        key = c.scenario, c.category
        if key in rates or c.scenario not in SCENARIOS or c.category not in COSTS or c.currency != study.currency or not is_int(c.minor, 0):
            return ()
        assert c.minor is not None
        if c.nano_usd is not None:
            if c.category != "provider" or c.currency != "USD" or not is_int(c.nano_usd, 0) or c.nano_usd // NANO_USD_PER_CENT != c.minor:
                return ()
            residuals[c.scenario] = c.nano_usd % NANO_USD_PER_CENT
        rates[key] = c.minor
    if len(rates) != len(SCENARIOS) * len(COSTS):
        return ()
    net, charges = 0, 0
    for p in money:
        if p.state == "settled":
            net += p.recognized_minor - p.credits_minor - p.refunds_minor
        charges += p.charges_minor
    scenarios = []
    for scenario in SCENARIOS:
        recurring = sum(rates[scenario, category] for category in COSTS if category != "setup")
        cost = recurring + charges
        residual = residuals.get(scenario, 0)
        if residual:
            cost_value = cost * NANO_USD_PER_CENT + residual
            contribution = net * NANO_USD_PER_CENT - cost_value
            unit: Literal["minor", "nano_usd"] = "nano_usd"
        else:
            cost_value, contribution, unit = cost, net - cost, "minor"
        scenarios.append(
            Economics(
                scenario,
                study.currency,
                study.weeks,
                net,
                charges,
                recurring,
                rates[scenario, "setup"],
                Ratio(cost_value, completed, unit) if completed else None,
                Ratio(contribution, organizations, unit) if organizations else None,
                Ratio(contribution, completed, unit) if completed else None,
                residual,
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
        and (s.basis != "actual" or bool(s.cohort))
        and all(isinstance(org, str) and org for org in s.cohort)
        and len(set(s.cohort)) == len(s.cohort)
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
    cohort = set(study.cohort)
    by_id: dict[str, Event] = {}
    for e in events:
        if (
            not e.id
            or not e.org
            or (cohort and e.org not in cohort)
            or e.kind not in KINDS
            or not is_int(e.week, 0)
            or e.week > study.weeks
            or not is_int(e.minutes, 0)
            or not is_int(e.observed_ms, 0)
            or (e.kind == "scope" and (e.week != 0 or e.observed_ms > study.starts_ms))
            or (e.kind != "scope" and (e.observed_ms - study.starts_ms) // WEEK_MS != e.week)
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
        if not _payment_valid(p, study) or (cohort and p.org not in cohort) or (p.id in by_payment and p != by_payment[p.id]):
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
    planned: dict[tuple[str, int], tuple[bool, int, str]] = {}
    for e in records:
        scope = e.org, e.week
        if e.kind != "eligible" or e.org in withdrawn or scope in excluded or e.week >= cutoffs.get(e.org, study.weeks):
            continue
        if (
            type(e.assisted) is not bool
            or e.registered_ms is None
            or not is_int(e.registered_ms, 0)
            or e.registered_ms >= study.starts_ms + e.week * WEEK_MS
            or not is_digest(e.reason_digest)
        ):
            return Assessment(study.basis, reasons=("eligibility_not_preregistered",))
        assert e.registered_ms is not None and e.reason_digest is not None
        assigned = e.assisted, e.registered_ms, e.reason_digest
        if planned.setdefault(scope, assigned) != assigned:
            return Assessment(study.basis, reasons=("eligibility_conflict",))
    # Later opportunities cannot replace a poor outcome in the first four.
    eligible: dict[tuple[str, int], bool] = {}
    weeks: Counter[str] = Counter()
    for (org, week), (assisted, _, _) in sorted(planned.items()):
        if weeks[org] < 4:
            eligible[org, week] = assisted
            weeks[org] += 1
    if study.basis == "actual" and len(weeks) < study.minimum_cell:
        return Assessment(study.basis, reasons=("small_cohort_suppressed",))

    review_keys: dict[str, tuple[str, int, str, str]] = {}
    decisions: dict[tuple[str, int], tuple[str, str, bool, str | None]] = {}
    buyers: dict[str, set[str]] = {}
    decided_offers: set[str] = set()
    continuations: dict[str, Payment] = {}
    followups: dict[str, str] = {}
    initial = [p for p in by_payment.values() if p.org in weeks and p.kind == "initial"]
    support_minutes = 0
    support_touches = reminders = failures = 0
    for e in records:
        if e.org not in weeks:
            continue
        if e.kind == "scope" and e.buyer and is_digest(e.evidence) and e.disposition in ("accepted", "refused"):
            decided_offers.add(e.org)
            if e.disposition == "accepted":
                buyers.setdefault(e.org, set()).add(e.buyer)
        elif e.kind == "review" and (e.org, e.week) in eligible:
            if (
                not e.review
                or not is_digest(e.evidence)
                or e.retrievable is not True
                or e.disposition not in ("accepted", "refer", "abstain", "no_change")
                or type(e.self_started) is not bool
                or (e.disposition == "no_change" and not is_digest(e.reason_digest))
            ):
                continue
            assert e.evidence is not None and e.disposition is not None
            identity = e.org, e.week, e.evidence, e.disposition
            if review_keys.setdefault(e.review, identity) != identity:
                return Assessment(study.basis, reasons=("review_identity_conflict",))
            facts = e.evidence, e.disposition, e.self_started, e.reason_digest
            if decisions.setdefault((e.org, e.week), facts) != facts:
                return Assessment(study.basis, reasons=("review_week_conflict",))
        elif e.kind == "continued" and e.week == study.weeks and e.org not in cutoffs:
            payment = by_payment.get(e.payment or "")
            if payment is None:
                if e.payment is not None or e.disposition not in ("procurement", "refused", "unknown"):
                    return Assessment(study.basis, reasons=("continuation_payment_unverified",))
                outcome = e.disposition
            else:
                if payment.org != e.org or payment.kind != "continuation" or payment.observed_ms > e.observed_ms:
                    return Assessment(study.basis, reasons=("continuation_payment_unverified",))
                if payment.state == "settled" and payment.recognized_minor > payment.credits_minor + payment.refunds_minor:
                    if continuations.setdefault(e.org, payment) != payment:
                        return Assessment(study.basis, reasons=("continuation_payment_conflict",))
                    outcome = "paid"
                elif payment.state == "pending":
                    outcome = "procurement" if e.disposition == "procurement" else "unknown"
                else:
                    outcome = "refused" if e.disposition == "refused" else "unknown"
            if followups.setdefault(e.org, outcome) != outcome:
                return Assessment(study.basis, reasons=("continuation_outcome_conflict",))
        elif e.kind == "support":
            support_touches += 1
            support_minutes += e.minutes
        elif e.kind == "reminder":
            reminders += 1
        elif e.kind == "failed":
            failures += 1
    unique_buyers = {org: next(iter(found)) for org, found in buyers.items() if len(found) == 1}
    independent = len(set(unique_buyers.values()))
    accepted = {scope for scope, facts in decisions.items() if facts[1] in ("accepted", "no_change")}
    complete_weeks = Counter(org for org, _ in decisions)
    self_started = {org for (org, _), facts in decisions.items() if facts[2]}
    qualified = {org for org in weeks if weeks[org] == 4 and complete_weeks[org] >= 3 and org in self_started}
    paid_buyers = {unique_buyers[org] for org in continuations if org in unique_buyers}
    arm_opportunities = Counter((org, arm) for (org, _), arm in eligible.items())
    arm_completions = Counter((org, eligible[org, week]) for org, week in decisions)
    arm_members = {arm: {org for (org, _), assigned in eligible.items() if assigned is arm} for arm in (True, False)}
    arm_counts = Counter(eligible.values())
    quality_counts = Counter(eligible[key] for key in accepted)
    publish_arms = study.basis != "actual" or all(len(orgs) >= study.minimum_cell for orgs in arm_members.values())

    def return_rate(arm: bool) -> Ratio | None:
        opportunities = [org for org in arm_members[arm] if arm_opportunities[org, arm] >= 2]
        if study.basis == "actual" and len(opportunities) < study.minimum_cell:
            return None
        return Ratio(sum(arm_completions[org, arm] >= 2 for org in opportunities), len(opportunities))

    completion_count = len(decisions)
    if independent >= 2:
        started = "passed"
    elif len(decided_offers) < (len(cohort) or 3):
        started = "insufficient_evidence"
    else:
        started = "not_met"
    repeated = "insufficient_evidence" if sum(count == 4 for count in weeks.values()) < 3 else "passed" if len(qualified) >= 2 else "not_met"
    renewed = "passed" if len(paid_buyers) >= 2 else "insufficient_evidence" if not followups else "not_met"
    gates: _GateStatuses = {"start_gate": started, "repeat_gate": repeated, "renewal_gate": renewed}
    metrics = Metrics(
        independent,
        sum(count >= 4 for count in weeks.values()),
        len(paid_buyers),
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
        len(qualified),
        sum(p.recognized_minor - p.credits_minor - p.refunds_minor for p in continuations.values())
        if study.basis != "actual" or len(continuations) >= study.minimum_cell
        else None,
        len(excluded),
        len({e.org for e in records if e.kind == "canceled"}),
        sum(outcome == "procurement" for outcome in followups.values()),
        sum(outcome == "refused" for outcome in followups.values()),
        len(weeks) - sum(outcome != "unknown" for outcome in followups.values()),
        Ratio(support_minutes, completion_count, "minutes") if completion_count else None,
    )
    distinct_costs = set(costs)
    if any(not is_int(c.minor, 0) or record_digest(study, c) not in verified for c in distinct_costs):
        return Assessment(study.basis, reasons=("cost_unverified",), metrics=metrics, **gates)
    if study.basis == "actual" and len({p.org for p in initial if p.state == "settled"}) < study.minimum_cell:
        return Assessment(study.basis, reasons=("small_payment_cohort_suppressed",), metrics=metrics, **gates)
    economics = _economics(study, distinct_costs, initial, completion_count, len(weeks))
    if not economics:
        return Assessment(study.basis, reasons=("cost_unverified",), metrics=metrics, **gates)
    if not study.rights_verified or not study.service_verified or not completion_count:
        return Assessment(study.basis, reasons=("prerequisites_unverified",), metrics=metrics, economics=economics, **gates)
    if started == "not_met":
        return Assessment(study.basis, "stop", ("start_gate_unmet",), metrics, economics, **gates)
    if started == "insufficient_evidence":
        return Assessment(study.basis, reasons=("priced_offer_evidence_incomplete",), metrics=metrics, economics=economics, **gates)
    if repeated == "insufficient_evidence":
        return Assessment(study.basis, reasons=("eligible_weeks_incomplete",), metrics=metrics, economics=economics, **gates)
    if repeated == "passed" and renewed == "insufficient_evidence":
        return Assessment(study.basis, reasons=("continuation_evidence_incomplete",), metrics=metrics, economics=economics, **gates)
    margins = [s.workspace_contribution.numerator for s in economics if s.workspace_contribution is not None]
    if margins and all(margin < 0 for margin in margins):
        return Assessment(study.basis, "stop", ("negative_contribution",), metrics, economics, **gates)
    within_support = support_minutes <= study.maximum_support_minutes_per_completion * completion_count
    if repeated == renewed == "passed" and within_support and all(margin >= 0 for margin in margins):
        return Assessment(study.basis, "continue", metrics=metrics, economics=economics, **gates)
    return Assessment(study.basis, "narrow", ("cohort_or_servicing_threshold_unmet",), metrics, economics, **gates)
