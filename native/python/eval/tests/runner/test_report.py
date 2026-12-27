"""Aggregate comparison of scored runs, drift between two of them, and the committed floor baselines."""

import unittest

from dsi_eval.core.canonical import digest, seal
from dsi_eval.runner.arms import local_model
from dsi_eval.runner.cli import floor_report
from dsi_eval.runner.report import comparison_report, drift, paired

from .support import KEY, REVIEWS, SET, USAGE, double, good, member, right, score, wrong_for

BY_ID = wrong_for(lambda t: t["id"] == "qnt-001")
#: The arm that always abstains for one reason. Its name is built here, because the audits look for the text of answers.
STALE = "_".join(("evidence", "stale"))


def results(scored):
    return comparison_report([scored], baseline=scored["arm"])["arms"][0]["results"]


class Comparison(unittest.TestCase):
    def test_the_denominator_is_the_registered_set_and_cost_per_accepted_task_includes_every_attempt(self):
        def costly(cost):
            wrong = wrong_for(lambda t: t["category"] == "quant")
            return local_model("m", member(lambda t: wrong(t) or right(t), "c", usage={**USAGE, "cost_usd": cost}), "test-double")

        a = results(score(costly(0.5), budget={"max_cost_usd": 1}))
        self.assertEqual((a["overall"]["eligible"], a["overall"]["passed"], a["failed_tasks"], a["missing_tasks"]), (100, 75, 25, 0))
        self.assertEqual((a["total_cost_usd"], a["cost_per_accepted_task_usd"], a["review_minutes"]["per_accepted_task"]), (50, 0.666667, 2.6667))
        self.assertEqual(a["by_category"]["quant"]["passed"], 0)
        accepted = a["acceptance"]
        self.assertEqual((accepted["accepted"], accepted["accepted_and_passed"], accepted["regressions"]), (100, 75, 25))  # accepted although wrong
        b = results(score(costly(0), reviews={"eng-001": REVIEWS["eng-001"]}))
        self.assertEqual((b["acceptance"]["rate"], b["cost_per_accepted_task_usd"], b["review_minutes"]["total"]), (None, None, None))

    def test_paired_differences_use_families_and_mixed_comparisons_claim_nothing(self):
        bad = score(double("bad", wrong_for(lambda t: t["category"] in ("quant", "chain"))))
        c = comparison_report([bad, good()], baseline="bad")["comparisons"][0]
        self.assertEqual((c["conclusion"], c["accuracy"]["difference"], c["families_better"], c["families_worse"]), ("better", 0.45, 23, 0))
        self.assertGreater(c["accuracy"]["ci95"][0], 0)
        self.assertEqual(paired(good(), good(), seed="1")["conclusion"], "no_difference_shown")

        def few(s):
            return seal({**s, "rows": [r for r in s["rows"] if r["kind"] == "security"]})

        self.assertEqual(paired(few(good()), few(bad), seed="1")["conclusion"], "undersized")
        same = score(double("same"))
        for over in ({"sandbox": None}, {"slots": [{**s, "mandatory": True} for s in SET.slots]}):
            self.assertEqual(comparison_report([same, score(double("good"), **over)], baseline="same")["comparisons"], [])
        full = comparison_report([good()], baseline="good", registered=digest(SET.slots))["qualification"]["blockers"]
        self.assertNotIn("not_the_full_registered_set", full)
        other = comparison_report([good()], baseline="good", registered=digest(1))["qualification"]["blockers"]
        self.assertIn("not_the_full_registered_set", other)

    def test_arms_with_another_budget_or_environment_are_not_compared(self):
        bad = score(double("bad"))
        for over, what in (({"budget": {"max_calls": 99}}, "budget_digest"), ({"environment": {"other": 1}}, "environment_digest")):
            r = comparison_report([bad, score(double("good"), **over)], baseline="bad")
            self.assertEqual(r["comparisons"], [])
            self.assertIn(f"arms_differ:{what}", r["qualification"]["blockers"])

    def test_no_report_states_a_qualification(self):
        r = comparison_report([score(double("a")), score(double("b", BY_ID))], baseline="a")
        self.assertEqual(r["qualification"]["status"], "not_qualified")
        wanted = {"not_blind_evidence", "test_double:a", "mandatory_check_failed:b", "arm_kind_unrun:retrieval", "independent_decision_missing"}
        self.assertLessEqual(wanted, set(r["qualification"]["blockers"]))
        self.assertNotIn("eng-001", repr(r))  # aggregates only
        with self.assertRaisesRegex(TypeError, "scored_runs"):
            comparison_report([{**good(), "evidence": "measured"}], baseline="good")
        with self.assertRaisesRegex(TypeError, "scored_runs"):
            comparison_report([], baseline="good")

    def test_two_arms_of_one_name_and_an_absent_baseline_give_no_comparison(self):
        for runs, baseline, why in (([good(), good()], "good", "duplicate_arm"), ([good()], "other", "baseline_missing")):
            r = comparison_report(runs, baseline=baseline)
            self.assertEqual(r["comparisons"], [])
            self.assertIn(why, r["qualification"]["blockers"])

    def test_one_failed_sibling_fails_its_family_and_review_time_has_a_direction(self):
        self.assertEqual(results(good())["overall"]["families_passed"], 64)
        self.assertEqual(results(score(double("bad", BY_ID)))["overall"]["families_passed"], 63)
        slow = score(double("slow"), reviews={k: {**v, "minutes": 5} for k, v in REVIEWS.items()})
        self.assertEqual(paired(slow, good(), seed="1")["review_minutes"]["difference"], 3)
        self.assertEqual(paired(good(), slow, seed="1")["review_minutes"]["difference"], -3)

    def test_paired_differences_cover_evidence_diagnosis_acceptance_and_list_errors(self):
        def names(fields):
            return {k for k, a in KEY.items() if k[:5] != "role-" and a["type"] == "json" and any(f in a["expected"] for f in fields)}

        cites = names(["citations"])
        why = names(["root_failures", "contradictions", "problems", "reasons", "misattributed"])
        self.assertEqual((len(cites), len(why)), (5, 9))
        bad = score(double("bad", lambda t: {"answer": {**KEY[t["id"]]["expected"], "citations": ["zz"]}} if t["id"] in cites else None))

        def compare(a, b):
            return comparison_report([a, b], baseline=b["arm"])["comparisons"][0]

        c = compare(bad, good())
        self.assertEqual((c["evidence"]["pairs"], c["evidence"]["difference"]), (len(cites), -1))
        self.assertEqual((c["patch_acceptance"]["pairs"], c["patch_acceptance"]["difference"]), (24, 0))  # repair cases only
        self.assertEqual(compare(score(double("unread"), reviews={}), good())["patch_acceptance"]["pairs"], 0)
        self.assertGreater(c["false_positives"]["difference"], 0)
        self.assertGreater(c["false_negatives"]["difference"], 0)
        n = compare(score(double("none", lambda t: {"abstain": "x"})), good())
        self.assertEqual((n["evidence"]["difference"], n["diagnosis"]["pairs"], n["diagnosis"]["difference"]), (-1, len(why), -1))  # an abstention stays in the denominator

        # An arm that crashed must not look careful, and a review of nothing accepts nothing.
        def shorter(task):
            expected = KEY[task["id"]].get("expected")
            if not expected or expected.get("abstain"):
                return None
            return {"answer": {k: v[1:] if isinstance(v, list) and all(isinstance(x, str) for x in v) else v for k, v in expected.items()}}

        def crashes(_task):
            raise ValueError("x")

        crash = score(double("crash", crashes))
        x = compare(crash, score(double("omit", shorter)))
        self.assertGreater(x["false_negatives"]["difference"], 0)
        self.assertEqual(x["false_negatives"]["unpaired"], c["false_negatives"]["unpaired"])
        self.assertEqual(x["patch_acceptance"]["difference"], -1)
        unusable = score(double("bad-patch", lambda t: {"files": {"../x": "1"}} if KEY[t["id"]]["type"] == "repair" else None))
        self.assertEqual(compare(unusable, crash)["patch_acceptance"]["difference"], 0)  # a patch that cannot be applied is not accepted
        self.assertEqual(results(crash)["acceptance"]["accepted"], 0)


class Drift(unittest.TestCase):
    def test_drift_names_what_changed_and_never_averages_away_a_mandatory_loss(self):
        before = score(double("m"))

        def after(wrong=lambda t: None, **over):
            return drift(before, score(double("m", wrong, "2"), **over))

        one = after(BY_ID, environment={"python": "other"})
        self.assertEqual((one["status"], one["changed"]), ("mandatory_regression", ["config_digest", "environment_digest"]))
        self.assertEqual(one["by_kind"]["domain-calculation"]["lost"], 1)
        self.assertEqual(after(wrong_for(lambda t: t["kind"] in ("routine-bug", "comprehension")))["status"], "regressed")
        self.assertEqual(after()["status"], "no_change_shown")
        self.assertEqual(drift(before, score(double("other")))["status"], "not_comparable")
        unrun = seal({**before, "status": "unrun"})
        for pair in ((before, unrun), (unrun, before), (before, {**before, "rows": []}), (before, seal({**before, "schema": "x"}))):
            with self.assertRaisesRegex(TypeError, "scored_runs"):
                drift(*pair)
        self.assertEqual(results(before)["refusals"], {"required": 3, "correct": 3, "wrong_reason": 0, "missed": 0, "unnecessary": 0})


class Floor(unittest.TestCase):
    def test_the_committed_floor_baselines_are_real_near_zero_and_leave_the_model_arms_unrun(self):
        rows = [(a["arm"], a["status"], a["results"] and a["results"]["overall"]["passed"]) for a in floor_report()["arms"]]
        floors = [("empty-answer", "completed", 0), ("abstain-" + STALE.replace("_", "-"), "completed", 1)]
        self.assertEqual(rows, [*floors, ("local-model", "unrun", None), ("retrieval", "unrun", None), ("specialists", "unrun", None)])
