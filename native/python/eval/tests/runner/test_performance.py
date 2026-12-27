"""The figures have a size, a result of the work and no comparison with another runtime."""

import math
import unittest

from dsi_eval.core.canonical import sealed
from dsi_eval.runner.performance import budget_sensitivity, performance_report


class Performance(unittest.TestCase):
    def test_every_issue_that_asks_for_a_figure_has_one_at_a_fixed_and_a_doubled_size(self):
        r = performance_report(repeats=1, scale=0.1)
        self.assertTrue(sealed(r))
        self.assertEqual(list(dict.fromkeys(x["issue"] for x in r["rows"])), [4, 25, 26, 28, 33])
        for x in r["rows"]:
            for y in (x["fixed"], x["doubled"]):
                self.assertTrue(math.isfinite(y["median"]) and 0 <= y["min"] <= y["median"] <= y["max"], x["measure"])
                self.assertTrue(y["result"], x["measure"])
            self.assertGreaterEqual(x["doubled"]["size"], x["fixed"]["size"])
        for bad in (0, True, 1.5):
            with self.assertRaisesRegex(TypeError, "repeats"):
                performance_report(repeats=bad)

    def test_too_small_a_budget_gives_no_verdict_instead_of_a_wrong_one(self):
        gain, none = (x["verdicts"] for x in budget_sensitivity())
        self.assertEqual((gain["20"], gain["160"]), ("uncertain", "effective"))
        self.assertEqual((none["20"], none["160"]), ("uncertain", "ineffective"))
