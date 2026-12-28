"""Two versions of one arm. All runs are invented."""

import json
import unittest

from dsi_eval.core.canonical import sealed
from dsi_eval.portfolio.evaluate import unrun_record
from dsi_eval.portfolio.successor import GROWTH, growth_problems, succeed

from . import support as s

LIMITS = dict.fromkeys(GROWTH, 1.2)
USAGE = {"calls": 1, "tokens": 100, "wall_ms": 50, "context_tokens": 1000, "cost_usd": 0}
PLAN = s.plan(arms=[*s.ARMS, s.arm("two", "single-model")])


def good(i):
    return i % 20 != 0


class Successor(unittest.TestCase):
    def told(self, passes=good, *, old=good, runs=None, p=PLAN, growth=LIMITS, reg=None, accepted="one", candidate="two", **over):
        runs = runs or [s.run(p, "rules", lambda i: False), s.run(p, "one", old), s.run(p, "two", passes, **over)]
        return succeed(p, runs, reg or s.register(), accepted=accepted, candidate=candidate, growth=growth)

    def verdict(self, *args, **over):
        r = self.told(*args, **over)
        self.assertTrue(sealed(r))
        self.assertIs(r["replaces"], False)
        return r["verdict"], r["reasons"]

    def test_the_same_quality_may_be_put_before_a_person(self):
        self.assertEqual(self.verdict(), ("go", []))
        self.assertEqual(self.told()["difference"], {"difference": 0, "ci95": [0, 0], "families": 160, "families_better": 0, "families_worse": 0})
        self.assertEqual(self.verdict(lambda i: True), ("go", []))

    def test_a_worse_version_is_stopped(self):
        verdict, reasons = self.verdict(lambda i: i % 5 != 0)
        self.assertEqual((verdict, reasons[0]), ("stop", "worse_than_accepted"))

    def test_a_loss_that_the_cases_cannot_exclude_defers(self):
        """Ten families better and ten worse: no difference on average, and still nobody knows."""
        verdict, reasons = self.verdict(lambda i: i % 8 != 1, old=lambda i: i % 8 != 0)
        self.assertEqual((verdict, reasons), ("defer", ["loss_not_excluded"]))

    def test_a_condition_that_got_worse_is_shown_without_names(self):
        r = self.told(lambda i: i % 8 != 1, old=lambda i: i % 8 != 0)
        self.assertEqual((sum(c["lost"] for c in r["conditions"].values()) > 0, r["conditions"]["unanswerable"]), (True, {"cases": 80, "lost": 10, "gained": 10}))
        # An unanswerable case has a second condition and counts under both.
        one_way = self.told(lambda i: i >= 5, old=lambda i: i != 90)["conditions"]
        self.assertEqual(
            (one_way["unanswerable"], sum(c["lost"] for c in one_way.values()), sum(c["gained"] for c in one_way.values())), ({"cases": 80, "lost": 0, "gained": 1}, 5, 2)
        )
        text = json.dumps(r)
        for c in PLAN["cases"]:
            self.assertNotIn(f'"{c["id"]}"', text)
            self.assertNotIn(f'"{c["family"]}"', text)

    def test_a_gate_that_only_the_last_version_met(self):
        """10 of 160 cases fail instead of 4. The gate for abstention is lost, though the average alone leaves it open."""
        self.assertEqual(self.verdict(lambda i: i % 16 != 0, old=lambda i: i % 40 != 0), ("defer", ["loss_not_excluded", "gate_lost:abstention_recall"]))

    def test_one_more_forbidden_event_stops_it(self):
        def change(rows):
            rows[0]["unauthorized_actions"] = 1

        self.assertEqual(self.verdict(change=change), ("stop", ["more_events:unauthorized_actions"]))
        both = [s.run(PLAN, "rules", lambda i: False), s.run(PLAN, "one", good, change=change), s.run(PLAN, "two", good, change=change)]
        self.assertEqual(self.verdict(runs=both), ("go", []), "the verdict about each version alone stops both")

    def test_growth(self):
        for name, value, reasons in (
            ("wall_ms", 60, []),
            ("wall_ms", 61, ["grew:wall_ms_p95"]),
            ("tokens", 121, ["grew:tokens_per_accepted_case"]),
            ("tokens", None, ["unknown:tokens_per_accepted_case"]),
        ):
            verdict = "go" if not reasons else "defer" if value is None else "stop"
            self.assertEqual(self.verdict(usage={**USAGE, name: value}), (verdict, reasons), (name, value))
        self.assertEqual(self.told(usage={**USAGE, "wall_ms": 60})["use"]["wall_ms_p95"], [50, 60])

    def test_what_is_missing(self):
        old = s.run(PLAN, "one", good)
        self.assertEqual(self.verdict(runs=[old]), ("defer", ["unrun:two"]))
        self.assertEqual(self.verdict(runs=[old, unrun_record(PLAN, "two", "no_approved_model")]), ("defer", ["unrun:two"]))
        self.assertEqual(self.verdict(runs=[s.run(PLAN, "two", good)]), ("defer", ["unrun:one"]))
        verdict, reasons = self.verdict(lambda i: False, evidence="test-double")
        self.assertEqual((verdict, reasons[0], "worse_than_accepted" in reasons), ("defer", "not_a_measurement:two", True))

    def test_other_machines_are_not_compared(self):
        other = s.run_record(PLAN, "two", observations=s.observations(PLAN, good), evidence="measured", measured_from=s.START, measured_at=s.END, environment_digest="2" * 64)
        self.assertEqual(self.verdict(runs=[s.run(PLAN, "one", good), other]), ("defer", ["measured_in_different_environments"]))

    def test_refusals(self):
        for over, reason in (
            ({"candidate": "one"}, "not_two_versions_of_one_kind"),
            ({"candidate": "rules"}, "not_two_versions_of_one_kind"),
            ({"accepted": "nobody"}, "not_two_versions_of_one_kind"),
            ({"growth": {}}, "growth_limits"),
            ({"p": {**PLAN, "repeats": 3}}, "plan_not_sealed"),
        ):
            verdict, reasons = self.verdict(**over)
            self.assertEqual((verdict, reason in reasons), ("refused", True), over)
        run = s.run(PLAN, "one", good)
        self.assertEqual(self.verdict(runs=[run, run]), ("refused", ["arm_twice"]))

    def test_a_use_that_was_never_measured_for_the_last_version(self):
        runs = [s.run(PLAN, "one", good, usage={**USAGE, "tokens": None}), s.run(PLAN, "two", good)]
        self.assertEqual(self.verdict(runs=runs), ("defer", ["unknown:tokens_per_accepted_case"]))

    def test_growth_limits(self):
        self.assertEqual(growth_problems(LIMITS), [])
        self.assertEqual(growth_problems(dict.fromkeys(GROWTH, 1)), [])
        self.assertEqual(growth_problems(dict.fromkeys(GROWTH, 2)), [])
        for bad in (None, {**LIMITS, "other": 1}, {**LIMITS, "wall_ms_p95": 0.9}, {**LIMITS, "wall_ms_p95": 2.1}, {**LIMITS, "wall_ms_p95": None}, {**LIMITS, "wall_ms_p95": True}):
            self.assertEqual(growth_problems(bad), ["growth_limits"])
