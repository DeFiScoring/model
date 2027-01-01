"""The evaluator's own cost per accepted task. The hand cases follow test/telemetry/telemetry.test.mjs and pull request 68."""

import math
import random
import unittest
from fractions import Fraction

from dsi_eval.benchmarks.costs import accepted_tasks, amount, cost_report, percentile
from tests import legacy
from tests.benchmarks.test_hardware import Case

RATES = {"currency": "USD", "amortization_micros_per_hour": 100_000, "energy_micros_per_kwh": 200_000, "services_micros": 0, "review_micros_per_hour": 60_000_000}
WRITERS = {"a": ["w"], "b": ["w"], "c": ["w"]}


def settle(task, attempt, **over):
    return {"kind": "settle", "task_id": task, "attempt": attempt, "outcome": "completed", "wall_ms": 3_600_000, "energy_wh": 100, **over}


def review(task, actor, decision, **over):
    return {"kind": "review", "task_id": task, "actor": actor, "decision": decision, "review_minutes": 30, **over}


class Costs(Case):
    def status(self, *events, rates=RATES, writers=WRITERS):
        r = cost_report(events, rates, writers)
        return r["accepted"], r["per_accepted_micros"], r["per_accepted_status"], r["missing"]

    def test_cost_counts_rejected_and_failed_attempts(self):
        events = [
            settle("a", 0, outcome="failed"), settle("a", 1), settle("b", 0), settle("c", 0),
            review("a", "r1", "accepted"), review("b", "r1", "rejected"), review("c", "w", "accepted"),
        ]  # fmt: skip
        r = cost_report(events, RATES, WRITERS)
        # By hand: 4 h x 0.10 + 0.4 kWh x 0.20 + 1.5 h x 60 = 0.40 + 0.08 + 90 dollars, for one accepted task.
        self.assertEqual((r["total_micros"], r["per_accepted_micros"]), (90_480_000, 90_480_000))
        self.assertEqual((r["attempts"], r["failed_attempts"], r["tasks"], r["accepted"], r["per_accepted_status"]), (4, 1, 3, 1, "known"))
        self.assertEqual(accepted_tasks(events, WRITERS), ["a"])

    def test_nobody_is_independent_without_a_list_of_writers(self):
        events = settle("a", 0), review("a", "r1", "accepted")
        for writers in ({}, {"a": []}, {"a": "r1"}):
            self.assertEqual(self.status(*events, writers=writers), (0, None, "unknown", ["writers"]))
        # A writer under another spelling is still the writer.
        self.assertEqual(self.status(settle("a", 0), review("a", "W", "accepted"))[0], 0)

    def test_a_missing_input_is_unknown_and_no_acceptance_is_undefined(self):
        for key in ("energy_wh", "wall_ms"):
            for value in (None, -1, float("nan"), True, "x"):
                self.assertEqual(self.status(settle("a", 0, **{key: value}), review("a", "r", "accepted")), (1, None, "unknown", [key]))
        self.assertEqual(self.status(settle("a", 0), review("a", "r", "accepted", review_minutes=None))[2:], ("unknown", ["review_minutes"]))
        r = cost_report([settle("a", 0), review("a", "r", "accepted")], {}, WRITERS)
        self.assertEqual((r["total_micros"], r["currency"], len(r["missing"])), (None, None, 4))
        self.assertEqual(self.status(settle("a", 0), review("a", "r", "rejected")), (0, None, "undefined", []))

    def test_work_that_never_settled_makes_the_cost_unknown(self):
        events = [{"kind": "reserve", "task_id": "a", "attempt": 0, "reservation_id": "a:0"}, settle("a", 1, reservation_id="a:1"), review("a", "r", "accepted", attempt=1)]
        self.assertEqual(self.status(*events), (1, None, "unknown", ["unsettled_attempts"]))
        self.assertEqual(self.status(*events, settle("a", 0, outcome="orphaned", reservation_id="a:0"))[2], "known")
        self.assertEqual(self.status({"kind": "reserve", "task_id": "a", "attempt": 0}, settle("a", 0))[3], ["unsettled_attempts"])

    def test_a_repaired_attempt_counts_once_with_the_cost_of_both(self):
        def at(attempt, decision, actor="r1"):
            return review("a", actor, decision, attempt=attempt)

        ran = [settle("a", 0), settle("a", 1)]
        r = cost_report([*ran, at(0, "rejected"), at(1, "accepted")], RATES, WRITERS)
        self.assertEqual((r["attempts"], r["accepted"], r["per_accepted_micros"], r["per_accepted_status"]), (2, 1, r["total_micros"], "known"))
        for reviews in (
            [at(0, "accepted"), at(1, "rejected")],
            [at(1, "accepted"), at(1, "rejected", "r2")],
            [at(1, "accepted"), review("a", "r2", "rejected")],
            [at(1, "accepted"), review("a", "r2", "rejected", attempt=None)],
            [at(0, "rejected"), at(1, "accepted", "w")],
        ):
            self.assertEqual(accepted_tasks([*ran, *reviews], WRITERS), [])

    def test_an_acceptance_needs_a_settled_completed_attempt(self):
        def of(task, **over):
            return review(task, "r", "accepted", **over)

        gap = (0, None, "unknown", ["accepted_work"])
        self.assertEqual(self.status(settle("a", 0), of("a", attempt=0), of("b", attempt=0)), (1, *gap[1:]))
        self.assertEqual(self.status(settle("a", 0), of("a", attempt=7)), gap)
        self.assertEqual(self.status(of("a"))[0], 0)
        for outcome in ("failed", "orphaned", None):
            self.assertEqual(self.status(settle("a", 0, outcome=outcome), of("a", attempt=0)), gap)
        self.assertEqual(self.status(settle("a", 0), settle("a", 1, outcome="failed"), of("a")), gap)
        self.assertEqual(self.status(settle("a", 0, outcome="failed"), settle("a", 1), of("a"))[0], 1)
        # Two outcomes for one attempt contradict each other.
        self.assertEqual(self.status(settle("a", 0), settle("a", 0, outcome="failed"), of("a")), gap)

    def test_bad_events_are_refused(self):
        self.refuses("settled_twice", cost_report, [settle("a", 0, reservation_id="x"), settle("a", 0, reservation_id="x")], RATES, WRITERS)
        for bad in (settle("a", None), settle(None, 0), settle("a", True), settle("a", -1), review("a", "r", "accepted", attempt="1")):
            self.refuses("bad_event", cost_report, [bad], RATES, WRITERS)
        self.assertEqual(cost_report([{"kind": "note"}], RATES, WRITERS)["attempts"], 0)

    def test_money_is_exact_and_rounds_half_up_once(self):
        self.assertEqual(amount(0.1), Fraction(1, 10))
        self.assertEqual(amount(1e-7), Fraction(1, 10**7))
        self.assertEqual(amount("2.5"), Fraction(5, 2))
        rates = {**RATES, "amortization_micros_per_hour": 0.5, "energy_micros_per_kwh": 0}
        self.assertEqual(cost_report([settle("a", 0)], rates, WRITERS)["parts_micros"]["amortization"], 1)

    def test_supplied_token_tariff_charges_retries_and_uses_whole_counts(self):
        rates = {**RATES, "tokens_micros_per_million": 2_500_000}
        good = settle("a", 1, tokens_charged=2)
        accepted = review("a", "r", "accepted", attempt=1)
        failed = settle("a", 0, tokens_charged=3, outcome="failed")
        priced = cost_report([failed, good, accepted], rates, WRITERS)
        self.assertEqual(priced["parts_micros"]["tokens"], 13)  # five tokens at 2.5 micros each, rounded once
        self.assertEqual(priced["per_accepted_micros"], priced["total_micros"])
        for count in (None, -1, 1.5, True):
            unknown = cost_report([{**failed, "tokens_charged": count}, good, accepted], rates, WRITERS)
            self.assertIsNone(unknown["per_accepted_micros"])
            self.assertIn("tokens_charged", unknown["missing"])

    def test_percentiles_use_nearest_rank_and_report_missing_values(self):
        self.assertIsNone(percentile([], 95))
        self.assertIsNone(percentile([None, True, float("nan")], 95))
        self.assertEqual((percentile([5, 1, 3], 50), percentile(range(1, 101), 95)), (3, 95))
        for n in range(1, 1200):  # the old formula, which used doubles
            for p in (50, 95):
                self.assertEqual(percentile(range(n), p), max(0, math.ceil((p / 100) * n) - 1))
        r = cost_report([settle("a", 0, ttft_ms=None), settle("b", 0, ttft_ms=4)], RATES, {})
        self.assertEqual(r["latency_ms"]["ttft"], {"n": 1, "missing": 1, "p50": 4, "p95": 4})

    def test_synthetic_work_stays_marked(self):
        self.assertIs(cost_report([settle("a", 0), settle("b", 0, synthetic=True)], RATES, WRITERS)["synthetic"], True)


@unittest.skipUnless(legacy.available(), "needs Node and the old code")
class AgainstLegacy(Case):
    def test_the_parts_agree_with_the_calculation_of_the_runtime(self):
        rng, cases = random.Random(119), []  # noqa: S311
        for _ in range(200):
            events = []
            for task in rng.sample("abc", rng.randrange(1, 4)):
                events += [
                    settle(task, i, outcome=rng.choice(["completed", "failed"]), wall_ms=rng.randrange(1, 9_000_000), energy_wh=rng.randrange(500)) for i in range(rng.randrange(3))
                ]
                events += [
                    settle(task, 9, outcome=rng.choice(["completed", "failed"]), wall_ms=rng.randrange(1, 9_000_000)),
                    review(task, rng.choice(["w", "r"]), rng.choice(["accepted", "rejected"]), review_minutes=rng.randrange(90)),
                ]
            cases.append((events, RATES, {"writers": WRITERS}))
        for (events, rates, options), old in zip(
            cases, legacy.call([{"module": "src/telemetry/economics.mjs", "export": "costReport", "args": list(c)} for c in cases]), strict=True
        ):
            mine = cost_report(events, rates, options["writers"])
            self.assertEqual(mine.pop("unsettled_attempts"), 0)
            old["ok"].pop("unsettled_attempts", None)
            if mine["parts_micros"] != old["ok"]["parts_micros"]:
                # The old code adds hours as doubles. An amount that ends in exactly one half can come out one unit lower.
                exact = sum(Fraction(e["wall_ms"]) for e in events if e["kind"] == "settle") * rates["amortization_micros_per_hour"] / 3_600_000
                self.assertEqual((exact % 1, mine["parts_micros"]["amortization"] - old["ok"]["parts_micros"]["amortization"]), (Fraction(1, 2), 1))
                for changed in ("total_micros", "per_accepted_micros"):
                    self.assertIn((mine.pop(changed) or 0) - (old["ok"].pop(changed) or 0), (0, 1))
                mine["parts_micros"].pop("amortization")
                old["ok"]["parts_micros"].pop("amortization")
            self.assertEqual(mine, old["ok"])


if __name__ == "__main__":
    unittest.main()
