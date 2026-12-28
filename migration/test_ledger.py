import copy
import unittest
from typing import Any

from ledger import PROGRAMS, build
from reviews import scope

A, B = "a" * 40, "b" * 40
REVIEW = {"url": "https://github.com/DeFiScoring/model/pull/1#pullrequestreview-2", "revision": B, "scope": "sha256:" + "c" * 64}
INVENTORY = {
    "files": [["src/x/a.mjs", A, 109, "port"], ["src/x/b.mjs", A, 109, "port"], ["package.json", A, 110, "port"], ["docs/x.md", A, 109, "preserve"]],
    "pending_candidates": [{"path": "src/y/c.mjs", "issue": 111}],
}
COMMANDS = {
    "commands": [
        {"name": "x", "issue": 109, "program": "dsi", "state": "native", "legacy": "src/x/a.mjs"},
        {"name": "serve", "issue": 109, "program": "dsi", "state": "native", "legacy": None},
    ]
}
STORES = {"stores": [{"path": "S", "issue": 109}]}
INDEX = {"src/x/a.mjs": A, "src/x/b.mjs": A, "package.json": A, "docs/x.md": B, "native/x/lib.rs": A, "native/x/test.rs": A, PROGRAMS["dsi"]: A}
CLAIM = {"state": "ported", "legacy": {"src/x/a.mjs": A, "src/x/b.mjs": A}, "native": ["native/x/"], "tests": ["native/x/test.rs"], "review": REVIEW}
DOCUMENT: dict[str, Any] = {
    "schema": "dsi.migration.parity.v1",
    "issue": 109,
    "claims": [CLAIM],
    "stores": [{"path": "S", "native": ["native/x/lib.rs"], "tests": ["native/x/test.rs"], "review": REVIEW}],
}
ROOT = {
    "schema": "dsi.migration.parity.v1",
    "issue": 110,
    "claims": [{"state": "retired", "legacy": {"package.json": A}, "reason": "No Node", "review": REVIEW}],
}


def accepts(issue: int, claim: dict[str, Any], store: bool) -> bool:
    """These tests are about the ledger. test_reviews.py shows which reviews count."""
    return claim.get("review") == REVIEW


def report(claim: dict[str, Any] | None = None, index: dict[str, str] | None = None, **more: Any) -> Any:
    document = copy.deepcopy(DOCUMENT)
    document["claims"][0].update(claim or {})
    document.update(more)
    return build(index or INDEX, INVENTORY, COMMANDS, STORES, {"109.json": document, "110.json": ROOT}, accepts)


class LedgerTest(unittest.TestCase):
    def test_everything_claimed_and_reviewed(self) -> None:
        r = report()
        self.assertEqual((r.problems, r.complete()), ([], []))
        self.assertEqual({p: row.state for p, row in r.files.items()}, {"docs/x.md": "kept", "package.json": "retired", "src/x/a.mjs": "ported", "src/x/b.mjs": "ported"})

    def test_a_later_fix_makes_a_claim_stale(self) -> None:
        r = report(index={**INDEX, "src/x/a.mjs": B})
        self.assertEqual(r.complete(), ["src/x/a.mjs: stale"])

    def test_a_removed_file_keeps_its_claim_and_still_needs_one(self) -> None:
        index = {k: v for k, v in INDEX.items() if k != "src/x/a.mjs"}
        self.assertEqual(report(index=index).complete(), [])
        self.assertEqual(report({"legacy": {"src/x/b.mjs": A}}, index).complete(), ["src/x/a.mjs: open"])

    def test_after_the_removal_a_later_file_is_known_by_its_claim(self) -> None:
        later = {"legacy": {"src/x/a.mjs": A, "src/x/b.mjs": A, "src/x/new.mjs": A}}
        self.assertEqual(report(later, {**INDEX, "src/x/new.mjs": A}).complete(), [])
        gone = {k: v for k, v in INDEX.items() if not k.endswith(".mjs") and k != "package.json"}
        self.assertEqual(report(later, gone).complete(), [])
        # As long as one script is there, a name that nobody knows is a mistake.
        self.assertIn("does not belong", report(later).problems[0])

    def test_a_new_script_belongs_to_the_nearest_issue(self) -> None:
        r = report(index={**INDEX, "src/x/new.mjs": A, "src/y/c.mjs": A})
        self.assertEqual([(p, row.issue) for p, row in r.files.items() if row.state == "open"], [("src/x/new.mjs", 109), ("src/y/c.mjs", 111)])
        self.assertIn("other/z.mjs: no issue is responsible", report(index={**INDEX, "other/z.mjs": A}).problems)

    def test_a_missing_preserved_file_is_open(self) -> None:
        self.assertEqual(report(index={k: v for k, v in INDEX.items() if k != "docs/x.md"}).complete(), ["docs/x.md: open"])

    def test_a_claim_without_review_is_not_complete(self) -> None:
        missing = ["src/x/a.mjs: not reviewed", "src/x/b.mjs: not reviewed"]
        self.assertEqual(report({"review": None}).complete(), missing)
        for review in ({}, {"url": "https://example.com", "revision": B}, {**REVIEW, "revision": "main"}, {k: v for k, v in REVIEW.items() if k != "scope"}):
            r = report({"review": review})
            self.assertEqual((len(r.problems), r.complete()[1:]), (1, missing))

    def test_a_review_of_the_right_form_counts_only_with_evidence(self) -> None:
        document = copy.deepcopy(DOCUMENT)
        document["claims"][0]["review"] = {**REVIEW, "scope": scope(109, CLAIM, INDEX)}
        r = build(INDEX, INVENTORY, COMMANDS, STORES, {"109.json": document, "110.json": ROOT})
        self.assertEqual((r.problems, len([x for x in r.complete() if "not reviewed" in x])), ([], 4))

    def test_a_command_without_its_program_is_not_complete(self) -> None:
        index = {k: v for k, v in INDEX.items() if k != PROGRAMS["dsi"]}
        self.assertEqual(report(index=index).complete(), ["command x: not ported"])

    def test_refuses_empty_and_wrong_claims(self) -> None:
        wrong: list[tuple[dict[str, Any], str]] = [
            ({"tests": []}, "needs its native files and tests"),
            ({"native": ["native/none/"]}, "not tracked"),
            ({"native": ["src/x/a.mjs"]}, "not tracked"),
            ({"state": "done"}, "needs a state"),
            ({"state": "retired"}, "needs a reason"),
            ({"legacy": {"package.json": A}}, "does not belong"),
            ({"legacy": {"src/x/a.mjs": "main"}}, "needs the blob"),
        ]
        for change, text in wrong:
            r = report(change)
            self.assertTrue(any(text in p for p in r.problems), (change, r.problems))
            self.assertIn("src/x/a.mjs: open", r.complete())
        self.assertTrue(any("twice" in p for p in report(claims=[CLAIM, CLAIM]).problems))
        self.assertTrue(report(issue=110).problems and report(schema="x").problems)
        self.assertIn("store S: no migration", report(stores=[]).complete())
        # A claim that nobody has reviewed is another gap than a missing one.
        unread = report(stores=[{"path": "S", "native": ["native/x/lib.rs"], "tests": ["native/x/test.rs"]}])
        self.assertEqual([x for x in unread.complete() if "store" in x], ["store S: not reviewed"])

    def test_a_pending_command_is_missing(self) -> None:
        commands = {"commands": [{"name": "x", "issue": 109, "state": "pending", "legacy": "src/x/a.mjs"}]}
        r = build(INDEX, INVENTORY, commands, STORES, {"109.json": DOCUMENT, "110.json": ROOT}, accepts)
        self.assertEqual(r.complete(), ["command x: not ported"])


if __name__ == "__main__":
    unittest.main()
