"""From an accepted patch to a draft, and from a revert in Git to the end of an entry."""

from __future__ import annotations

import json
import time
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import Repo
from memory.memory_support import NONE, REPO, TEST, ids, receipt, refused, setup, submission

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.memory.accepted import accepted_change, draft_from_accepted
from dsi_intelligence.memory.history import files_of, read_reverts, revision_id, sync_history

AT, LATER = "2026-01-10T00:00:00Z", "2026-01-20T00:00:00Z"
FAILURE = {"test": "limiter resets", "error": "AssertionError", "message": "expected 3 but got 0", "frames": []}


def D(s: str) -> str:
    return digest(f"synthetic {s}")


def make(base: Path) -> SimpleNamespace:
    git = Repo(base / "repo")
    before = git.commit({"src/limiter.mjs": "old"}, "start")
    after = git.commit({"src/limiter.mjs": "new", "test/limiter.test.mjs": "test"}, "Fix the limiter because the clock was wrong")
    w = setup(base / "home")

    def change(**o: Any) -> dict[str, Any]:
        return accepted_change(**{"clone": git.dir, "repo": REPO, "before": before, "after": after, "branch": "main", **o})

    def sync(**o: Any) -> dict[str, Any]:
        return sync_history(w.m, **{"clone": git.dir, "repo": REPO, "branch": "main", "at": LATER, **o})

    return SimpleNamespace(git=git, memory=w.m, state=w.state, before=before, after=after, change=change, sync=sync)


@pytest.fixture
def w(tmp_path: Path) -> SimpleNamespace:
    return make(tmp_path / "one")


def receipts(c: dict[str, Any]) -> list[dict[str, Any]]:
    of = lambda kind, seed, outcome: receipt(
        {"repo": REPO, "body": c}, {"kind": kind, "digest": D(seed)}, outcome, started_at="2026-01-02T00:00:00Z", finished_at="2026-01-02T00:01:00Z")
    return [of("task", "before", "failed"), of("patch", "patch", "passed"), of("replay", "fixture", "passed")]


def given(change: dict[str, Any], **o: Any) -> dict[str, Any]:
    return {
        "change": change, "id": "exp.limiter", "task_id": "task.limiter", "failure": FAILURE, "receipts": receipts(change), "at": AT, "exclusion": NONE,
        "diagnosis": {
            "stated_by": {"id": "actor.model"}, "cause": {"id": "cause.clock", "text": "The limiter reads the wall clock."},
            "applies_to": ["src/limiter.mjs"], "contraindications": ["Not for block time."],
        },
        "verification": {"test": TEST, "environment": {"runtime": "node 22"}, "patch_digest": D("patch"), "fixture_digest": D("fixture")}, **o,
    }


def draft(change: dict[str, Any], **o: Any) -> dict[str, Any]:
    r = draft_from_accepted(**given(change, **o))
    assert r["status"] == "draft"
    return r["experience"]


def admit(memory: Any, x: dict[str, Any], rs: list[dict[str, Any]], at: str = AT) -> str:
    return memory.admit(**submission(x, receipts=rs, at=at))["status"]


def status(m: Any, at: str = LATER) -> dict[str, str]:
    return {e["id"]: e["status"] for e in m.entries(as_of=at)}


def derived(x: dict[str, Any], id: str, sha: str | None = None, **o: Any) -> dict[str, Any]:
    y = {**deepcopy(x), "id": id, "parents": [x["id"]], **o}
    return {**y, "body": {**y["body"], "post_fix_sha": sha * 40}} if sha else y


def test_an_accepted_patch_becomes_a_complete_draft_that_a_person_still_has_to_admit(w) -> None:
    c = w.change()
    x = draft(c, sources=["doc.incident"])
    assert x["parents"] == sorted(["doc.incident", revision_id(REPO, w.after)]) and x["body"]["cause"]["id"] == "cause.clock"
    assert x["scope"] == ["src/limiter.mjs"] and x["counterevidence"] == ["Not for block time."] and x["body"]["post_fix_sha"] == w.after
    assert status(w.memory) == {}, "a draft is stored nowhere"
    assert admit(w.memory, x, receipts(c)) == "admitted" and status(w.memory) == {"exp.limiter": "current"}


def test_a_merge_alone_teaches_nothing_and_the_commit_message_is_never_used(w) -> None:
    c = w.change()
    assert "clock" not in json.dumps(c)
    assert draft_from_accepted(change=c, id="exp.x", task_id="task.x", at=AT, exclusion=NONE) == {
        "status": "insufficient",
        "missing": ["applicable_context", "contraindications", "failure_signature", "receipts", "regression_test", "root_cause", "verification"],
    }
    refused("change_malformed", draft_from_accepted, **given({**c, "title": "Fix the clock"}))
    for bad in ({"at": "2026-02-30T00:00:00Z"}, {"review_days": 0}, {"review_days": 366}, {"review_days": True}):
        refused("invalid_arguments", draft_from_accepted, **given(c, **bad))


def test_what_is_missing_for_a_draft_is_named(w) -> None:
    c = w.change()
    i = given(c)
    missing = lambda **o: draft_from_accepted(**{**i, **o}).get("missing")
    assert missing(diagnosis={**i["diagnosis"], "contraindications": []}) == ["contraindications"]
    elsewhere = {**i["verification"], "test": {**TEST, "argv": ["node", "--test", "test/other.test.mjs"]}}
    assert missing(verification=elsewhere) == ["regression_test_in_source"]
    b, a, f = receipts(c)
    assert missing(receipts=[a, a, f]) == ["not_reproduced"]
    assert missing(receipts=[b, {**a, "independent": False}, f]) == ["not_independent"]
    assert missing(receipts=[b, a]) == ["receipts"]
    refused("evaluation_material", draft_from_accepted, **{**i, "exclusion": exclusion_list(version="x", ids=["task.limiter"])})


def test_only_a_commit_on_the_accepted_branch_counts(w) -> None:
    w.git.git("checkout", "-q", "-b", "side")
    side = w.git.commit({"x.mjs": "x"}, "side")
    refused("change_not_accepted", w.change, after=side)
    refused("change_malformed", w.change, before=w.after, after=w.before)


def test_a_revert_ends_the_entry_and_what_was_built_on_it_once(w) -> None:
    c = w.change()
    x, rs = draft(c), receipts(c)
    admit(w.memory, x, rs)
    admit(w.memory, derived(x, "exp.child"), rs)
    admit(w.memory, derived(x, "exp.grandchild", parents=["exp.child"]), rs)
    assert w.sync()["reverted"] == []
    by = w.git.commit({"src/limiter.mjs": "old"}, f'Revert "Fix"\n\nThis reverts commit {w.after}.')
    assert read_reverts(clone=w.git.dir, branch="main")["reverts"] == [{"reverted": w.after, "by": by}]
    assert sorted(w.sync()["reverted"]) == ["exp.child", "exp.grandchild", "exp.limiter"] and w.sync()["reverted"] == []
    w.git.commit({"src/limiter.mjs": "new"}, f"Reapply\n\nThis reverts commit {by}.")
    assert w.sync()["reverted"] == [] and status(w.memory)["exp.limiter"] == "reverted"


def test_an_entry_built_on_a_corrected_one_has_to_be_proven_again(w) -> None:
    c = w.change()
    x, rs = draft(c), receipts(c)
    admit(w.memory, x, rs)
    admit(w.memory, derived(x, "exp.child", "b"), rs)
    admit(w.memory, derived(x, "exp.better", "c", supersedes="exp.limiter"), rs, "2026-01-15T00:00:00Z")
    assert status(w.memory) == {"exp.better": "current", "exp.child": "parent_changed", "exp.limiter": "superseded"}
    assert status(w.memory, "2026-01-12T00:00:00Z")["exp.child"] == "current"
    r = w.memory.lookup(kind="repair", as_of=LATER)
    assert ids(r["hits"]) == ["exp.better"] and next(h for h in r["history"] if h["id"] == "exp.child")["status"] == "parent_changed"
    w.git.commit({}, "nothing")
    assert w.sync()["dependents"] == []


def test_a_reverted_parent_is_reported_with_its_dependents_and_a_loop_does_not_hang(w) -> None:
    c = w.change()
    x, rs = draft(c), receipts(c)
    admit(w.memory, x, rs)
    admit(w.memory, derived(x, "exp.child", "b", parents=["exp.limiter", "exp.loop"]), rs)
    admit(w.memory, derived(x, "exp.loop", "c", parents=["exp.child"]), rs)
    assert status(w.memory)["exp.loop"] == "current"
    w.git.commit({}, f"This reverts commit {w.after[:12]}.")
    for dry_run in (True, False):
        r = w.sync(dry_run=dry_run)
        assert r["reverted"] == ["exp.limiter"] and r["dependents"] == ["exp.child", "exp.loop"], dry_run


def test_a_withdrawn_incident_record_removes_the_lesson_that_rests_on_it(w) -> None:
    c = w.change()
    admit(w.memory, draft(c, sources=["doc.incident"]), receipts(c))
    w.state.update(sequence=2, withdrawn=["doc.incident"])
    assert status(w.memory) == {"exp.limiter": "withdrawn"} and w.memory.lookup(as_of=LATER)["withheld"] == 1


def test_unclear_reverts_removed_tests_and_a_rewritten_branch_are_reported(w) -> None:
    c = w.change()
    admit(w.memory, draft(c), receipts(c))
    w.git.commit({"test/limiter.test.mjs": None}, "Reverts example/synthetic#12")
    w.git.commit({}, f"This reverts commit {'d' * 40}.")
    w.git.commit({}, f'Quote: "This reverts commit {w.after}."')
    r = w.sync()
    assert r["reverted"] == [] and sorted(u["reason"] for u in r["unresolved"]) == ["only_a_pull_request_number", "unknown_commit"]
    assert r["check"] == [{"id": "exp.limiter", "reason": "regression_test_removed"}]
    assert read_reverts(clone=w.git.dir, branch="main", since=r["head"])["unresolved"] == []
    w.git.git("reset", "-q", "--hard", w.after)
    assert refused("history_rewritten", w.sync, since=r["head"]).kind == "drift"
    refused("as_of_required", w.sync, at="now")


def test_a_revert_of_one_commit_or_of_the_merge_that_brought_it_in_ends_the_entry(tmp_path: Path) -> None:
    a = make(tmp_path / "a")
    c = a.change(after=a.git.commit({"src/limiter.mjs": "newer"}, "second"))
    admit(a.memory, draft(c), receipts(c))
    a.git.commit({}, f"This reverts commit {a.after}.")
    assert a.sync()["reverted"] == ["exp.limiter"]
    b = make(tmp_path / "b")
    b.git.git("checkout", "-q", "-b", "pr")
    head = b.git.commit({"src/limiter.mjs": "pr"}, "pr")
    b.git.git("checkout", "-q", "main")
    b.git.commit({"other.mjs": "x"}, "other")
    b.git.git("merge", "-q", "--no-ff", "-m", "merge", "pr")
    merge = b.git.git("rev-parse", "HEAD")
    d = b.change(before=b.after, after=head)
    admit(b.memory, draft(d), receipts(d))
    b.git.commit({}, f"Revert\n\nThis reverts commit {merge}, reversing\nchanges made to {b.after}.")
    assert b.sync()["reverted"] == ["exp.limiter"]
    refused("change_reverted", b.change, before=b.after, after=head)


def test_a_reapplied_change_can_be_proven_again(w) -> None:
    by = w.git.commit({}, f"This reverts commit {w.after}.")
    again = w.git.commit({}, f"This reverts commit {by}.")
    refused("change_reverted", w.change)
    assert w.change(before=by, after=again)["post_fix_sha"] == again and w.change(after=again)["post_fix_sha"] == again


def test_lists_of_commits_upper_case_and_a_revert_without_an_id_are_read_or_reported(w) -> None:
    w.git.commit({}, f"This reverts commits {w.before} and {w.after.upper()}.")
    w.git.commit({}, "Reverts #12")
    w.git.commit({}, "This reverts commit from yesterday.")
    r = read_reverts(clone=w.git.dir, branch="main")
    assert [x["reverted"] for x in r["reverts"]] == [w.before, w.after]
    assert [x["reason"] for x in r["unresolved"]] == ["no_commit_id", "only_a_pull_request_number"]


def test_many_shared_parents_stay_fast(w) -> None:
    c = w.change()
    x, rs, last = draft(c), receipts(c), []
    for level in range(14):
        now = [f"exp.l{level}n{i}" for i in range(3)]
        for id in now:
            admit(w.memory, {**deepcopy(x), "id": id, "parents": last}, rs)
        last = now
    start = time.perf_counter()
    assert list(status(w.memory).values()) == ["current"] * 42
    assert time.perf_counter() - start < 2


def test_an_entry_from_an_unknown_commit_is_reported_and_only_named_test_files_count(w) -> None:
    c = w.change()
    x = draft(c)
    admit(w.memory, {**x, "body": {**x["body"], "post_fix_sha": "e" * 40}, "parents": []}, receipts(c))
    assert w.sync()["check"] == [{"id": "exp.limiter", "reason": "source_commit_unknown"}]
    assert files_of(["node", "./a/b.mjs", "x.py\n", "c.test.ts", "é.py", 5, "-v", "d.go"]) == ["a/b.mjs", "c.test.ts", "d.go"]
