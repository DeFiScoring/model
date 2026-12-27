"""A named checkout of the old code is used or refused. It never turns a comparison into a skipped test."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dsi_eval.core.errors import ROOT
from tests import legacy


class Reference(unittest.TestCase):
    def test_this_checkout_is_the_reference_when_none_is_named(self):
        self.assertEqual([legacy.find(None), legacy.find("")], [ROOT, ROOT])

    def test_a_named_checkout_that_cannot_be_used_is_an_error(self):
        with tempfile.TemporaryDirectory() as made:
            repo = Path(made)
            for named in ("relative/path", str(repo), str(repo / "missing")):
                with self.assertRaisesRegex(RuntimeError, "absolute path"):
                    legacy.find(named)
            (repo / "node_modules").mkdir()
            (repo / "src/lib").mkdir(parents=True)
            (repo / "src/lib/canonical.mjs").write_text("", "utf-8")
            git = ["git", "-C", made, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
            for more in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
                subprocess.run([*git, *more], check=True, capture_output=True)
            with mock.patch.object(legacy.shutil, "which", return_value="node"), self.assertRaisesRegex(RuntimeError, "not at 315d506"):
                legacy.find(made)


if __name__ == "__main__":
    unittest.main()
