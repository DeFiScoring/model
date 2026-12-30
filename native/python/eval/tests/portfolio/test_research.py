"""Time splits, forecasts, shift and resources. All rows are invented."""

import copy
import unittest
from datetime import UTC, datetime, timedelta

from dsi_eval.core.canonical import seal
from dsi_eval.core.prng import Rng
from dsi_eval.portfolio.forecast import average_precision, bins, brier, calibration_error, compare, cost_at, coverage
from dsi_eval.portfolio.resources import resource_verdict
from dsi_eval.portfolio.shift import feature_shift, result_shift, review_needed, stability_index
from dsi_eval.portfolio.temporal import dataset_problems, dataset_report, fold_problems, forecast_problems, walk_forward


def day(n, hour=0):
    return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=n, hours=hour)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(i, **over):
    feature = {"value": i * 7 % 11, "event_at": day(i, -30), "observed_at": day(i, -24)}
    return {"id": f"r{i}", "entity": f"e{i % 5}", "as_of": day(i), "resolved_at": day(i + 2), "label": i % 2, "features": {"depth": {**feature, **over.pop("feature", {})}}, **over}


ROWS = [row(i) for i in range(40)]


class Time(unittest.TestCase):
    def test_sound_rows_and_folds(self):
        folds = walk_forward(ROWS, starts=[day(20), day(30), day(40)], embargo_hours=24)
        self.assertEqual([len(f["test"]) for f in folds], [10, 10])
        self.assertEqual(folds[0]["train"], [f"r{i}" for i in range(18)])  # r17 is known on day 19, one day before the test
        self.assertTrue(dataset_report(ROWS, folds, embargo_hours=24, grouped=False)["clean"])

    def test_leaks_inside_a_row(self):
        def found(r):
            return dataset_problems([*ROWS[1:], r])

        self.assertIn("feature_from_the_future:depth:r0", found(row(0, feature={"observed_at": day(0, 1)})))
        # The event is old, and it became known only later. This is the leak that a check of event times misses.
        self.assertIn("feature_from_the_future:depth:r0", found(row(0, feature={"event_at": day(-9), "observed_at": day(3)})))
        self.assertIn("observed_before_it_happened:depth:r0", found(row(0, feature={"event_at": day(0), "observed_at": day(-1)})))
        self.assertIn("label_known_before_the_forecast:r0", found(row(0, resolved_at=day(0))))
        self.assertIn("time_invalid:r0", found(row(0, as_of="2026-02-30T00:00:00Z")))
        self.assertIn("duplicate_id", dataset_problems([*ROWS, ROWS[0]]))
        self.assertIn("duplicate_row:r0:again", dataset_problems([*ROWS, {**ROWS[0], "id": "again"}]))
        named = [row(i, feature={"value": i % 2}) for i in range(40)]
        self.assertIn("feature_is_the_label:depth", dataset_problems(named))

    def test_leaks_between_the_parts(self):
        def found(folds, **over):
            return fold_problems(ROWS, folds, **{"embargo_hours": 24, "grouped": False, **over})

        good = {"train": ["r1", "r2"], "test": ["r10", "r11"]}
        self.assertEqual(found([good]), [])
        self.assertEqual(found([{**good, "train": ["r8"]}]), ["label_not_known_at_test_start:0:1"])  # known on day 10, but not a day before
        self.assertEqual(found([{**good, "train": ["r1", "r20"]}]), ["label_not_known_at_test_start:0:1"])
        self.assertIn("row_in_both_parts:0", found([{**good, "train": ["r1", "r10"]}]))
        self.assertEqual(found([good], grouped=True), ["entity_in_both_parts:0"])
        self.assertIn("tested_twice:1", found([good, {"train": ["r1"], "test": ["r11", "r12"]}]))
        self.assertIn("folds_not_in_time_order:1", found([{"train": ["r1"], "test": ["r20"]}, good]))
        self.assertEqual(found([{"train": ["zz"], "test": ["r1"]}]), ["fold_with_unknown_row"])

    def test_forecasts_are_made_before_the_answer(self):
        folds = [{"train": ["r1"], "test": ["r10", "r11"]}]
        good = [{"row": n, "p": 0.5, "made_at": day(int(n[1:]), 1)} for n in ("r10", "r11")]
        self.assertEqual(forecast_problems(ROWS, folds, good), [])
        self.assertEqual(forecast_problems(ROWS, folds, good[:1]), ["forecast_missing:1"])
        self.assertEqual(forecast_problems(ROWS, folds, [good[0], {**good[1], "made_at": day(13)}]), ["made_at_the_wrong_time:r11"])
        self.assertEqual(forecast_problems(ROWS, folds, [good[0], {**good[1], "p": 1.2}]), ["not_a_probability:r11"])


def forecasts(p, n=600, seed="f"):
    """Events happen with the true chance q of a row. `p` turns q into the forecast."""
    g, out = Rng(seed), []
    for i in range(n):
        q = 0.05 + 0.6 * (i % 3 == 0)
        out.append({"id": f"x{i}", "entity": f"e{i % 60}", "label": int(g.unit() < q), "p": p(q)})
    return out


COSTS = {"threshold": 0.3, "miss_cost": 5, "alarm_cost": 1}


class Forecasts(unittest.TestCase):
    def verdict(self, mine, base=lambda q: 0.25, n=600):
        r = compare(forecasts(mine, n), forecasts(base, n), seed="s", min_effect=0.05, costs=COSTS)
        return r["verdict"], r["reason"], r

    def test_known_answers(self):
        rows = [{"p": 0.8, "label": 1, "entity": "a"}, {"p": 0.8, "label": 0, "entity": "a"}, {"p": 0.2, "label": 0, "entity": "a"}]
        self.assertAlmostEqual(brier(rows), (0.04 + 0.64 + 0.04) / 3)
        self.assertAlmostEqual(average_precision(rows), 0.5)
        self.assertAlmostEqual(calibration_error(rows), (2 * 0.3 + 0.2) / 3)
        self.assertEqual(len(bins([{"p": 0.5, "label": 0}] * 30)), 1)
        self.assertAlmostEqual(cost_at(rows, threshold=0.5, miss_cost=5, alarm_cost=1), 1 / 3)
        self.assertIsNone(average_precision([{"p": 0.1, "label": 0}]))

    def test_a_better_an_equal_and_a_worse_system(self):
        self.assertEqual(self.verdict(lambda q: q)[:2], ("go", "gain_shown"))
        self.assertEqual(self.verdict(lambda q: 0.25)[:2], ("stop", "no_useful_gain"))
        self.assertEqual(self.verdict(lambda q: 1 - q)[:2], ("stop", "worse_than_baseline"))
        self.assertEqual(self.verdict(lambda q: q, n=30)[:2], ("defer", "too_few_events_or_entities"))

    def test_refusing_the_hard_rows_gains_nothing(self):
        everything, reason, r = self.verdict(lambda q: None)
        self.assertEqual((everything, reason, r["abstained"], r["brier_gain"]["mean"]), ("stop", "no_useful_gain", 600, 0))

    def test_only_the_same_rows_can_be_compared(self):
        good = forecasts(lambda q: q)
        for other in (good[1:], [{**good[0], "label": 1 - good[0]["label"]}, *good[1:]], [*good, good[0]]):
            with self.assertRaises(TypeError):
                compare(good, other, seed="s", min_effect=0.05, costs=COSTS)
        with self.assertRaises(TypeError):
            compare([{**good[0], "p": 1.5}, *good[1:]], good, seed="s", min_effect=0.05, costs=COSTS)

    def test_intervals(self):
        def rows(half):
            return [{"low": -half, "high": half, "actual": (i % 100) / 100} for i in range(400)]

        self.assertEqual(coverage(rows(0.9), level=0.9)["status"], "no_error_shown")
        self.assertEqual(coverage(rows(0.3), level=0.9)["status"], "too_narrow")
        self.assertEqual(coverage(rows(50), level=0.9)["status"], "too_wide")
        self.assertEqual(coverage(rows(0.9)[:5], level=0.9)["status"], "undersized")


class Shift(unittest.TestCase):
    def test_the_index(self):
        g = Rng("shift")
        a, b, moved = ([k + g.unit() for _ in range(1000)] for k in (0, 0, 0.5))
        self.assertLess(stability_index(a, b), 0.1)
        self.assertEqual((feature_shift(a, b)["status"], feature_shift(a, moved)["status"]), ("no_shift_shown", "moved"))
        self.assertEqual(feature_shift(["x"] * 200, ["y"] * 200)["status"], "moved")
        self.assertEqual(feature_shift([1.0] * 200, [1.0] * 200)["status"], "no_shift_shown")
        self.assertEqual(feature_shift(a, b[:50])["status"], "undersized")
        self.assertEqual(feature_shift(a, [*b, *[None] * 300])["status"], "moved")  # a source that stops is a change
        with self.assertRaises(TypeError):
            stability_index([1], ["a"])

    def test_the_result_has_to_hold_by_itself(self):
        def status(later):
            return result_shift((95, 100), later, target=0.8)["status"]

        self.assertEqual([status(x) for x in ((95, 100), (50, 100), (85, 100), (9, 10), (0, 0))], ["holds", "below_target", "target_not_shown", "target_not_shown", "unknown"])

    def test_unknown_suspends(self):
        ok, holds = {"status": "no_shift_shown"}, {"status": "holds"}
        self.assertEqual(review_needed({"a": ok}, holds)["status"], "keep")
        self.assertEqual(review_needed({"a": {"status": "watch"}}, holds)["status"], "watch")
        for features, result in (({}, holds), ({"a": {"status": "moved"}}, holds), ({"a": {"status": "undersized"}}, holds), ({"a": ok}, {"status": "unknown"})):
            self.assertEqual(review_needed(features, result)["status"], "suspend")


REGISTRATION = {
    "runtime_sha256": "3" * 64,
    "profile_sha256": "4" * 64,
    "quantization_sha256": "5" * 64,
    "machine_sha256": "6" * 64,
    "measurement_policy_sha256": "7" * 64,
    "latency_population": "paired",
}
LIMITS = {
    "max_ttft_ms_p95": 2000,
    "max_wall_ms_p95": 9000,
    "max_load_ms": 60000,
    "max_peak_bytes": 10**10,
    "max_swap_bytes": 0,
    "min_decode_tokens_per_s_p50": 10,
    "context_tokens": 8192,
    "loads": [1, 2],
    "registration": REGISTRATION,
}
WEIGHTS = "2" * 64


def trial(load, **over):
    warm_update = over.pop("warm", {})
    warm = {
        "runs": 20,
        "ttft_samples": 20,
        "wall_samples": 20,
        "decode_samples": 20,
        "latency_population": "paired",
        "ttft_ms_p95": 900,
        "wall_ms_p95": 5000,
        "decode_tokens_per_s_p50": 30,
    }
    warm = {**warm, **warm_update} if isinstance(warm_update, dict) else warm_update
    head = {
        "kind": "measured",
        "measurement_id": f"{load:064x}",
        "synthetic": False,
        "outcome": "completed",
        "host": "h",
        "context_tokens": 8192,
        "requests": load,
        "load_ms": 3000,
        "peak_bytes": 10**9,
        "swap_bytes": 0,
    }
    return seal({**head, "identity": {"weights_sha256": WEIGHTS, **{k: v for k, v in REGISTRATION.items() if k != "latency_population"}}, "warm": warm, **over})


class Resources(unittest.TestCase):
    def verdict(self, *trials):
        r = resource_verdict(trials, LIMITS, weights=WEIGHTS, host="h")
        return r["verdict"], [*r["against"], *r["missing"]]

    def test_both_loads_inside_the_limits(self):
        self.assertEqual(self.verdict(trial(1), trial(2)), ("go", []))

    def test_missing_or_foreign_trials_defer(self):
        self.assertEqual(self.verdict(trial(1)), ("defer", ["load_2:unrun"]))
        self.assertEqual(self.verdict(trial(1), trial(2, synthetic=True)), ("defer", ["load_2:not_a_measurement"]))
        self.assertEqual(self.verdict(trial(1), trial(2, warm={"runs": 5})), ("defer", ["load_2:too_few_runs"]))
        self.assertEqual(self.verdict(trial(1), trial(2, peak_bytes=None)), ("defer", ["load_2:unknown:max_peak_bytes"]))
        self.assertEqual(self.verdict(trial(1), trial(2, identity={"weights_sha256": "4" * 64, "runtime_sha256": "3" * 64}, load_ms=10**9))[0], "defer")

    def test_a_measured_excess_stops(self):
        self.assertEqual(self.verdict(trial(1), trial(2, swap_bytes=1)), ("stop", ["load_2:outside:max_swap_bytes"]))
        self.assertEqual(self.verdict(trial(1), trial(2, warm={"decode_tokens_per_s_p50": 4}))[0], "stop")
        self.assertEqual(self.verdict(trial(1), trial(2, outcome="run_failed"))[0], "stop")

    def test_cpu_coverage_refuses_impossible_or_incomparable_capacity(self):
        cpu = {"wall_ms": 1000, "process_ms": 1500, "visible_cpus": 4}
        report = resource_verdict((trial(1), trial(2, cpu=cpu)), LIMITS, weights=WEIGHTS, host="h")
        self.assertEqual(report["verdict"], "go")
        self.assertEqual(report["cpu_coverage"], {"1": False, "2": True})
        self.assertEqual(report["gpu_peak_coverage"], {"1": False, "2": False})
        for change in ({"process_ms": 5000}, {"process_ms": -1}, {"visible_cpus": True}, {"wall_ms": 0}):
            with self.subTest(change=change):
                self.assertEqual(self.verdict(trial(1), trial(2, cpu={**cpu, **change})), ("defer", ["load_2:invalid:cpu"]))
        self.assertEqual(
            self.verdict(trial(1, cpu=cpu), trial(2, cpu={**cpu, "visible_cpus": 2})),
            ("defer", ["mixed_cpu_capacity"]),
        )

    def test_limits_need_two_loads(self):
        for over in ({"loads": [1]}, {"max_load_ms": None}):
            with self.assertRaises(TypeError):
                resource_verdict([], {**copy.deepcopy(LIMITS), **over}, weights=WEIGHTS, host="h")


if __name__ == "__main__":
    unittest.main()
