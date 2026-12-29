"""The committed receipt is invented and says so. It shows the form to #210 and #235."""

import json
import unittest
from pathlib import Path

from dsi_eval.core.canonical import digest, indented, sealed
from dsi_eval.portfolio.evaluate import evaluate, unrun_record
from dsi_eval.portfolio.receipt import linkage, receipt
from dsi_eval.portfolio.verdict import judge

from . import support as s

FIXTURE = Path(__file__).with_name("fixtures") / "receipt.synthetic.v1.json"
CURRENT = FIXTURE.with_name("receipt.synthetic.v2.json")
PROFILE = digest("a profile that does not exist")


def made(evidence="test-double", identity="unverified", run=None):
    r = s.register(status="proposed")
    p = s.plan(register=r)
    runs = [s.run(p, "rules", lambda i: i % 3 == 0), run(p) if run else s.run(p, "one", lambda i: i % 40 != 0, evidence=evidence)]
    report = evaluate(p, runs, r)
    scan, development = s.clean_scan(p)
    profiles = {p["arms"][1]["identity"]["profile"]["digest"]: PROFILE}
    verdict = judge(p, runs, r, ledger=s.sealed_ledger(p), now=s.NOW, scan=scan, development_digest=development, profiles=profiles)
    return p, receipt(p, report, verdict, "one", profile=PROFILE, identity=identity, scan=scan, register=r)


class Receipt(unittest.TestCase):
    def test_the_fixture_is_what_the_code_makes(self):
        self.assertEqual(CURRENT.read_text("utf-8"), indented(made()[1]) + "\n")
        self.assertEqual(linkage(made()[1]), "bound_references")

    def test_legacy_fixture_is_inspectable_without_lineage(self):
        self.assertEqual(linkage(json.loads(FIXTURE.read_text("utf-8"))), "legacy_unresolved")

    def test_it_says_that_it_is_invented_and_qualifies_nothing(self):
        r = json.loads(CURRENT.read_text("utf-8"))
        self.assertTrue(sealed(r))
        self.assertEqual((r["synthetic"], r["identity"], r["result"], r["verdict"], r["qualified"]), (True, "unverified", "completed", "defer", False))
        self.assertIn("not_a_measurement", r["open"])

    def test_no_case_and_no_family_leaves_the_evaluator(self):
        p, r = made()
        shown = json.dumps(r)
        for c in p["cases"]:
            for secret in (c["id"], c["family"], c["content_digest"]):
                self.assertNotIn(f'"{secret}"', shown)

    def test_an_arm_that_did_not_run_has_a_receipt_that_says_so(self):
        r = made(run=lambda p: unrun_record(p, "one", "no_approved_model"))[1]
        self.assertEqual((r["result"], r["synthetic"], r["expires_at"], r["use"], r["gates"]), ("unrun", True, None, None, []))

    def test_other_parts_are_refused(self):
        with self.assertRaises(TypeError):
            made(identity="sure")


if __name__ == "__main__":
    unittest.main()
