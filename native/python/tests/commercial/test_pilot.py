from dataclasses import asdict, replace
from json import dumps
from random import Random

from dsi_intelligence.commercial.pilot import (
    COSTS,
    SCENARIOS,
    WEEK_MS,
    Cost,
    Event,
    Payment,
    Study,
    assess,
    record_digest,
)

A = "1" * 64
STUDY = Study("fictional-study", "prototype-review", "synthetic", "XTS", 4, 1_800_000_000_000, 3, 5, True, True)
ORGS = ("team-one", "team-two", "team-three")
WEIGHTS = {"low": 10, "central": 20, "high": 30}


def event(kind, org, week, suffix="", **facts):
    return Event(f"fixture.{kind}.{org}.{week}.{suffix}", org, week, kind, STUDY.starts_ms + week * WEEK_MS, **facts)


def corpus():
    rows = []
    for i, org in enumerate(ORGS):
        rows.append(event("scope", org, 0, buyer=f"buyer.{i}", evidence=A))
        for week in range(4):
            rows.append(event("eligible", org, week, assisted=week % 2 == 0))
            rows.append(event("review", org, week, review=f"review.{org}.{week}", evidence=A, disposition="accepted", retrievable=True))
        rows.append(event("continued", org, 4, payment=f"payment.{org}"))
    return rows


def payments():
    return [Payment(f"payment.{org}", org, "XTS", "settled", 120, 10, 5, 5, "continuation", STUDY.starts_ms + 4 * WEEK_MS) for org in ORGS]


def costs():
    return [Cost(scenario, category, "XTS", WEIGHTS[scenario]) for scenario in SCENARIOS for category in COSTS]


def check(rows=None, money=None, cost=None, study=STUDY, signed=True):
    rows, money, cost = tuple(corpus() if rows is None else rows), tuple(payments() if money is None else money), tuple(costs() if cost is None else cost)
    verified = frozenset(record_digest(study, row) for row in (*rows, *money, *cost)) if signed else frozenset()
    return assess(study, rows, money, cost, verified=verified)


def test_separate_checkpoints_and_exact_hand_calculation():
    r = check()
    assert r.basis == "synthetic" and r.recommendation == "continue"
    assert (r.metrics.independent_buyers, r.metrics.teams_with_four_eligible_weeks, r.metrics.paid_continuations) == (3, 3, 3)
    assert r.metrics.eligible_weeks == 12 and r.metrics.completions == 12
    assert (r.metrics.repeat_orgs.numerator, r.metrics.repeat_orgs.denominator) == (3, 3)
    assert (r.metrics.assisted_quality.numerator, r.metrics.assisted_quality.denominator) == (6, 6)
    assert (r.metrics.assisted_return.numerator, r.metrics.assisted_return.denominator) == (3, 3)
    central = next(s for s in r.economics if s.scenario == "central")
    assert central.recognized_minor == 315
    assert central.payment_charges_minor == 15
    assert central.recurring_minor == 140 and central.setup_minor == 20
    assert (central.cost_per_completion.numerator, central.cost_per_completion.denominator) == (155, 12)
    assert (central.workspace_contribution.numerator, central.workspace_contribution.denominator) == (160, 3)


def test_no_download_substitution_ineligible_week_duplicate_buyers_and_pending_renewal():
    rows = corpus()
    rows = [replace(e, buyer="one-buyer") if e.kind == "scope" else e for e in rows]
    rows = [replace(e, kind="download") if e.kind == "review" and e.week == 2 else e for e in rows]
    rows = [e for e in rows if not (e.kind == "eligible" and e.week == 1 and e.org == ORGS[0])]
    rows += [event("failed", ORGS[0], 1), event("reminder", ORGS[0], 1), event("support", ORGS[0], 1, minutes=13)]
    money = [replace(p, state="pending") for p in payments()]
    r = check(rows, money)
    assert r.recommendation != "continue"
    assert (r.metrics.independent_buyers, r.metrics.teams_with_four_eligible_weeks, r.metrics.paid_continuations) == (1, 2, 0)
    assert r.metrics.completions == 8 and r.metrics.failed_attempts == r.metrics.reminders == 1
    assert r.metrics.support_minutes == 13
    assert r.metrics.eligible_weeks == 11


def test_withdrawal_and_semantic_duplicates_cannot_inflate_a_week():
    rows = [*corpus(), event("withdrawn", ORGS[0], 4)]
    duplicate = next(e for e in rows if e.kind == "review" and e.org == ORGS[1])
    r = check([*rows, replace(duplicate, id="different-delivery")])
    assert (r.metrics.completions, r.metrics.paid_continuations, r.metrics.withdrawals) == (8, 2, 1)
    assert "team-" not in dumps(asdict(r))


def test_missing_cost_mixed_currency_zero_completions_and_negative_margin():
    missing = [c for c in costs() if c.category != "licence"]
    assert check(cost=missing).economics == ()
    assert check(money=[replace(payments()[0], currency="EUR")]).reasons == ("payment_unverified",)
    assert check([e for e in corpus() if e.kind != "review"]).economics[0].cost_per_completion.denominator == 0
    higher = [replace(c, minor=1000) for c in costs()]
    assert check(cost=higher).recommendation == "stop"


def test_modes_and_small_cell_suppression_and_verified_binding():
    assert check(study=replace(STUDY, basis="proposed")).metrics is None
    scoped = [e for e in corpus() if e.org != ORGS[-1]]
    assert check(scoped, payments()[:2], study=replace(STUDY, basis="actual")).reasons == ("small_cohort_suppressed",)
    assert check(signed=False).reasons == ("record_unverified",)
    synthetically_verified = frozenset(record_digest(STUDY, row) for row in (*corpus(), *payments(), *costs()))
    actual = replace(STUDY, basis="actual")
    assert assess(actual, corpus(), payments(), costs(), verified=synthetically_verified).reasons == ("record_unverified",)


def test_ten_thousand_shuffled_records_and_duplicate_replay_agree():
    rng = Random(53)
    rows = corpus()
    rows += [event("download", ORGS[n % 3], n % 4, str(n)) for n in range(10_000 - len(rows))]
    first = check(rows)
    repeated = rows + rows[:200]
    rng.shuffle(repeated)
    assert check(repeated) == first


def test_missing_retrieval_and_initial_payments_are_independent_of_renewal():
    rows = corpus()
    missing = next(e for e in rows if e.kind == "review")
    rows = [replace(e, retrievable=False) if e == missing else e for e in rows]
    initial = replace(payments()[0], id="initial.fixture", kind="initial", observed_ms=STUDY.starts_ms, recognized_minor=40)
    r = check(rows, [*payments(), initial])
    assert (r.metrics.completions, r.metrics.paid_continuations) == (11, 3)
    assert r.economics[0].recognized_minor == 340
    spliced = [replace(rows[0], observed_ms=STUDY.starts_ms + WEEK_MS), *rows[1:]]
    assert check(spliced).reasons == ("event_unverified",)
