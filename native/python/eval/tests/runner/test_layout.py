"""Expected answers live where index and retrieval never look, and no part that runs a subject can reach them."""

import ast
import json
import re
import subprocess
import unittest
from pathlib import Path

import dsi_eval.runner
from dsi_eval.core.errors import ROOT
from dsi_eval.protocol.zones import zone_of
from dsi_eval.runner.answers import FOLDER

RUNNER = Path(dsi_eval.runner.__file__).parent
#: The only modules that may open the answer folder. All of them score, check or build after or outside a run.
OPENERS = {"cli.py", "regression.py", "role_suite.py", "patch_challenge.py"}


def imports(path):
    tree = ast.parse(path.read_text("utf-8"))
    return {n.module or "." for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}


class Layout(unittest.TestCase):
    def test_every_answer_file_is_in_the_class_of_expected_results(self):
        files = sorted(p.relative_to(ROOT).as_posix() for p in FOLDER.glob("*.py"))
        self.assertGreaterEqual(len(files), 8)
        self.assertEqual({zone_of(f) for f in files}, {"expected-results"})
        rules = json.loads((ROOT / "src/index/policy.v1.json").read_text("utf-8"))
        patterns = re.findall(r'"((?:[^"\\]|\\.)*eval\[(?:[^"\\]|\\.)*)"', json.dumps(rules))
        self.assertTrue(patterns)
        for file in files:
            self.assertTrue(any(re.search(json.loads(f'"{p}"'), file, re.IGNORECASE) for p in patterns), file)

    def test_only_the_scoring_side_opens_the_folder(self):
        found = {p.name for p in RUNNER.glob("*.py") if "answers" in imports(p)}
        self.assertEqual(found, OPENERS)
        for name in ("run.py", "arms.py", "members.py", "process.py", "workflows.py"):
            self.assertFalse({"answers", "score", "role_suite", "protocol.suite"} & imports(RUNNER / name), name)
        for path in (RUNNER / "external").glob("*.py"):
            self.assertFalse(any("answers" in m for m in imports(path)), path.name)

    def test_the_new_files_are_python_and_nothing_else(self):
        listed = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard", str(RUNNER), str(RUNNER.parent / "learning")], cwd=ROOT, capture_output=True, text=True, check=True
        )
        self.assertEqual({Path(p).suffix for p in listed.stdout.split()}, {".py"})
