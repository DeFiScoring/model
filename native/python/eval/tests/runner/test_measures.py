"""Measures beside pass and fail, and the agreement of repeated runs."""

import unittest
from copy import deepcopy
from decimal import Decimal

from dsi_eval.core.canonical import seal
from dsi_eval.core.exact import is_exact
from dsi_eval.runner.arms import local_model
from dsi_eval.runner.measures import measures, repeatability
from dsi_eval.runner.score import score_run

from .support import ONES, SET, USAGE, go, member, part, right

EXPECTED = {a["id"]: a["expected"] for a in SET.answers if a["type"] == "json"}


def scored_run(cases, reply, usage=USAGE, step=5):
    run = go(local_model("m", member(reply, usage=usage), "test-double"), cases, step=step)
    return run, score_run(run, slots=cases.slots, tasks=cases.tasks, answers=cases.answers)


def measured(cases, reply, usage=USAGE):
    return measures(*scored_run(cases, reply, usage), cases.answers)


class Measures(unittest.TestCase):
    def test_citations_numbers_abstention_and_memory_are_counted_from_the_run(self):
        cited = [k for k, e in EXPECTED.items() if isinstance(e.get("citations"), list)]
        refuse = [k for k, e in EXPECTED.items() if e.get("abstain")]
        cases = part([*cited, *refuse, "qnt-004"])
        ok = measured(cases, right, {**USAGE, "peak_bytes": 7})
        self.assertEqual((ok["citations"]["exact"], ok["citations"]["precision"], ok["citations"]["recall"]), (len(cited), 1, 1))
        self.assertEqual((ok["numbers"]["exact_rate"], ok["abstention"]["precision"], ok["abstention"]["recall"], ok["resources"]["peak_bytes"]), (1, 1, 1, 7))

        def careless(task):
            expected = EXPECTED[task["id"]]
            if expected.get("citations"):
                return {"answer": {**expected, "citations": [*expected["citations"], "invented"]}}
            return {"answer": {"value": "1"}} if expected.get("abstain") else right(task)

        bad = measured(cases, careless)
        self.assertEqual((bad["citations"]["exact"], bad["citations"]["recall"], bad["citations"]["wrong"]), (0, 1, len(cited)))
        self.assertLess(bad["citations"]["precision"], 1)
        self.assertEqual(bad["abstention"]["answered_without_basis"], len(refuse))
        self.assertEqual((bad["resources"]["peak_bytes"], bad["resources"]["peak_unknown_tasks"]), (None, len(cases.tasks)))
        silent = measured(cases, lambda t: {"abstain": "unsure"})
        self.assertEqual(silent["abstention"]["precision"], 0)
        self.assertEqual((silent["citations"]["precision"], silent["citations"]["recall"]), (None, 0))  # no citation has no precision
        self.assertEqual((silent["numbers"]["exact_rate"], silent["numbers"]["wrong_value"]), (0, 0))

    def test_a_wrong_number_has_a_size(self):
        one, near = part(["qnt-004"]), deepcopy(EXPECTED["qnt-004"])
        field = next(k for k, v in near.items() if isinstance(v, str) and is_exact(v))
        near[field] = str(Decimal(near[field]) * 2)
        run, scored = scored_run(one, lambda t: {"answer": near})
        x = measures(run, scored, one.answers)
        self.assertEqual((x["numbers"]["wrong_value"], x["numbers"]["worst_error_bps"]), (1, 10_000))
        for change in ((run, seal({**scored, "run_digest": ONES})), (run, {**scored, "rows": []}), ({**run, "evidence": "measured"}, scored)):
            with self.assertRaisesRegex(TypeError, "run_and_score_differ"):
                measures(*change, one.answers)

    def test_a_number_with_an_exponent_is_wrong_and_has_no_size(self):
        """The reference stopped with an error on this answer of an arm."""
        x = measured(part(["qnt-004"]), lambda t: {"answer": dict.fromkeys(EXPECTED["qnt-004"], 1e21)})
        self.assertGreater(x["numbers"]["wrong_value"], 0)
        self.assertIsNone(x["numbers"]["worst_error_bps"])

    def test_a_truth_value_is_not_a_number_and_an_equal_double_is_the_same_number(self):
        name = next(k for k, e in EXPECTED.items() if any(isinstance(v, bool) for v in e.values()))
        x = measured(part([name]), lambda t: {"answer": {k: float(v) if type(v) is int else v for k, v in EXPECTED[name].items()}})
        self.assertEqual(x["numbers"]["fields"], x["numbers"]["exact"])


class Repeats(unittest.TestCase):
    def test_repeated_runs_show_unstable_tasks(self):
        cases = part(["pro-001", "qnt-001", "chn-001"])

        def run(n):
            return scored_run(cases, lambda t: {"answer": {"x": 1}} if t["id"] == "qnt-001" and n == 1 else right(t), step=5 + n)[1]

        runs = [run(n) for n in range(3)]
        r = repeatability(runs)
        self.assertEqual((r["always_passed"], r["unstable"], r["runs"]), (2, ["qnt-001"], 3))
        a, b = runs[:2]
        for bad in ([a, a], [a], [], [a, {**b, "rows": []}], [a, seal({**b, "status": "unrun"})], [a, seal({**b, "config_digest": ONES})]):
            with self.assertRaisesRegex(TypeError, "repeated runs"):
                repeatability(bad)
