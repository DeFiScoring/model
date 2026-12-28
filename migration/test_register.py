import re
import unittest
from typing import Any

from ledger import ROOT, Report, Row, is_script, tracked
from register import Entry, entries, imports, missing, outside, read, text_of

A = "a" * 40
CLAIM: dict[str, Any] = {"state": "ported", "legacy": {"src/a.mjs": A, "src/b.mjs": A, "test/a.test.mjs": A}, "native": ["native/a.rs"], "tests": ["native/t.rs"]}
TEXTS = {
    "src/a.mjs": "export const a = 1;",
    "src/b.mjs": 'import { a } from "./a.mjs";',
    "src/open.mjs": 'const { b } = await import("./b.mjs");',
    "src/named.mjs": "",
    "test/a.test.mjs": "import x from '../src/a.mjs'; import y from './help.mjs'",
    "test/help.mjs": "",
    "native/t.rs": '// compares with "src/named.mjs", and package.json\n"eslint.config.mjs"',
    "eslint.config.mjs": "",
}


def rows(**state: tuple[str, bool]) -> list[Entry]:
    files = {p: Row(109, A, False, "ported") for p in TEXTS if is_script(p)}
    files["src/open.mjs"].state = "open"
    for name, (found, reviewed) in state.items():
        files[f"src/{name}.mjs"].state, files[f"src/{name}.mjs"].reviewed = found, reviewed
    return entries(Report(files, {}, {}), TEXTS)


class RegisterTest(unittest.TestCase):
    def test_the_use_of_a_file(self) -> None:
        self.assertEqual(
            {e.path: e.use for e in rows()},
            {
                "eslint.config.mjs": "deprecated",
                "src/a.mjs": "deprecated",
                "src/b.mjs": "deprecated",
                "src/named.mjs": "compatibility",
                "src/open.mjs": "active",
                "test/a.test.mjs": "test",
                "test/help.mjs": "fixture",
            },
        )
        self.assertEqual({e.path: e.use for e in rows(a=("stale", False))}["src/a.mjs"], "active")

    def test_a_reviewed_file_stays_while_an_open_one_needs_it(self) -> None:
        self.assertEqual({e.path: e.use for e in rows(b=("ported", True))}["src/b.mjs"], "deprecated")
        self.assertEqual({e.path: e.use for e in rows(named=("ported", True))}["src/named.mjs"], "removable")

    def test_who_loads_a_file(self) -> None:
        found = imports(TEXTS)
        self.assertEqual(found["src/a.mjs"], {"src/b.mjs", "test/a.test.mjs"})
        self.assertEqual(found["src/b.mjs"], {"src/open.mjs"})
        group = [e for e in rows() if e.path == "src/a.mjs"]
        self.assertEqual(outside(group, {"src/a.mjs": "109.1", "src/b.mjs": "109.10", "test/a.test.mjs": "109.2"}), ["109.2", "109.10"])

    def test_what_is_missing(self) -> None:
        group = [e for e in rows() if e.path == "src/a.mjs"]
        self.assertEqual(len(missing(group, CLAIM)), 1)
        self.assertIn("is the replacement itself", missing(group, {**CLAIM, "tests": CLAIM["native"]})[0])
        self.assertIn("Port the later change", missing([Entry("x", 109, "stale", False)], CLAIM)[0])
        self.assertIn("#231", str(missing([Entry("x", 111, "open", False)], None)))
        self.assertEqual(missing([Entry("x", 109, "ported", True)], CLAIM), [])

    def test_the_register_names_every_script_of_this_repository_once(self) -> None:
        report, texts, claims = read(ROOT)
        text = text_of(entries(report, texts), claims, A)
        listed = [p for line in text.splitlines() if line.startswith("- **") for p in re.findall(r"`([^`]+)`", line)]
        self.assertEqual(sorted(listed), sorted(p for p in tracked(ROOT) if is_script(p) and not p.startswith(("native/", "migration/", "docs/migration/"))))
        self.assertEqual(text, text_of(entries(report, texts), dict(reversed(claims.items())), A))


if __name__ == "__main__":
    unittest.main()
