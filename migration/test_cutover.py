"""The removal of JavaScript changes only what it has to, and does not start early."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cutover import CI, REPLACED, REQUIRED, guides, jobs, left_behind, missing_jobs, new_ci, not_required, remove, unready  # noqa: E402
from rehearse import NAME  # noqa: E402

PREPARED = (HERE / "cutover.yml").read_text(encoding="utf-8")
OLD = """name: CI
on: push

jobs:
  check:
    name: Check
    steps:
      - run: npm ci

  # About the jail.
  isolation:
    name: Isolation
    steps:
      - run: node --test "test/*.test.mjs"

  compatibility:
    name: Website lock
    steps:
      - run: npm run compat:verify

  # Stays, with its comment.
  native:
    name: Native contracts
    steps:
      - with:
          node-version-file: .nvmrc
      - run: |
          # an own comment
          true
"""


class CutoverTest(unittest.TestCase):
    def test_only_the_three_old_jobs_and_the_place_of_the_version_change(self) -> None:
        new = new_ci(OLD, PREPARED)
        (head, before), (same, after), (_, native) = jobs(OLD), jobs(new), jobs(PREPARED)
        self.assertEqual((head, list(before)), (same, list(after)))
        self.assertEqual([after[k].strip("\n") for k in REPLACED], [native[k].strip("\n") for k in REPLACED])
        self.assertEqual(after["native"], before["native"].replace("node-version-file: .nvmrc", "node-version: 22"))
        for key in REPLACED:
            name = next(x for x in before[key].splitlines() if x.startswith("    name:"))
            self.assertIn(name, after[key])
            self.assertNotRegex(after[key], r"\b(node|npm|npx)\b")

    def test_a_workflow_that_is_not_understood_stops_it(self) -> None:
        for text in (OLD.partition("jobs:")[0], OLD + "  # nothing follows\n", OLD + "  check:\n    name: x\n", OLD.replace("  isolation:", "  other:"), OLD + "  odd: x\n"):
            with self.assertRaises(SystemExit):
                new_ci(text, PREPARED)

    def test_the_removal_leaves_nothing_that_needs_node_in_the_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            for name, text in {
                CI: OLD,
                "migration/cutover.yml": PREPARED,
                "package.json": "{}",
                ".nvmrc": "22",
                "test/a.test.mjs": "",
                "a.md": "npm run check",
                "b.md": "dsi help",
            }.items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text, encoding="utf-8")
            for argv in (["init", "-q"], ["add", "-A"], [*NAME, "commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-C", folder, *argv], check=True)
            removed = remove(repo)
            self.assertEqual(removed, [".nvmrc", "package.json", "test/a.test.mjs"])
            self.assertEqual((left_behind(repo, removed), guides(repo)), ([], ["a.md"]))
            self.assertIn("Go", missing_jobs(repo))
            self.assertNotIn("Isolation", missing_jobs(repo))
            with self.assertRaises(SystemExit):
                remove(repo)

    def test_a_check_counts_only_when_github_requires_it(self) -> None:
        def branch(level: str, names: tuple[str, ...], protected: bool = True) -> dict[str, object]:
            return {"protected": protected, "protection": {"required_status_checks": {"enforcement_level": level, "contexts": list(names)}}}

        self.assertEqual(not_required(branch("everyone", REQUIRED)), [])
        self.assertEqual(not_required(branch("everyone", REQUIRED[1:])), ["Check"])
        for off in ({}, {"protected": True}, branch("off", REQUIRED), branch("everyone", REQUIRED, protected=False)):
            self.assertEqual(not_required(off), sorted(REQUIRED))

    def test_the_removal_asks_github_about_the_reviews_and_stops_when_it_cannot(self) -> None:
        for bad in ("fetch", "--complete", None):
            steps: list[list[str]] = []

            def run(argv: list[str], failing: str | None = bad, seen: list[list[str]] = steps, **_: object) -> subprocess.CompletedProcess[str]:
                seen.append(argv)
                answer = json.dumps({"protected": True, "protection": {"required_status_checks": {"enforcement_level": "everyone", "contexts": list(REQUIRED)}}})
                return subprocess.CompletedProcess(argv, int(failing in argv), answer if argv[0] == "gh" else "", "")

            with mock.patch("cutover.subprocess.run", run), mock.patch("cutover.missing_jobs", lambda _: []):
                found = unready(Path("x"), "o/n")
            self.assertEqual([x for x in found if "ledger" in x] != [], bad is not None, bad)
            asked = [s for s in steps if "migration/reviews.py" in s or "migration/ledger.py" in s]
            self.assertNotIn("--recorded", str(asked))
            if bad is None:
                self.assertEqual((found, asked[0][asked[0].index("--out") + 1]), ([], asked[1][asked[1].index("--evidence") + 1]))


if __name__ == "__main__":
    unittest.main()
