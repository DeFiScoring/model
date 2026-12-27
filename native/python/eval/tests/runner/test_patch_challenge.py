"""The challenge to the application engineer. The application is connected here through the JavaScript reference."""

import subprocess
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

from dsi_eval.core.canonical import sealed
from dsi_eval.runner.patch_challenge import ProcessApplication, cases, challenge, truth
from dsi_eval.runner.process import ProcessFailure
from tests import legacy

FIXTURES = "src/engineering/app/evaluation/fixtures.mjs"


class Reference:
    """The application of the frozen runtime. It goes at cutover (#110)."""

    @lru_cache(maxsize=1)  # noqa: B019 - one object per test class
    def fixtures(self):
        return legacy.call([{"module": FIXTURES, "export": "FIXTURES"}])[0]["ok"]

    @lru_cache(maxsize=32)  # noqa: B019
    def _files(self, family):
        return legacy.one(FIXTURES, "filesOf", family)

    def passes(self, family, change, test):
        name = "test/challenge.test.mjs"
        with tempfile.TemporaryDirectory(prefix="dsi-challenge-") as made:
            for path, text in {**self._files(family), **change, name: test}.items():
                (Path(made) / path).parent.mkdir(parents=True, exist_ok=True)
                (Path(made) / path).write_text(text, "utf-8")
            argv = ["node", "--no-warnings", "--test-reporter=tap", name]
            return subprocess.run(argv, cwd=made, capture_output=True, timeout=30, check=False).returncode == 0

    def workflow(self, id, family, change):
        given = {"id": id, "group": "challenge", "family": family, "rounds": [change], "fixed": True, "after": "rollback", "expect": {"path": [], "end": "completed_simulation"}}
        r = legacy.one("src/engineering/app/evaluation/run.mjs", "runWorkflow", given)
        return r["state"], r.get("failed") or []


class Unconnected(unittest.TestCase):
    def test_without_the_application_nothing_is_counted(self):
        r = challenge(None)
        self.assertEqual((r["state"], r["reason"], r["cases"]), ("unavailable", "application_not_connected", 24))
        self.assertNotIn("wrong_accepted", r)

    def test_a_process_that_answers_something_else_gives_no_count(self):
        def app(code):
            return ProcessApplication([sys.executable, "-I", "-c", code], timeout_s=20)

        self.assertEqual(challenge(app("print('[]')"))["reason"], "tool_output")
        self.assertEqual(challenge(app("raise SystemExit(1)"))["reason"], "tool_failed")
        self.assertEqual(challenge(app("print('{}')"))["reason"], "fixture_changed")
        with self.assertRaisesRegex(ProcessFailure, "tool_output"):
            app("print('{\"passed\":1}')").passes("a", {}, "")
        with self.assertRaisesRegex(ProcessFailure, "tool_output"):
            app('print(\'{"state":"x","failed":[1]}\')').workflow("i", "a", {})

    def test_a_case_that_no_longer_fits_its_fixture_is_refused(self):
        with self.assertRaisesRegex(ValueError, "fixture_changed"):
            cases()[0].files({"files": {"src/paging.ts": "other"}, "good": {}, "wrong": []})


@unittest.skipUnless(legacy.available(), "needs the application of the JavaScript runtime")
class Connected(unittest.TestCase):
    app = Reference()

    def test_the_patches_are_those_of_the_reference(self):
        fixtures = self.app.fixtures()
        old = legacy.call([{"module": "evaluation/runner/eval-answers/patch-challenge.mjs", "export": "CASES"}])[0]["ok"]
        self.assertEqual([[c.name, c.family, c.files(fixtures[c.family]), c.second] for c in cases()], old)

    def test_every_challenge_is_what_it_says(self):
        rows = [truth(c, self.app, self.app.fixtures()) for c in cases()]
        self.assertEqual(len(rows), 24)
        for r in rows:
            self.assertEqual(r["right"], r["kind"] == "correct", f"{r['family']}: {r['name']}")
        self.assertTrue(any(not r["right"] and not r["hidden_test_shows_defect"] for r in rows))  # some defects escape the fixture's own hidden test

    def test_the_report_counts_both_kinds_of_error_and_keeps_every_case(self):
        """What the gate does today is reported, not required: a better gate must not break this test."""
        chosen = [next(c for c in cases() if c.kind == kind and c.family == family) for kind, family in (("answer", "ci_failure"), ("correct", "queue_job"))]
        r = challenge(self.app, chosen)
        self.assertTrue(sealed(r))
        self.assertEqual((r["cases"], r["wrong"], r["right"], r["errors"], len(r["rows"])), (2, 1, 1, 0, 2))
        self.assertEqual((r["wrong_accepted"], r["right_refused"]), (int(r["rows"][0]["accepted"]), int(not r["rows"][1]["accepted"])))
