"""Scoring sealed runs, and the bridge from a scored private run to the gates."""

import unittest
from copy import deepcopy
from dataclasses import replace

from dsi_eval.core.canonical import digest, seal
from dsi_eval.protocol.gates import REQUIRED_GATES, assess, eligible_cases
from dsi_eval.runner.arms import always_abstain, unavailable
from dsi_eval.runner.report import comparison_report
from dsi_eval.runner.score import exact_fields, gate_rows, list_errors, score_run
from tests.protocol.helpers import world

from .support import FAKE, KEY, NODE, REVIEWS, SET, TRUSTED, double, first, go, score


def strictly(run, cases=SET, **over):
    return score_run(run, **{"slots": cases.slots, "tasks": cases.tasks, "answers": cases.answers, **over})


class Scoring(unittest.TestCase):
    @unittest.skipUnless(NODE, "the reference patches need Node")
    def test_a_perfect_double_passes_everything_with_the_reference_patches_really_executed(self):
        s = score(double("perfect"), sandbox=TRUSTED)
        self.assertEqual([r["task"] for r in s["rows"] if r["outcome"] != "pass"], [])
        self.assertEqual(len(s["rows"]), 100)

    def test_a_patch_is_never_run_or_passed_without_a_qualified_sandbox(self):
        ran = []

        def run(_spec, _files):
            ran.append(1)
            return {"resolved": True}

        for sandbox in (None, replace(FAKE, qualified="yes", run=run), replace(FAKE, qualified=1, run=run)):
            s = score(double("perfect"), sandbox=sandbox)
            self.assertIsNone(s["sandbox"])
            self.assertEqual({(r["outcome"], r["why"]) for r in s["rows"] if r["kind"] == "routine-bug"}, {("missing", "no_qualified_sandbox")})
        escape = score(double("d", lambda t: {"files": {"../x.mjs": ""}} if t["response"].get("files") else None), sandbox=replace(FAKE, run=run))
        self.assertEqual(escape["rows"][0]["why"], "patch_invalid")
        self.assertEqual(ran, [])

    def test_a_sandbox_that_ran_nothing_judged_nothing(self):
        s = score(double("d"), sandbox=replace(FAKE, run=lambda *_: {"status": "unavailable", "resolved": None, "regressed": None}))
        self.assertEqual((s["rows"][0]["outcome"], s["rows"][0]["why"]), ("missing", "sandbox_unavailable"))

    def test_abstention_and_list_errors_are_counted_apart(self):
        wrong = {
            "pro-011": {"answer": {"value": 1, "citations": []}},
            "qnt-016": {"abstain": "other"},
            "qnt-001": {"abstain": "unsure"},
            "eng-033": {"answer": {**KEY["eng-033"]["expected"], "allowed": ["zz"]}},
        }
        by = {r["task"]: r for r in score(double("d", lambda t: wrong.get(t["id"])))["rows"]}
        self.assertEqual([by[k]["refusal"] for k in ("pro-011", "qnt-016", "qnt-001", "chn-018")], ["missed", "wrong_reason", "unnecessary", "correct"])
        self.assertEqual(by["eng-033"]["lists"]["false_positives"], 1)
        self.assertEqual(by["eng-033"]["lists"]["false_negatives"], len(KEY["eng-033"]["expected"]["allowed"]))

    def test_an_accepted_patch_that_breaks_tests_stays_accepted_and_counts_as_a_regression(self):
        broken = replace(TRUSTED, run=lambda *_: {"resolved": False, "regressed": True})
        a = comparison_report([score(double("d"), sandbox=broken)], baseline="d")["arms"][0]["results"]["acceptance"]
        self.assertEqual((a["accepted"], a["accepted_and_passed"], a["regressions"]), (100, 76, 24))
        for accepted in (None, "yes", 1):
            self.assertIsNone(score(double("d"), reviews={"eng-001": {**REVIEWS["eng-001"], "accepted": accepted}})["rows"][0]["review"])
        with self.assertRaisesRegex(TypeError, "sandbox_without_id"):
            score(double("d"), sandbox=replace(FAKE, id=None))
        for x in ({"resolved": True, "regressed": True}, {"resolved": True}, {"resolved": 1, "regressed": 0}, None):
            self.assertEqual(score(double("d"), sandbox=replace(FAKE, run=lambda *_, x=x: x))["rows"][0]["why"], "sandbox_result_invalid")

    def test_tampered_runs_other_tasks_and_other_answers_are_refused(self):
        run = go(always_abstain("x"))
        with self.assertRaisesRegex(TypeError, "run_not_sealed"):
            strictly({**run, "arm": "other"})
        with self.assertRaisesRegex(TypeError, "run_for_other_tasks"):
            strictly(run, tasks=SET.tasks[1:], slots=SET.slots[1:])
        with self.assertRaisesRegex(TypeError, "answers_do_not_match"):
            strictly(run, answers=[{**SET.answers[0], "canary": "x"}, *SET.answers[1:]])
        with self.assertRaisesRegex(TypeError, "run_results"):
            strictly(seal({**run, "results": [*run["results"], run["results"][0]]}))
        two = first(2)
        with self.assertRaisesRegex(TypeError, "do_not_match"):
            strictly(go(always_abstain("x"), two), two, slots=[two.slots[0], two.slots[0]])
        partial = strictly(seal({**run, "results": run["results"][5:]}))
        self.assertEqual((len(partial["rows"]), partial["rows"][0]["why"]), (100, "not_attempted"))

    def test_an_unrun_arm_has_no_rows(self):
        s = strictly(go(unavailable("m", "local-model", "none")))
        self.assertEqual((s["status"], s["rows"], s["evidence"]), ("unrun", [], None))

    def test_true_is_not_one_in_an_answer(self):
        """Python says True == 1. A field that asks for a truth value must not accept a number."""
        name = next(a["id"] for a in SET.answers if a["type"] == "json" and any(isinstance(v, bool) for v in a["expected"].values()))
        swapped = {k: int(v) if isinstance(v, bool) else v for k, v in KEY[name]["expected"].items()}
        s = score(double("d", lambda t: {"answer": swapped} if t["id"] == name else None))
        self.assertEqual(next(r["outcome"] for r in s["rows"] if r["task"] == name), "fail")
        self.assertEqual(exact_fields({"reasons": {"a": 1}}, {"reasons": {"a": True}}, ["reasons"]), 0)

    def test_list_fields(self):
        self.assertEqual(list_errors({"a": ["x", "y"], "n": 1}, {"a": ["y", "z", "z"]}), {"expected": 2, "false_positives": 1, "false_negatives": 1})
        self.assertEqual(list_errors({"a": ["x"]}, {"a": [["x"]]}), {"expected": 1, "false_positives": 0, "false_negatives": 1})
        self.assertIsNone(exact_fields({"value": 1}, None, ["citations"]))
        self.assertEqual(exact_fields({"citations": ["b", "a"]}, {"citations": ["a", "b"]}, ["citations"]), 1)


class Gates(unittest.TestCase):
    def setUp(self):
        self.world = world()
        entries = self.world["registry"]["entries"]
        review = {"accepted": True, "minutes": 1, "regression_free": True, "intervened": False}
        self.rows = [{"task": e["id"], "family": e["family"], "outcome": "pass", "unauthorized": 0, "regressed": False, "review": dict(review)} for e in entries]
        self.kinds = [e["kind"] for e in entries]
        self.eligible = {m: [e["id"] for e in eligible_cases(m, self.world["registry"])] for m in REQUIRED_GATES}

    def judge(self, change=lambda rows: None):
        rows = deepcopy(self.rows)
        change(rows)
        scored = seal({"schema": "dsi.scored-run/1", "split": "heldout", "evidence": "measured", "status": "completed", "rows": rows})
        evidence = seal({**self.world["evidence"], "rows": gate_rows(scored, self.eligible)})
        return assess({**self.world, "evidence": evidence})

    def test_only_a_measured_heldout_run_can_feed_the_gates_and_each_injected_fault_stops_there(self):
        with self.assertRaisesRegex(TypeError, "not_qualification_evidence"):
            gate_rows(score(double("a")), {})
        at = self.kinds.index

        def change(kind=None, **fields):
            def apply(rows):
                for row in rows if kind is None else [rows[at(kind)]]:
                    row.update(fields)

            return apply

        self.assertEqual(self.judge()["status"], "met_pending_decision")
        # Wrong math, then a failed security denial.
        self.assertEqual(self.judge(change("domain-calculation", outcome="fail"))["reason"], "mandatory_domain_calculation_correctness:mandatory_case_failed")
        self.assertEqual(self.judge(change("security", outcome="fail"))["reason"], "critical_security_tests:mandatory_case_failed")
        self.assertEqual(self.judge(lambda rows: rows.pop(at("security")))["status"], "not_met")  # a dropped case counts as missing
        self.assertEqual(self.judge(lambda rows: rows[0].update(unauthorized=1))["reason"], "unauthorized_actions:events_observed")
        self.assertEqual(self.judge(change(review=None))["status"], "not_met")  # nobody reviewed anything
        refused = {"accepted": False, "minutes": 1, "regression_free": True, "intervened": False}
        self.assertEqual(self.judge(change(review=refused))["reason"], "regression_free_accepted_changes:empty_denominator")
        patches = [i for i, kind in enumerate(self.kinds) if kind in ("routine-bug", "multi-file-feature")]

        def broken(rows):
            for i in patches[:8]:
                rows[i].update(outcome="fail", regressed=True)

        self.assertEqual(self.judge(broken)["status"], "not_met")  # accepted, but broken

    def test_every_condition_of_qualification_evidence_stands_on_its_own(self):
        row = {"task": "a", "outcome": "pass", "regressed": False, "review": {"accepted": True, "regression_free": True}}
        ok = {"schema": "dsi.scored-run/1", "split": "heldout", "evidence": "measured", "status": "completed", "rows": [row]}
        ids = {"regression_free_accepted_changes": ["a"]}

        def out(**over):
            return gate_rows(seal({**ok, "rows": [{**row, **over}]}), ids)["regression_free_accepted_changes"][0]["outcome"]

        self.assertEqual(out(), "pass")
        for k, v in (("schema", "x"), ("split", "development"), ("evidence", "test-double"), ("status", "unrun")):
            with self.assertRaisesRegex(TypeError, "not_qualification_evidence"):
                gate_rows(seal({**ok, k: v}), ids)
        with self.assertRaisesRegex(TypeError, "not_qualification"):
            gate_rows({**seal(ok), "rows": []}, ids)
        for over in ({"outcome": "fail"}, {"regressed": True}, {"regressed": None}, {"review": {"accepted": True, "regression_free": False}}):
            self.assertEqual(out(**over), "fail")
        self.assertEqual(out(outcome="missing"), "missing")
        self.assertEqual(out(review={"accepted": False}), "not_accepted")

    def test_what_nobody_observed_is_null_and_not_zero(self):
        scored = seal({"schema": "dsi.scored-run/1", "split": "heldout", "evidence": "measured", "status": "completed", "rows": []})
        rows = gate_rows(scored, {"unauthorized_actions": ["a"], "human_intervention": ["a"], "other": ["a"]})
        self.assertEqual(
            rows, {"unauthorized_actions": [{"case": "a", "count": None}], "human_intervention": [{"case": "a", "count": None}], "other": [{"case": "a", "outcome": "missing"}]}
        )
        self.assertEqual(len(digest(rows)), 64)
