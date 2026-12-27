"""The check of an engine, with the oracle itself as the engine, and with engines that are wrong on purpose."""

import sys
import tempfile
import unittest
from pathlib import Path

from dsi_eval.core.errors import ROOT
from dsi_eval.portfolio.engine import check_engine

ENGINE = """import json, os, sys
sys.path.insert(0, {root!r})
from dsi_eval.finance.vectors import RESULT, expected
def value(row):
    out = expected(row)["output"]
    want = (out.get("value") or {{}}).get("shortfall", False)
    if want is None:
        out["value"]["shortfall"] = {{"value": None, "lower": "0", "upper": out["value"]["debt_left"], "left_out": {{"accounts": 0, "debt": "0"}}}}
    elif want:
        one = want["lower"] if want["lower"] == want["worst_case"] else None
        out["value"]["shortfall"] = {{"value": one, "lower": want["lower"], "upper": want["worst_case"], "left_out": want["left_out"]}}
    return out
for line in sys.stdin:
    row = json.loads(line)
    result = {{"schema": RESULT, "id": row["id"], "input_digest": row["input_digest"], "output": value(row)}}
    {fault}
    print(json.dumps(result))
"""


class Engine(unittest.TestCase):
    def check(self, fault="pass", seeds=("a",), count=150, **over):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "engine.py"
            file.write_text(ENGINE.format(root=str(ROOT / "native/python/eval"), fault=fault))
            return check_engine([sys.executable, str(file)], list(seeds), count, alter=40, **over)

    def test_an_engine_that_agrees_everywhere(self):
        r = self.check(seeds=("a", "b"))
        self.assertEqual((r["status"], r["verdict"], r["without_agreement"]), ("agrees", "go", []))
        self.assertEqual([(s["altered"], s["altered_not_caught"]) for s in r["seeds"]], [(40, []), (40, [])])

    def test_a_family_with_wrong_values_stops_it(self):
        r = self.check("if row['family'] == 'measure.exposure' and result['output']['status'] == 'ok': result['output']['value'] = {}")
        self.assertEqual((r["status"], r["verdict"]), ("differs", "stop"))
        self.assertEqual({d["id"].split("/")[0] for d in r["seeds"][0]["first_differences"]}, {"measure.exposure"})

    def test_a_family_that_nobody_checked_is_named(self):
        r = self.check("if row['family'] == 'aave.seizure': result.pop('output'); result['unsupported'] = 'none'")
        self.assertEqual((r["status"], r["verdict"], r["without_agreement"]), ("incomplete", "defer", ["aave.seizure"]))

    def test_a_range_that_the_oracle_cannot_judge_is_counted(self):
        """In these cases the judge accepts any range. The control must not call that a miss, and the report must not hide it."""
        r = self.check(seeds=("a", "b", "c"), count=600)
        self.assertGreater(sum(s["shortfall_ranges_not_judged"] for s in r["seeds"]), 0)
        self.assertEqual([s["altered_not_caught"] for s in r["seeds"]], [[], [], []])

    def test_a_missing_failing_or_slow_engine_never_agrees(self):
        self.assertEqual(check_engine(["/nowhere/engine"], ["a"], 15)["status"], "unavailable")
        self.assertEqual(self.check("sys.exit(3)")["status"], "differs")
        self.assertEqual(self.check("import time; time.sleep(30)", timeout_s=0.5)["seeds"][0]["reason"], "tool_timeout")
        self.assertEqual(self.check("continue")["verdict"], "stop" if self.check("continue")["status"] == "differs" else "defer")

    def test_seeds_are_needed_once_each(self):
        for seeds in ([], ["a", "a"]):
            with self.assertRaises(TypeError):
                check_engine([sys.executable], seeds, 1)


if __name__ == "__main__":
    unittest.main()
