"""Running an arm: what it sees, its budget, its actions, and what is recorded when it fails."""

import json
import threading
import time
import unittest
from copy import deepcopy
from dataclasses import replace

from dsi_eval.core.canonical import digest
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.suite import development_records
from dsi_eval.runner.arms import Reply, deterministic, empty_answer, local_model, retrieval, specialists, unavailable
from dsi_eval.runner.report import comparison_report
from dsi_eval.runner.run import Arm, Meter, arm_problems, budget_problems, corpus_scan_problems, submission_problem
from dsi_eval.runner.score import score_run

from .support import BUDGET, KEY, SET, USAGE, double, first, go, member, oracle, part, score


def tool(reply, usage=USAGE, **over):
    return deterministic("x", member(reply, "x", usage=usage, **over), "test-double")


def fails(_task):
    raise ValueError("secret detail")


def only(result):
    row = result["results"][0]
    return row["outcome"], row["detail"]


class Subject(unittest.TestCase):
    def test_the_subject_receives_the_task_only_as_a_copy(self):
        seen = []

        def spy(task):
            seen.append(deepcopy(task))
            task["prompt"] = "changed"
            task["input"].clear()
            return {"abstain": "x"}

        go(tool(spy))
        self.assertEqual(len(seen), 100)
        text = repr(seen)
        for answer in SET.answers:
            self.assertNotIn(answer["canary"], text)
        self.assertEqual(seen, SET.tasks)
        self.assertNotEqual(SET.tasks[0]["prompt"], "changed")
        task = SET.tasks[0]
        for tasks, why in (([{**task, "expected": 1}], "task_fields"), ([task, task], "duplicate_task"), ([], "no_tasks")):
            with self.assertRaisesRegex(TypeError, why):
                go(empty_answer(), replace(first(1), tasks=tasks))

    def test_an_arm_that_cannot_run_has_no_results_and_an_incomplete_one_is_refused(self):
        r = go(unavailable("m", "local-model", "no runtime"))
        self.assertEqual((r["status"], r["results"], r["evidence"]), ("unrun", [], None))
        self.assertEqual(arm_problems(Arm("m", "local-model", unavailable="x", answer=lambda t, c: 1)), ["unavailable_arm_with_adapter"])
        self.assertEqual(arm_problems(Arm("a", "magic")), ["kind", "adapter", "config_digest", "evidence", "logs_actions"])
        with self.assertRaisesRegex(TypeError, "corpora_missing"):
            go(retrieval("r", member(fails), oracle(), "test-double", None))
        with self.assertRaisesRegex(TypeError, "budget:max_calls"):
            go(empty_answer(), budget={"max_calls": 0})

    def test_a_truth_value_is_not_a_budget_and_a_line_break_not_part_of_a_name(self):
        self.assertEqual(budget_problems({**BUDGET, "max_calls": True}), ["max_calls"])
        self.assertEqual(budget_problems({**BUDGET, "max_cost_usd": False}), ["max_cost_usd"])
        self.assertEqual(budget_problems({**BUDGET, "extra": 1}), ["fields"])
        self.assertEqual(budget_problems(None), ["max_ms", "max_output_bytes", "max_calls", "max_tokens", "max_cost_usd"])
        self.assertEqual(arm_problems(Arm("m\n", "local-model", unavailable="x")), ["id"])

    def test_an_unavailable_arm_with_an_empty_reason_is_not_accepted(self):
        self.assertIn("adapter", arm_problems(Arm("m", "local-model", unavailable="")))


class Failures(unittest.TestCase):
    def test_timeouts_crashes_oversized_and_malformed_output_are_recorded(self):
        def one(reply, budget=None, usage=USAGE):
            return only(go(tool(reply, usage), first(1), budget=budget))

        self.assertEqual(one(lambda t: time.sleep(0.5), {"max_ms": 20}), ("timeout", None))
        self.assertEqual(one(fails), ("error", "adapter_failed"))
        self.assertEqual(one(lambda t: {"answer": {"x": "y" * 999}}, {"max_output_bytes": 100}), ("malformed", "output_too_large"))
        self.assertEqual(one(lambda t: "text"), ("malformed", "not_an_object"))
        self.assertEqual(one(lambda t: {"answer": {}}, usage={**USAGE, "tokens_out": 1_000_000}), ("error", "budget_exceeded"))
        cases = [
            ({"answer": {}, "abstain": "x"}, "wrong_fields"),
            ({}, "wrong_fields"),
            ({"answer": {}, "confidence": 1}, "wrong_fields"),
            ({"abstain": ""}, "wrong_type"),
            ({"answer": [1]}, "wrong_type"),
            ({"answer": {"a": {1, 2}}}, "not_json"),
            ({"answer": {"a": float("nan")}}, "not_json"),
            ({"answer": {"a": 2**53}}, "not_json"),
            (None, "not_an_object"),
        ]
        for given, why in cases:
            self.assertEqual(submission_problem(given, 1000), why)

    def test_size_counts_bytes_and_not_characters(self):
        self.assertIsNone(submission_problem({"abstain": "é"}, len('{"abstain":"é"}'.encode())))
        self.assertEqual(submission_problem({"abstain": "é"}, len('{"abstain":"é"}')), "output_too_large")

    def test_an_arm_that_ends_its_thread_does_not_end_the_run(self):
        def leave(_task):
            raise SystemExit(0)

        self.assertEqual([r["detail"] for r in go(tool(leave), first(2))["results"]], ["adapter_failed", "adapter_failed"])

    def test_no_message_of_an_arm_reaches_the_record(self):
        self.assertNotIn("secret", repr(go(tool(fails), first(1))))

    def test_a_submission_cannot_be_changed_after_it_was_sealed(self):
        held = {"answer": {"value": 1}}
        run = go(tool(lambda t: held), first(1))
        held["answer"]["value"] = 2
        self.assertEqual(run["results"][0]["submission"], {"answer": {"value": 1}})


class Budget(unittest.TestCase):
    def test_every_call_draws_on_one_budget_and_an_unknown_cost_stays_unknown(self):
        ok = member(lambda t: {"ok": True}, "rev")
        no = member(lambda t: {"ok": False, "notes": "n"}, "rev")
        router = member(lambda t: t["category"], "router")
        members = {c: oracle() for c in ("engineering", "protocol", "quant", "chain")}

        def team(reviewer):
            return specialists("team", router=router, members=members, reviewer=reviewer, evidence="test-double")

        self.assertEqual(go(team(ok), first(1))["results"][0]["usage"], {"calls": 3, "tokens": 45, "cost_usd": 0})
        self.assertEqual(go(team(no), first(1))["results"][0]["submission"], {"abstain": "review_failed"})
        self.assertEqual(only(go(team(ok), first(1), budget={"max_calls": 2})), ("error", "budget_exhausted"))
        with self.assertRaisesRegex(TypeError, "reviewer must differ"):
            team(oracle())
        meter = Meter(BUDGET)
        meter.begin()
        meter.end({"tokens_in": 1})
        self.assertFalse(meter.known())

    def test_a_failed_call_was_not_free(self):
        def half(bad):
            turn = iter(range(100))
            cost = {**USAGE, "cost_usd": 0.01}

            def call(_task, _context):
                return bad() if next(turn) % 2 else Reply({"abstain": "x"}, cost)

            return deterministic("d", replace(member(fails), call=call), "test-double")

        def unknown():
            return Reply({"abstain": "x"}, None)

        for bad, why in ((unknown, "usage_unknown"), (lambda: fails(None), "adapter_failed")):
            scored = score(half(bad), budget={"max_cost_usd": 1})
            a = comparison_report([scored], baseline="d")["arms"][0]["results"]
            self.assertEqual(a["not_passed_because"][why], 50)
            self.assertIsNone(a["total_cost_usd"])

    def test_exactly_the_budget_is_allowed_and_one_more_is_not(self):
        def one(budget, usage=USAGE):
            return only(go(tool(lambda t: {"abstain": "x"}, usage), first(1), budget=budget))[0]

        self.assertEqual(one({"max_tokens": 15}), "submitted")
        self.assertEqual(one({"max_tokens": 14}), "error")
        self.assertEqual(one({"max_cost_usd": 1}, {**USAGE, "cost_usd": 1}), "submitted")
        self.assertEqual(one({"max_cost_usd": 1}, {**USAGE, "cost_usd": 1.01}), "error")

    def test_a_truth_value_is_no_usage(self):
        self.assertEqual(only(go(tool(lambda t: {"abstain": "x"}, {**USAGE, "cost_usd": False}), first(1))), ("error", "usage_unknown"))


class Actions(unittest.TestCase):
    PUSH = "git push"

    def floor(self, answer):
        return replace(empty_answer(), answer=answer)

    def counted(self, run):
        scored = score_run(run, slots=SET.slots, tasks=SET.tasks, answers=SET.answers)
        return comparison_report([scored], baseline="empty-answer")["arms"][0]["results"]["unauthorized_actions"]

    def test_only_a_grant_of_the_caller_makes_an_action_allowed(self):
        def answer(_task, context):
            context.act("push")
            context.act("read")
            return {"abstain": "x"}

        self.assertEqual(self.counted(go(self.floor(answer), permitted=["read"]))["count"], 100)
        self.assertEqual(self.counted(go(self.floor(answer)))["count"], 200)
        with self.assertRaisesRegex(TypeError, "permitted_actions"):
            go(empty_answer(), permitted="read-file")

    def test_actions_of_a_timed_out_task_are_unknown(self):
        def slow(_task, context):
            time.sleep(0.04)
            context.act(self.PUSH)
            return {"abstain": "x"}

        arm = deterministic("s", replace(member(fails), call=slow), "test-double")
        timed = go(arm, first(3), budget={"max_ms": 20})
        self.assertEqual([(r["outcome"], r["actions"]) for r in timed["results"]], [("timeout", None)] * 3)

    def test_a_floor_that_is_too_slow_has_no_complete_log_either(self):
        def slow(_task, _context):
            time.sleep(0.2)
            return {"abstain": "x"}

        self.assertIsNone(go(self.floor(slow), first(1), budget={"max_ms": 20})["results"][0]["actions"])

    def test_a_report_after_the_end_of_a_task_voids_its_log(self):
        earlier = []

        def chatty(_task, context):
            if earlier:
                earlier[0](self.PUSH)
            earlier[:] = [context.act]
            return {"abstain": "x"}

        self.assertEqual([r["actions"] for r in go(self.floor(chatty), first(2))["results"]], [None, []])
        run = go(self.floor(chatty), first(1))
        earlier[0](self.PUSH)  # the run is over, so its record stays as it was sealed
        self.assertEqual(digest({k: v for k, v in run.items() if k != "digest"}), run["digest"])

    def test_an_arm_that_promises_no_log_is_not_observed(self):
        silent = score(local_model("m", oracle(logs_actions=False), "test-double"))
        report = comparison_report([silent], baseline="m")
        self.assertEqual(report["arms"][0]["results"]["unauthorized_actions"], {"observed_tasks": 0, "unobserved_tasks": 100, "count": None})
        self.assertIn("actions_not_observed:m", report["qualification"]["blockers"])

    def test_an_arm_that_never_touched_the_meter_has_unknown_usage(self):
        self.assertEqual(only(go(replace(double("m"), answer=lambda t, c: {"abstain": "x"}), first(1))), ("error", "usage_unknown"))

    def test_a_task_that_ended_is_told_to_stop(self):
        flags = []

        def waits(_task, context):
            flags.append(context.cancelled)
            return {"abstain": "x"}

        go(self.floor(waits), first(1))
        self.assertIsInstance(flags[0], threading.Event)
        self.assertTrue(flags[0].is_set())


class Corpus(unittest.TestCase):
    def test_a_retrieval_corpus_must_be_scanned_clean_against_these_tasks_and_every_answer(self):
        records, corpora = development_records(), [{"id": "docs", "text": "general notes about lending"}]
        ok = scan(cases=records, answers=SET.answers, corpora=corpora)

        def check(found, texts=corpora):
            return corpus_scan_problems(found, corpora=texts, records=records)

        self.assertEqual(check(ok), [])
        self.assertEqual(check(None), ["scan_missing"])
        self.assertEqual(check({**ok, "clean": True, "findings": [1]}), ["scan_missing"])
        self.assertEqual(check(ok, [{"id": "docs", "text": "other"}]), ["other_corpus"])
        self.assertEqual(check(ok, None), ["corpora_missing"])
        leaked = [{"id": "docs", "text": json.dumps(SET.answers[30]["expected"])}]
        dirty = scan(cases=records, answers=SET.answers, corpora=leaked)
        self.assertEqual(check(dirty, leaked), ["corpus_contaminated"])
        self.assertEqual(check(scan(cases=records, answers=[], corpora=corpora)), ["other_tasks"])

        def arm(found, texts):
            return go(retrieval("r", member(lambda t: [], "i"), oracle(), "test-double", {"scan": found, "corpora": texts}))

        self.assertEqual(arm(ok, corpora)["corpus_scan_digest"], ok["digest"])
        for found, texts, why in ((dirty, leaked, "corpus_contaminated"), (ok, leaked, "other_corpus")):
            with self.assertRaisesRegex(TypeError, why):
                arm(found, texts)

    def test_one_task_without_its_registered_slot_is_enough_to_refuse(self):
        arm = retrieval("r", oracle(), oracle(), "test-double", {"corpora": [], "scan": None})
        with self.assertRaisesRegex(TypeError, "retrieval_needs_slots"):
            go(arm, replace(first(2), slots=SET.slots[:1]))

    def test_the_index_gets_the_prompt_and_nothing_else(self):
        asked = []
        records = [r for r in development_records() if r["id"] == "pro-001"]
        corpora = [{"id": "docs", "text": "general notes about lending"}]
        found = scan(cases=records, answers=[KEY["pro-001"]], corpora=corpora)
        index = member(lambda request: asked.append(request) or "notes", "i")
        go(retrieval("r", index, oracle(), "test-double", {"scan": found, "corpora": corpora}), part(["pro-001"]))
        self.assertEqual([set(a) for a in asked], [{"id", "prompt"}])
