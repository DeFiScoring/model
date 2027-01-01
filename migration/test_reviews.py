import contextlib
import copy
import datetime
import io
import json
import random
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import reviews
from reviews import claim_id, fetch, look, report, scope, state

A, B, C = "a" * 40, "b" * 40, "c" * 40
NOW = datetime.datetime(2026, 1, 2, tzinfo=datetime.UTC)
INDEX = {"native/x/lib.rs": A, "native/x/test.rs": B, "native/y/lib.rs": C}
CLAIM: dict[str, Any] = {"state": "ported", "legacy": {"src/b.mjs": B, "src/a.mjs": A}, "native": ["native/x/"], "tests": ["native/x/test.rs"], "differences": ["One."]}
STORE: dict[str, Any] = {"path": "S", "native": ["native/x/lib.rs"], "tests": ["native/x/test.rs"]}
NAME, DIGEST = claim_id(109, CLAIM), scope(109, CLAIM, INDEX)
REVIEW = {"url": "https://github.com/DeFiScoring/model/pull/7#pullrequestreview-8", "revision": C, "scope": DIGEST}
TOLD: dict[str, Any] = {
    "state": "APPROVED",
    "later": False,
    "commit": C,
    "reviewer": "reader",
    "person": True,
    "standing": "write",
    "writers": ["writer"],
    "body": f"dsi-review approve {NAME} {DIGEST}",
}


def evidence(told: Any, at: datetime.datetime = NOW) -> dict[str, Any]:
    return {"schema": reviews.SCHEMA, "repo": reviews.REPO, "at": at.isoformat(), "reviews": {"7/8": told}}


def answer(claim: dict[str, Any] | None = None, index: dict[str, str] | None = None, told: Any = TOLD, then: Any = INDEX, **more: Any) -> tuple[str, str | None]:
    value = {**CLAIM, "review": REVIEW, **(claim or {})}
    return state(109, value, INDEX if index is None else index, more.get("evidence", evidence(told)), more.get("now", NOW), lambda _: then, dirty=more.get("dirty", frozenset()))


class ReviewTest(unittest.TestCase):
    def test_an_approval_of_another_person_for_these_files_counts(self) -> None:
        self.assertEqual(answer(), ("verified", None))
        self.assertEqual(answer(told={**TOLD, "body": f"Fine.\r\n{TOLD['body']}\r\nThanks"}), ("verified", None))

    def test_every_change_of_what_is_covered_makes_it_stale(self) -> None:
        changed: dict[str, tuple[dict[str, Any], dict[str, str]]] = {
            "a native file": ({}, {**INDEX, "native/x/lib.rs": B}),
            "a test": ({}, {**INDEX, "native/x/test.rs": A}),
            "an executable mode": ({}, {**INDEX, "native/x/lib.rs": f"100755 {A}"}),
            "a new file in a named directory": ({}, {**INDEX, "native/x/new.rs": A}),
            "a file that is gone": ({}, {k: v for k, v in INDEX.items() if k != "native/x/lib.rs"}),
            "the legacy file": ({"legacy": {**CLAIM["legacy"], "src/a.mjs": C}}, INDEX),
            "one more legacy file": ({"legacy": {**CLAIM["legacy"], "src/c.mjs": C}}, INDEX),
            "a difference": ({"differences": ["Two."]}, INDEX),
            "the state": ({"state": "retired", "reason": "x"}, INDEX),
            "fewer tests": ({"tests": []}, INDEX),
        }
        for name, (claim, index) in changed.items():
            with self.subTest(name):
                self.assertEqual(answer(claim, index), ("stale", None))

    def test_an_unrelated_change_and_another_order_keep_it(self) -> None:
        self.assertEqual(answer(index={**INDEX, "native/y/lib.rs": A, "README.md": A}), ("verified", None))
        self.assertEqual(answer({"legacy": dict(sorted(CLAIM["legacy"].items()))}, dict(reversed(INDEX.items()))), ("verified", None))

    def test_what_does_not_count(self) -> None:
        other = "sha256:" + "0" * 64
        for reason, told in {
            "not_on_github": None,
            "not_an_approval": {**TOLD, "state": "DISMISSED"},
            "taken_back_later": {**TOLD, "later": True},
            "another_revision": {**TOLD, "commit": A},
            "not_a_person": {**TOLD, "person": False},
            "no_right_to_review": {**TOLD, "standing": "CONTRIBUTOR"},
            "own_work": {**TOLD, "writers": ["other", "Reader"]},
            "writer_unknown": {**TOLD, "writers": [None]},
            "only_repeated": {**TOLD, "body": TOLD["body"].replace("approve", "repeat")},
            "another_scope": {**TOLD, "body": f"dsi-review approve {NAME} {other}"},
        }.items():
            with self.subTest(reason):
                self.assertEqual(answer(told=told), ("refused", reason))
        for told in (
            {**TOLD, "state": "COMMENTED"},
            {**TOLD, "reviewer": None},
            {**TOLD, "writers": []},
            {**TOLD, "body": "Looks good"},
            {**TOLD, "body": f"x {TOLD['body']}"},
            {},
        ):
            self.assertEqual(answer(told=told)[0], "refused", told)

    def test_dirty_scope_and_conflicting_endorsements_never_count(self) -> None:
        self.assertEqual(answer(index={**INDEX, "src/a.mjs": B}), ("stale", "legacy_blob_changed"))
        self.assertEqual(answer(dirty=frozenset({"native/x/new.rs"})), ("stale", "covered_worktree_has_changes"))
        self.assertEqual(answer(dirty=frozenset({"native/y/lib.rs"})), ("verified", None))
        extra = f"dsi-review approve {NAME} sha256:{'0' * 64}"
        for body in (f"{extra}\n{TOLD['body']}", f"{TOLD['body']}\n{extra}"):
            self.assertEqual(answer(told={**TOLD, "body": body}), ("refused", "another_scope"))
        self.assertEqual(answer(evidence={**evidence(TOLD), "repo": "other/repo"}), ("unverified", "no_fresh_evidence"))

    def test_the_reviewed_commit_had_to_have_the_same_files(self) -> None:
        self.assertEqual(answer(then={**INDEX, "native/x/lib.rs": B}), ("refused", "revision_has_other_files"))
        self.assertEqual(answer(then=None), ("unverified", "revision_not_here"))

    def test_existing_legacy_bytes_at_the_reviewed_revision_must_match(self) -> None:
        current = {**INDEX, "src/a.mjs": f"100644 {A}"}
        self.assertEqual(answer(index=current, then=current), ("verified", None))
        self.assertEqual(
            answer(index=current, then={**INDEX, "src/a.mjs": f"100644 {B}"}),
            ("refused", "revision_has_other_legacy_bytes"),
        )

    def test_without_a_fresh_answer_nothing_is_verified(self) -> None:
        old, future = NOW - datetime.timedelta(hours=reviews.HOURS, seconds=1), NOW + datetime.timedelta(seconds=1)
        given: Any
        for given in (None, [], {}, {"schema": "x"}, evidence(TOLD, old), evidence(TOLD, future), {**evidence(TOLD), "at": "x"}, {**evidence(TOLD), "at": "2026-01-02"}):
            self.assertEqual(answer(evidence=given), ("unverified", "no_fresh_evidence"), given)
        self.assertEqual(answer(now=None), ("unverified", "no_fresh_evidence"))
        self.assertEqual(answer(evidence=evidence(TOLD, NOW - datetime.timedelta(hours=reviews.HOURS))), ("verified", None))

    def test_a_record_of_another_form_is_malformed(self) -> None:
        self.assertEqual(answer({"review": None}), ("missing", None))
        for change in (
            {"url": "https://github.com/DeFiScoring/model/pull/7"},
            {"url": REVIEW["url"].replace("DeFiScoring", "other")},
            {"revision": "main"},
            {"scope": "x"},
            {"more": "x"},
            {"url": 1},
        ):
            self.assertEqual(answer({"review": {**REVIEW, **change}}), ("malformed", None), change)

    def test_a_store_and_a_claim_have_different_digests(self) -> None:
        self.assertEqual(claim_id(109, STORE, True), "109/store/S")
        self.assertNotEqual(scope(109, STORE, INDEX, True), scope(110, STORE, INDEX, True))


class FetchTest(unittest.TestCase):
    """GitHub is a table here. `look` was tried against the real one by hand, but no review existed then."""

    def table(self, **change: Any) -> dict[str, Any]:
        person = {"login": "reader", "type": "User"}
        mine = {"id": 8, "state": "APPROVED", "commit_id": C, "user": person, "author_association": "MEMBER", "body": TOLD["body"] + "\nprivate words"}
        rows = {
            "pull": {"user": {"login": "opener"}, "head": {"sha": C}}, "reviews": [mine],
            "commits": [{"author": {"login": "writer"}}], "permission": {"user": person, "permission": "write"},
            "pull_commits": [{"sha": C}], **change,
        }
        return rows

    def asked(self, rows: dict[str, Any]) -> Any:
        def ask(path: str) -> Any:
            if "/collaborators/" in path:
                return rows["permission"]
            if "/pulls/7/commits?" in path:
                return rows["pull_commits"]
            if "/commits?" in path:
                return rows["commits"] if path.endswith("page=1") else []
            return rows["reviews"] if "/reviews?" in path else rows["pull"]

        return ask

    def told(self, **change: Any) -> Any:
        return look("o/n", 7, 8, C, ["native/x/"], self.asked(self.table(**change)))

    def test_what_is_kept_of_the_answer(self) -> None:
        self.assertEqual(self.told(), {**TOLD, "writers": ["opener", "writer"]})

    def test_a_later_no_of_the_same_person_takes_it_back(self) -> None:
        def after(who: str, what: str) -> Any:
            return self.told(reviews=[*self.table()["reviews"], {"id": 9, "state": what, "user": {"login": who}}])["later"]

        self.assertEqual([after("Reader", "CHANGES_REQUESTED"), after("reader", "COMMENTED"), after("other", "CHANGES_REQUESTED")], [True, False, False])

    def test_missing_answers_never_help(self) -> None:
        self.assertIsNone(self.told(reviews=None))
        self.assertIsNone(self.told(reviews=[]))
        self.assertIsNone(self.told(pull=None))
        for commits in (None, [], [{"author": None}]):
            self.assertEqual(self.told(commits=commits)["writers"], [None], commits)

    def test_current_standing_and_reviewed_pr_commit_are_required(self) -> None:
        self.assertIsNone(self.told(permission=None))
        self.assertEqual(self.told(permission={"permission": "read", "user": {"login": "reader"}})["standing"], "read")
        moved = {**self.table()["pull"], "head": {"sha": A}}
        self.assertIsNone(self.told(pull=moved, pull_commits=[{"sha": A}]))
        self.assertEqual(self.told(pull=moved)["commit"], C)
        self.assertEqual(answer(told={**TOLD, "standing": "read"}), ("refused", "no_right_to_review"))

    def test_a_list_is_read_to_its_end(self) -> None:
        sizes = {"1": 100, "2": 1}
        self.assertEqual(len(reviews.pages("x", lambda p: [{}] * sizes[p.rsplit("=", 1)[1]]) or []), 101)
        self.assertIsNone(reviews.pages("x", lambda p: [{}] * 100 if p.endswith("=1") else None))

    def test_a_fetched_answer_supports_the_claim(self) -> None:
        document = {"109.json": {"issue": 109, "claims": [{**CLAIM, "review": REVIEW}, {**CLAIM, "legacy": {"z": A}, "review": None}], "stores": [STORE]}}
        got = fetch(reviews.REPO, document, NOW, self.asked(self.table()))
        self.assertEqual(list(got["reviews"]), ["7/8"])
        self.assertEqual(answer(evidence=json.loads(json.dumps(got))), ("verified", None))

    def test_ambiguous_revision_for_one_review_is_order_independent(self) -> None:
        claim = {**CLAIM, "review": REVIEW}
        other = {**CLAIM, "legacy": {"src/other.mjs": B}, "review": {**REVIEW, "revision": B}}
        for rows in ([claim, other], [other, claim]):
            document = {"109.json": {"issue": 109, "claims": rows}}
            never = mock.Mock(side_effect=AssertionError("conflicting revisions must not be fetched"))
            self.assertEqual(fetch(reviews.REPO, document, NOW, never)["reviews"], {"7/8": None})
            never.assert_not_called()


class ReportTest(unittest.TestCase):
    def test_the_order_of_the_claims_does_not_matter(self) -> None:
        rows: list[tuple[str, str, str | None]] = [("109/b", "missing", None), ("21/a", "refused", "own_work"), ("109/a", "verified", None)]
        text = report(rows)
        self.assertEqual([x.split(":")[0].strip() for x in text.splitlines()], ["#21", "21/a", "#109", "109/a", "109/b"])
        for _ in range(5):
            random.shuffle(rows)
            self.assertEqual(report(rows), text)
        self.assertIn("(own_work). Next: ", text)

    def test_the_program_in_a_copy_of_the_repository(self) -> None:
        """The claims and Git are real here. Only the answer of GitHub is made up."""
        import ledger

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            claim = {"state": "ported", "legacy": {"src/a.mjs": A}, "native": ["native/x.rs"], "tests": ["native/t.rs"], "review": None}
            document = {"schema": "dsi.migration.parity.v1", "issue": 109, "claims": [claim], "stores": []}
            for name, text in {"native/x.rs": "x", "native/t.rs": "t", "migration/parity/109.json": json.dumps(document)}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")

            def git(*args: str) -> str:
                line = ["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args]
                return subprocess.run(line, check=True, capture_output=True, text=True).stdout.strip()

            def run(*args: str) -> tuple[int, str]:
                out = io.StringIO()
                with mock.patch.object(ledger, "ROOT", root), mock.patch("sys.argv", ["reviews.py", *args]), contextlib.redirect_stdout(out):
                    return reviews.main(), out.getvalue()

            git("init", "-q")
            git("add", "-A")
            git("commit", "-q", "-m", "x")
            code, line = run("lines", "109")
            self.assertEqual((code, line.split()[2]), (0, "109/src/a.mjs"))
            self.assertEqual(run("report")[0], 1)
            revision, saved = git("rev-parse", "HEAD"), copy.deepcopy(document)
            saved["claims"][0]["review"] = {**REVIEW, "revision": revision, "scope": line.split()[3]}  # type: ignore[index]
            (root / "migration/parity/109.json").write_text(json.dumps(saved), encoding="utf-8")
            file = root / "evidence.json"
            told = evidence({**TOLD, "commit": revision, "body": line}, datetime.datetime.now(datetime.UTC))
            file.write_text(json.dumps(told), encoding="utf-8")
            code, text = run("report", "--evidence", str(file))
            self.assertEqual((code, "1 of 1 reviews are verified" in text), (0, True), text)
            (root / "native/t.rs").write_text("weaker", encoding="utf-8")
            git("add", "-A")
            self.assertIn("stale", run("report", "--evidence", str(file))[1])
            # After the removal nobody asks again. Without a record it still fails.
            for name, text in {
                "migration/legacy-inventory.v1.json": json.dumps({"files": [["src/a.mjs", A, 109, "port"]], "pending_candidates": []}),
                "migration/stores.v1.json": '{"stores": []}',
                "native/rust/crates/dsi-cli/commands.v1.json": '{"commands": []}',
            }.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            now = datetime.datetime.now(datetime.UTC)
            fetched = json.loads(file.read_text(encoding="utf-8"))
            self.assertEqual([ledger.load(root, fetched, now).complete(), ledger.load(root, recorded=True).complete()], [["src/a.mjs: not reviewed"], []])
            (root / "migration/parity/109.json").write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(ledger.load(root, recorded=True).complete(), ["src/a.mjs: not reviewed"])


if __name__ == "__main__":
    unittest.main()
