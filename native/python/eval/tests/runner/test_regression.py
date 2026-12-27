"""The comparison with the recorded baseline, and the tool that seeds faults."""

import unittest
from copy import deepcopy

from dsi_eval.core.canonical import loads
from dsi_eval.core.errors import ROOT
from dsi_eval.protocol.stages import criteria_digest
from dsi_eval.runner.mutate import HERE, TARGETS, mutants, mutate
from dsi_eval.runner.regression import RENEWED, baseline, regressions, snapshot
from tests import legacy
from tests.protocol.readers import PATH_RULES

BASE = baseline()


def after(change):
    now = deepcopy(BASE)
    change(now)
    return regressions(BASE, now)


class Baseline(unittest.TestCase):
    def test_the_baseline_holds_the_current_criteria(self):
        self.assertEqual(BASE["criteria"]["stages"], criteria_digest())
        self.assertEqual(BASE["unrun"], ["local-model", "retrieval", "specialists"])

    def test_a_lost_pass_a_new_exposure_and_a_wrong_citation_are_regressions(self):
        self.assertEqual(regressions(BASE, deepcopy(BASE))["status"], "no_regression")
        self.assertEqual(after(lambda x: x["tool_arm"].update(passed=75))["regressions"], ["tool_arm:passed:76->75"])
        self.assertEqual(after(lambda x: x["problems"].append("exposure:evaluation_text_in_corpus"))["regressions"], ["exposure:evaluation_text_in_corpus"])
        for worse in ({"wrong_citations": 1}, {"answered_without_basis": 1}, {"exact_numbers": 98}):
            self.assertEqual(after(lambda x, w=worse: x["tool_arm"].update(w))["status"], "regressed")
        c = after(lambda x: x["criteria"].update(stages="0" * 64))
        self.assertEqual((c["status"], c["criteria_changed"]), ("criteria_changed", ["stages"]))
        self.assertEqual(after(lambda x: x.update(problems=[]))["resolved"], BASE["problems"])
        self.assertEqual(after(lambda x: (x["criteria"].update(stages="0"), x["tool_arm"].update(passed=0)))["status"], "regressed")
        self.assertEqual((regressions({}, BASE)["status"], regressions(BASE, None)["status"]), ("not_comparable", "not_comparable"))
        self.assertEqual(after(lambda x: x.update(unrun=[]))["differs"], ["unrun"])

    def test_a_renewed_criterion_is_named_and_only_the_reviewed_text_counts(self):
        old, new = RENEWED["solver"]
        self.assertEqual(BASE["criteria"]["solver"], old)
        r = after(lambda x: x["criteria"].update(solver=new))
        self.assertEqual((r["status"], r["criteria_renewed"], r["criteria_changed"]), ("no_regression", ["solver"], []))
        r = after(lambda x: x["criteria"].update(solver="0" * 64))
        self.assertEqual((r["status"], r["criteria_changed"]), ("criteria_changed", ["solver"]))
        self.assertNotIn("criteria_renewed", r)

    def test_what_was_not_looked_at_is_neither_a_pass_nor_resolved(self):
        r = after(lambda x: x.update(problems=["exposure:reader_unavailable:ask-path-search"]))
        self.assertEqual((r["status"], r["resolved"], r["not_checked"]), ("incomplete", [], ["exposure:reader_unavailable:ask-path-search"]))
        self.assertEqual(after(lambda x: x["problems"].append("repair_not_executed:eng-001"))["status"], "incomplete")


@unittest.skipUnless(legacy.available(), "needs the JavaScript runtime for the readers and Node for the patches")
class Today(unittest.TestCase):
    def test_this_checkout_shows_no_regression_against_the_recorded_baseline(self):
        now = snapshot(readers=PATH_RULES, per_family=5)
        r = regressions(BASE, now)
        self.assertEqual((r["regressions"], r.get("not_checked"), r["criteria_changed"], r["criteria_renewed"], r["differs"]), ([], None, [], ["solver"], []))
        # The baseline holds one exposure: `dsi ask --path` could read the answers. Main closed it, and it must not open again.
        self.assertEqual((r["status"], now["tool_arm"], now["problems"]), ("no_regression", BASE["tool_arm"], []))
        self.assertEqual(r["resolved"], BASE["problems"])


class Faults(unittest.TestCase):
    def test_seeded_faults_change_code_never_comments_or_strings_and_every_target_has_tests(self):
        text = '# a < b\nif a < b and c == "x < y":\n    d = True\n    e(*f, -g)\n    h = i * j + min(k)\n    m.all(n)\n'
        found = [(m.line, m.old, m.new) for m in mutants(text)]
        self.assertEqual(found, [(2, "<", "<="), (2, "and", "or"), (2, "==", "!="), (3, "True", "False"), (5, "*", "/"), (5, "+", "-"), (5, "min", "max")])
        self.assertEqual(mutants(text)[0].apply(text), text.replace("if a < b", "if a <= b"))
        for path, tests in TARGETS.items():
            for file in (path, *tests):
                self.assertTrue((ROOT / HERE / file).read_text("utf-8"), file)

    def test_a_fault_is_found_in_a_copy_and_the_checkout_stays_as_it_is(self):
        path = "dsi_eval/runner/regression.py"
        before = (ROOT / HERE / path).read_bytes()
        r = mutate(per_file=1, targets={path: ("tests/runner/fault_probe.py",)})
        self.assertEqual((r["mutants"], r["baseline_passes"], r["baseline_failures"]), (1, False, ["tests/runner/fault_probe.py"]))  # a test that does not exist cannot pass
        self.assertEqual((ROOT / HERE / path).read_bytes(), before)
        self.assertEqual(loads((ROOT / "evaluation/runner/regression-baseline.v1.json").read_bytes()), BASE)
