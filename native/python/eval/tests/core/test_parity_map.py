"""Every legacy file and every legacy test of #124, #125 and #126 needs a row in `parity/`. A gap has to be written down."""

import re
import subprocess
import unittest
from collections import Counter
from pathlib import PurePosixPath

from dsi_eval.core.canonical import loads
from dsi_eval.core.errors import ROOT

from ..legacy import COMPARED

HERE = ROOT / "native/python/eval"
STATES = {"ported", "kept", "replaced", "pending", "not_ported"}
_TEST = re.compile(r"""^\s*(?:test|it)\(\s*(["'`])((?:\\.|(?!\1).)*)\1""", re.M)


SCRIPTS = (".mjs", ".js", ".cjs")


def legacy_text(path):
    """The file at the compared revision, so a later deletion of the JavaScript does not break the check."""
    shown = subprocess.run(["git", "show", f"{COMPARED}:{path}"], capture_output=True, cwd=ROOT, check=False)
    return shown.stdout.decode() if shown.returncode == 0 else (ROOT / path).read_text("utf-8")


def tracked():
    """Files of the compared revision and of this checkout. The inventory is older, and at cutover the JavaScript leaves the checkout."""
    then = subprocess.run(["git", "ls-tree", "-rz", "--name-only", COMPARED], capture_output=True, cwd=ROOT, check=False).stdout
    now = subprocess.run(["git", "ls-files", "-z"], capture_output=True, cwd=ROOT, check=True).stdout
    return set((then + now).decode().split("\0"))


def owner(path, issues):
    """The issue that has most files in the closest folder, as migration/ledger.py assigns a file that came later."""
    for parent in list(PurePosixPath(path).parents)[:-1]:
        found = Counter(issue for p, issue in issues.items() if p.startswith(f"{parent}/"))
        if found:
            return found.most_common(1)[0][0]
    return None


class ParityMap(unittest.TestCase):
    def test_every_file_and_every_test_has_a_row(self):
        inventory = loads((ROOT / "migration/legacy-inventory.v1.json").read_bytes())["files"]
        known, now = {row[0]: row[2] for row in inventory}, tracked()
        for file in sorted((HERE / "parity").glob("*.v1.json")):
            doc = loads(file.read_bytes())
            wanted = {row[0] for row in inventory if row[2] == doc["issue"] and any(row[0].startswith(p) for p in doc["covers"])}
            rows = {r["legacy"]: r for r in doc["files"]}
            with self.subTest(file.name):
                later = {p for p in now if p.endswith(SCRIPTS) and p not in known and any(p.startswith(c) for c in doc["covers"]) and owner(p, known) == doc["issue"]}
                self.assertEqual(sorted((wanted | later) - set(rows)), [], "files without a row")
                self.assertEqual(sorted(p for p in set(rows) - wanted if p in known or p not in now), [], "rows for files that do not belong here")
                for legacy, row in rows.items():
                    self.assertIn(row["state"], STATES, legacy)
                    if row["state"] in ("ported", "replaced"):
                        self.assertTrue(row["target"], legacy)
                        for target in row["target"]:
                            self.assertTrue((HERE / target).exists(), f"{legacy}: {target} does not exist")
                    if row["state"] in ("pending", "not_ported"):
                        self.assertTrue(row.get("reason"), f"{legacy} needs a reason")
                    if legacy.endswith(".test.mjs"):
                        self._tests(legacy, row)

    def _tests(self, legacy, row):
        names = [m[2].replace("\\", "") for m in _TEST.finditer(legacy_text(legacy))]
        mapped = {k.replace("\\", ""): v for k, v in row["tests"].items()}
        self.assertEqual(sorted(set(names) - set(mapped)), [], f"{legacy}: tests without a row")
        self.assertEqual(sorted(set(mapped) - set(names)), [], f"{legacy}: rows for tests that do not exist")
        for name, target in mapped.items():
            if target.startswith("gap:"):
                continue
            file, _, test = target.partition("::")
            text = (HERE / file).read_text("utf-8")
            self.assertIn(f"def {test}(", text, f"{legacy}: {name}")
