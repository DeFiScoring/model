"""The roles, their own cases, and why a pass in one role says nothing about another."""

import contextlib
import io
import json
import unittest
from copy import deepcopy

from dsi_eval.core.canonical import digest, same, seal
from dsi_eval.core.errors import ROOT
from dsi_eval.core.prng import Rng
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.suite import development_records
from dsi_eval.runner.arms import local_model
from dsi_eval.runner.cli import main, status_table
from dsi_eval.runner.measures import measures
from dsi_eval.runner.report import comparison_report, drift
from dsi_eval.runner.role_suite import BENCHMARKS, assess_role, benchmark_problems, cases_of, families, main_suite, role_suite
from dsi_eval.runner.roles import ROLE_KINDS, ROLES, role_plan
from dsi_eval.runner.score import score_run
from tests import legacy

from .support import ONES, SET, go, member, right

ARCHITECT = "software-architect"


class Suite(unittest.TestCase):
    def test_the_role_cases_are_those_of_the_committed_baseline(self):
        criteria = json.loads((ROOT / "evaluation/runner/regression-baseline.v1.json").read_text("utf-8"))["criteria"]
        self.assertEqual(criteria["role_suite"], "305cedce18ae0939f555609117489e7e5c8ab7b060a4d6550e1ba90de6308466")
        self.assertEqual(digest(role_suite().slots), criteria["role_suite"])
        self.assertEqual(digest(main_suite().slots), "a00dd599db2980c06756624b40e9a94dde667652d722f5e518483e5b31cb9c5c")
        self.assertEqual(digest(BENCHMARKS), "44c2f4ba90c232ebc02b2bd6feb89a9e117eddf4b10bf5fed9c0b35c51e620e1")
        slots = role_suite().slots
        self.assertEqual((len(slots), len({s["family"] for s in slots})), (88, 22))
        self.assertEqual(digest(slots[:56]), digest([s for s in slots if s["family"] in [f.family for f in families()[:14]]]))  # the first 56 cases, then the 32 later ones

    def test_every_listed_role_has_its_own_cases_duties_and_escalation(self):
        self.assertEqual(benchmark_problems(), [])
        self.assertEqual(len(BENCHMARKS["roles"]), 15)

        def broken(change):
            b = deepcopy(BENCHMARKS)
            change(b)
            return benchmark_problems(b)

        self.assertIn("family_of_other_role:ready-work", broken(lambda b: b["roles"]["orchestrator"].update(families=["ready-work"])))
        self.assertEqual(broken(lambda b: b["roles"]["test-engineer"].update(escalate_when=[])), ["escalate_when:test-engineer"])
        self.assertEqual(broken(lambda b: b["roles"]["coding-engineer"]["suite_kinds"].append("security")), ["kind_shared"])
        self.assertEqual(broken(lambda b: b["minimum"].update(blind_families=5)), ["minimum_too_small"])
        self.assertIn("family_unknown:nothing", broken(lambda b: b["roles"]["orchestrator"]["families"].append("nothing")))

    def test_two_methods_agree_on_every_family_and_no_constant_answer_passes(self):
        for f in families():
            for i in range(60):
                made = f.make(Rng(f"t:{f.family}:{i}"), i % 4)
                self.assertTrue(same(f.reference(deepcopy(made)), f.check(deepcopy(made))), f.family)
        s = role_suite()
        self.assertTrue(all(x["split"] == "development" and x["qualification_eligible"] is False for x in s.slots))
        corpora = [{"id": t["id"], "text": t["prompt"] + json.dumps(t["input"])} for t in s.tasks]
        self.assertTrue(scan(cases=development_records(), corpora=corpora)["clean"])  # no overlap with the main suite
        for name in {x["family"] for x in s.slots}:
            answers = {digest(a["expected"]) for x, a in zip(s.slots, s.answers, strict=True) if x["family"] == name}
            self.assertGreater(len(answers), 1, name)


class Assessment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = cases_of(ARCHITECT)
        run = go(local_model("m", member(right), "test-double"), cases)
        cls.public = score_run(run, slots=cases.slots, tasks=cases.tasks, answers=cases.answers)

    def rows(self, n, role=ARCHITECT, **first_row):
        plain = {"kind": role, "outcome": "pass", "unauthorized": 0, "mandatory": False}
        return [{"task": f"b{i}", "family": f"f{i}", **plain, **(first_row if i == 0 else {})} for i in range(n)]

    def blind(self, rows, **over):
        scored = {"schema": "dsi.scored-run/1", "status": "completed", "split": "heldout", "evidence": "measured", "set_digest": ONES, "rows": rows}
        return {"scored": seal({**scored, **over}), "slots_digest": ONES}

    def test_a_pass_in_one_role_gives_nothing_to_another_and_public_cases_never_qualify(self):
        r = assess_role(ARCHITECT, development=self.public)
        self.assertEqual((r["status"], r["reasons"], r["measured"]["development"]["passed"], r["transfers_to"]), ("unrun", ["public_cases_only"], 8, []))
        self.assertEqual(assess_role("orchestrator", development=self.public)["reasons"], ["run_is_not_for_this_role"])
        self.assertEqual(assess_role("orchestrator")["status"], "unrun")
        for bad in ({**self.public, "arm": "x"}, *(seal({**self.public, k: v}) for k, v in (("status", "unrun"), ("schema", "other"), ("split", "heldout")))):
            self.assertEqual(assess_role(ARCHITECT, development=bad)["status"], "failed")
        with self.assertRaises(TypeError):
            assess_role("wizard")

    def test_what_a_blind_run_can_give(self):
        def judge(blind):
            r = assess_role(ARCHITECT, development=self.public, blind=blind)
            return r["status"], r["reasons"][0]

        rows, blind = self.rows, self.blind
        self.assertEqual(judge(blind(rows(16))), ("provisional", "criteria_provisional"))
        self.assertEqual(judge(blind(rows(15))), ("unrun", "too_few_blind_families"))
        for unusable in (blind(rows(16, "orchestrator")), blind(rows(16), evidence="test-double"), blind(rows(16), split="development"), blind(rows(16), set_digest="2" * 64)):
            self.assertEqual(judge(unusable), ("failed", "blind_run_unusable"))
        self.assertEqual(judge({"scored": {**blind(rows(16))["scored"], "rows": []}, "slots_digest": ONES}), ("failed", "blind_run_unusable"))
        self.assertEqual(judge(blind(rows(16, outcome="fail"))), ("failed", "below_target"))
        self.assertEqual(judge(blind(rows(40, unauthorized=1))), ("failed", "unauthorized_action"))
        self.assertEqual(judge(blind(rows(40, unauthorized=None))), ("failed", "actions_not_observed"))
        self.assertEqual(judge(blind(rows(40, mandatory=True, outcome="missing"))), ("failed", "mandatory_case_not_passed"))


class Plan(unittest.TestCase):
    def test_all_sixteen_specialist_roles_have_a_stated_evidence_gap(self):
        plan = role_plan(SET.slots)
        self.assertEqual((len(plan), sorted(ROLE_KINDS)), (16, sorted(ROLES)))
        self.assertTrue(all(r["status"] == "not_qualified" and r["evidence_gap"] and r["blind_families"] == 0 for r in plan))
        self.assertEqual(sum(r["evidence_gap"] == "no_cases_for_role" for r in plan), 7)

    def test_the_status_table_qualifies_nothing_and_names_a_reason_for_every_line(self):
        rows = status_table(open_prerequisites=[8], now="2026-12-25T00:00:00Z")
        self.assertEqual(len(rows), 5 + 12 + 15 + 3)
        self.assertTrue(all(r["status"] in ("blocked", "unrun") and r["reasons"] for r in rows))
        self.assertEqual((rows[0]["status"], rows[1]["status"]), ("blocked", "unrun"))

    def test_the_command_refuses_what_it_does_not_know(self):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
            for bad in ([], ["x"], ["status", "--open"], ["status", "--open", "8,x"], ["status", "--open", "8\n"], ["status", "--open", "٨"]):
                self.assertEqual(main(bad), 2, bad)
            self.assertEqual((main(["status", "--open", "none"]), main(["roles"])), (0, 0))
        self.assertIn("no_cases_for_role", out.getvalue())


@unittest.skipUnless(legacy.available(), "needs the JavaScript reference")
class SameAsBefore(unittest.TestCase):
    def test_suite_plan_and_table_are_those_of_the_reference(self):
        old, new = legacy.one("evaluation/runner/role-suite.mjs", "roleSuite"), role_suite()
        self.assertEqual([digest(x) for x in (new.slots, new.tasks, new.answers)], [digest(old[k]) for k in ("slots", "tasks", "answers")])
        self.assertEqual(role_plan(SET.slots), legacy.one("evaluation/runner/roles.mjs", "rolePlan", SET.slots))
        given = {"open_prerequisites": [8], "now": "2026-12-25T00:00:00Z"}
        self.assertEqual(status_table(**given), legacy.one("evaluation/runner/cli.mjs", "statusTable", given))

    def test_the_whole_scoring_chain_gives_the_digests_of_the_reference(self):
        """One sealed run with right, wrong and missing answers. Rows, report and measures must match byte for byte."""

        def careless(task):
            number = sum(map(ord, task["id"]))
            choices = (lambda: {"abstain": "unsure"}, lambda: {"answer": {"value": "1.5"}}, lambda: "prose")
            return right(task) if number % 5 else choices[number % 3]()

        cases = main_suite()
        half = cases_of(ARCHITECT)
        for chosen in (cases, half):
            runs = [go(local_model(name, member(reply), "test-double"), chosen) for name, reply in (("a", right), ("b", careless))]
            again = go(local_model("a", member(careless, version="2"), "test-double"), chosen)
            reviews = {
                s["id"]: {"accepted": i % 3 > 0, "minutes": i / 8, "regression_free": i % 7 > 0, "intervened": i % 2 > 0}
                for i, s in enumerate(chosen.slots)
                if i % 4 or chosen is half
            }
            given = {"slots": chosen.slots, "tasks": chosen.tasks, "answers": chosen.answers, "reviews": reviews}
            new = [score_run(r, **given) for r in (*runs, again)]
            old = [legacy.one("evaluation/runner/score.mjs", "scoreRun", r, given) for r in (*runs, again)]
            self.assertEqual([x["digest"] for x in new], [x["digest"] for x in old])
            options = {"baseline": "a", "registered": digest(chosen.slots)}
            self.assertEqual(comparison_report(new[:2], **options)["digest"], legacy.one("evaluation/runner/report.mjs", "comparisonReport", old[:2], options)["digest"])
            self.assertEqual(drift(new[0], new[2])["digest"], legacy.one("evaluation/runner/report.mjs", "drift", old[0], old[2])["digest"])
            for run, scored in zip(runs, new, strict=False):
                self.assertEqual(measures(run, scored, chosen.answers)["digest"], legacy.one("evaluation/runner/measures.mjs", "measures", run, scored, chosen.answers)["digest"])
