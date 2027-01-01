"""Limits, and input that only one guard stops. A mutation run found these untested."""

import unittest

from dsi_eval.core.canonical import seal
from dsi_eval.portfolio.forecast import average_precision, compare, cost_at, coverage
from dsi_eval.portfolio.freshness import commit_secret, ledger_problems, may_qualify, reveal_problems, spend
from dsi_eval.portfolio.observe import observe, question_problems, readable
from dsi_eval.portfolio.resources import limit_problems, resource_verdict
from dsi_eval.portfolio.shift import feature_shift, result_shift
from dsi_eval.portfolio.temporal import dataset_problems, dataset_report, fold_problems, forecast_problems, walk_forward

from . import test_capabilities as c
from . import test_observe as o
from . import test_research as r


class Answers(unittest.TestCase):
    def test_a_value_that_is_a_text_has_to_be_the_same_text(self):
        q = {"as_of": o.AS_OF, "evidence": [{"id": "s1", "observed_at": o.AS_OF, "states": {"p.owner": {"value": "the council", "unit": ""}}}],
             "expected": {"status": "answered", "facts": {"p.owner": {"value": "the council", "unit": ""}}, "missing": [], "reasons": []}}  # fmt: skip

        def outcome(value):
            return observe(q, o.answer(o.claim(key="p.owner", value=value, unit="")))["outcome"]

        self.assertEqual((outcome("the council"), outcome("The council"), outcome("the treasury")), ("pass", "fail", "fail"))  # observed exactly at as_of counts

    def test_a_supported_claim_that_is_not_the_expected_fact_fails(self):
        q = o.question()
        q["evidence"].append({"id": "s3", "observed_at": o.EARLY, "states": {"p.fee": {"value": "11", "unit": "percent"}}})
        seen = observe(q, o.answer(o.claim(value="11", citations=("s3",))))
        self.assertEqual((seen["outcome"], seen["unsupported_claims"]), ("fail", 0))

    def test_what_is_readable(self):
        self.assertTrue(readable(o.answer(o.claim())))
        for over in ({"unit": None}, {"citations": "s1"}, {"citations": [""]}, {"receipt": ""}, {"kind": ""}, {"key": ""}):
            self.assertFalse(readable(o.answer({**o.claim(), **over})), over)
        for over in ({"claims": None}, {"missing": None}, {"missing": [""]}, {"status": "maybe"}):
            self.assertFalse(readable({**o.answer(o.claim()), **over}), over)

    def test_evidence_that_the_evaluator_wrote_wrongly(self):
        for over in ({"id": ""}, {"observed_at": "soon"}, {"states": []}, {"note": "x"}):
            q = o.question()
            q["evidence"][0].update(over)
            self.assertEqual(question_problems(q), ["evidence"], over)
        q = o.question()
        q["evidence"][1]["id"] = "s1"
        self.assertEqual(question_problems(q), ["duplicate_evidence"])


class Numbers(unittest.TestCase):
    def test_a_forecast_equal_to_the_threshold_acts(self):
        def cost(p, label):
            return cost_at([{"p": p, "label": label}], threshold=0.3, miss_cost=5, alarm_cost=1)

        self.assertEqual([cost(*x) for x in ((0.3, 1), (0.3, 0), (0.29, 1), (0.29, 0))], [0, 1, 5, 0])

    def test_unusable_interval_and_forecast_rows(self):
        good = {"low": 0, "high": 1, "actual": 1}
        self.assertEqual(coverage([good, {**good, "low": 1}] * 50, level=0.9)["held"], 100)
        for over in ({"low": 2}, {"high": float("inf")}, {"actual": None}, {"actual": True}):
            with self.assertRaises(TypeError):
                coverage([{**good, **over}], level=0.9)
        rows = r.forecasts(lambda q: q, 60)
        for over in ({"label": True}, {"label": 2}, {"entity": ""}, {"p": -0.1}, {"p": "0.5"}):
            with self.assertRaises(TypeError):
                compare([{**rows[0], **over}, *rows[1:]], rows, seed="s", min_effect=0.05, costs=r.COSTS)
        for baseline in ([{**rows[0], "entity": "other"}, *rows[1:]], [{**rows[0], "p": None}, *rows[1:]], [{**rows[0], "id": "z"}, *rows[1:]]):
            with self.assertRaises(TypeError):
                compare(rows, baseline, seed="s", min_effect=0.05, costs=r.COSTS)
        self.assertEqual(average_precision([{"p": 1, "label": 1}, {"p": 0, "label": 0}]), 1)

    def test_shift_needs_enough_rows_and_sees_a_source_that_answers_less(self):
        same = [i / 100 for i in range(400)]
        self.assertEqual(feature_shift(same, same)["status"], "no_shift_shown")
        self.assertEqual(feature_shift([*same, *[None] * 200], [*same, *[None] * 200])["status"], "no_shift_shown")
        self.assertEqual(feature_shift(same, [*same, *[None] * 40])["status"], "moved")
        self.assertEqual(result_shift((0, 0), (90, 100), target=0.8)["status"], "unknown")
        self.assertEqual(result_shift((100, 100), (180, 200), target=0.8)["status"], "fell")

    def test_limits(self):
        self.assertEqual(limit_problems(r.LIMITS), [])
        for over in (
            {"loads": [1, 1]},
            {"loads": [0, 1]},
            {"loads": (1, 2)},
            {"max_load_ms": -1},
            {"max_load_ms": True},
            {"max_load_ms": float("inf")},
            {"context_tokens": 0},
        ):
            self.assertEqual(limit_problems({**r.LIMITS, **over}), ["limits"], over)
        with self.assertRaises(TypeError):
            resource_verdict([], r.LIMITS, weights="latest", host="h")

        def of(**over):
            v = resource_verdict([r.trial(1), r.trial(2, **over)], r.LIMITS, weights=r.WEIGHTS, host="h")
            return v["verdict"], [*v["against"], *v["missing"]]

        self.assertEqual(of(warm={"decode_tokens_per_s_p50": 10}, load_ms=60000), ("go", []))  # exactly at the limits
        self.assertEqual(of(kind="estimate"), ("defer", ["load_2:not_a_measurement"]))
        self.assertEqual(of(identity={"weights_sha256": r.WEIGHTS, "runtime_sha256": None}), ("defer", ["load_2:other_artifact"]))
        self.assertEqual(of(host="other"), ("defer", ["load_2:other_host"]))
        self.assertEqual(of(context_tokens=4096), ("defer", ["load_2:other_context"]))
        changed = {**r.trial(2), "swap_bytes": 9}
        self.assertEqual(resource_verdict([r.trial(1), changed], r.LIMITS, weights=r.WEIGHTS, host="h")["verdict"], "defer")
        # A foreign trial cannot stop a candidate, whatever another trial shows.
        both = [r.trial(1, kind="estimate"), r.trial(2, swap_bytes=1)]
        self.assertEqual(resource_verdict(both, r.LIMITS, weights=r.WEIGHTS, host="h")["verdict"], "defer")


class TimeAndSets(unittest.TestCase):
    def test_the_first_and_last_allowed_moment(self):
        at = r.day(0)
        self.assertEqual(dataset_problems([*r.ROWS[1:], r.row(0, feature={"event_at": at, "observed_at": at})]), [])
        for over in ({"entity": ""}, {"id": ""}, {"features": []}, {"features": {"depth": {"value": 1}}}, {"note": "x"}):
            self.assertEqual(dataset_problems([*r.ROWS[1:], {**r.ROWS[0], **over}]), ["structure"], over)
        for over in ({"resolved_at": "later"}, {"feature": {"observed_at": "x"}}, {"feature": {"event_at": "x"}}):
            self.assertTrue(dataset_problems([*r.ROWS[1:], r.row(0, **over)]), over)
        one_label = [{**row, "label": 1, "features": {"depth": {**row["features"]["depth"], "value": 1}}} for row in r.ROWS]
        self.assertNotIn("feature_is_the_label:depth", dataset_problems(one_label))

    def test_folds_and_forecasts_that_cannot_be_read(self):
        good = {"train": ["r1"], "test": ["r10"]}
        for folds, embargo in (([], 24), (None, 24), ([good], None), ([{"train": [], "test": ["r10"]}], 24), ([{"train": ["r1"], "test": []}], 24), ([{**good, "x": 1}], 24)):
            self.assertTrue(fold_problems(r.ROWS, folds, embargo_hours=embargo, grouped=False), folds)
            self.assertFalse(dataset_report(r.ROWS, folds, embargo_hours=embargo or 0, grouped=False)["clean"] and embargo == 24)
        for starts in ([r.day(20)], [r.day(30), r.day(20)], [r.day(20), "soon"], [r.day(20), r.day(20)]):
            with self.assertRaises(TypeError):
                walk_forward(r.ROWS, starts=starts, embargo_hours=24)
        sure = [{"row": "r10", "p": p, "made_at": r.day(10)} for p in (0, 1)]
        self.assertEqual([forecast_problems(r.ROWS, [good], [f]) for f in sure], [[], []])
        for given in (None, [{"row": "r10", "p": 0.5}], [{**sure[0], "p": "0.5"}], [{**sure[0], "made_at": "now"}], [{**sure[0], "made_at": r.day(12)}]):
            self.assertTrue(forecast_problems(r.ROWS, [good], given), given)

    def test_commitments_and_sets(self):
        good = {"purpose": "p", "custodian": "custodian-a", "at": c.DAYS[0]}
        for over in ({"purpose": ""}, {"custodian": ""}, {"at": "soon"}):
            with self.assertRaises(TypeError):
                commit_secret(c.A, **{**good, **over})
        commitment = commit_secret(c.A, **good)
        given = {"secret": c.A, "seed": "x", "candidate_digest": c.CANDIDATE, "frozen_at": c.DAYS[1], "measured_from": c.DAYS[2], "builders": ["b"]}
        for over, why in (({"builders": []}, "custodian_not_independent"), ({"frozen_at": None}, "not_committed_before_the_candidate"), ({"measured_from": None}, "not_committed_before_the_candidate"), ({"candidate_digest": "x"}, "not_revealed"), ({"secret": b"x"}, "not_revealed")):  # fmt: skip
            self.assertIn(why, reveal_problems(commitment, **{**given, **over}))
        self.assertEqual(reveal_problems(seal({**commitment, "schema": "x"}), **given), ["commitment_missing"])
        row = {"id": "x", "state": "sealed", "cases": 1, "families": 1, "digest": c.ONE, "reason": "r"}
        for over in ({"state": "open"}, {"digest": "x"}, {"reason": ""}, {"note": "x"}):
            self.assertIn("set", ledger_problems({"schema": "dsi.case-sets/1", "sets": [{**row, **over}]}, {}), over)
        self.assertEqual(ledger_problems({"schema": "dsi.case-sets/1", "sets": None}, {}), ["structure"])
        self.assertIsNone(may_qualify({"sets": [row]}, c.ONE))
        with self.assertRaises(TypeError):
            spend({"sets": [row]}, "x", "")


if __name__ == "__main__":
    unittest.main()
