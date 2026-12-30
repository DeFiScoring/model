"""Admission, reading, replay, withdrawal and storage of engineering memory."""

from __future__ import annotations

import asyncio
import json
import shutil
from copy import deepcopy

import pytest
from memory.memory_support import (
    ENV,
    FP,
    LATER,
    NOW,
    REPO,
    ask,
    attempt,
    hexa,
    ids,
    killed_writer,
    receipt,
    receipts_for,
    refused,
    repair,
    submission,
    tries,
)
from samples import sample

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.fingerprint import fingerprint, normalize_message
from dsi_intelligence.memory.fixture import build_fixture, minimize
from dsi_intelligence.memory.replay import replay_tasks


def test_a_reproduced_and_approved_repair_is_found_with_its_evidence(world) -> None:
    m = world().m
    m.record_attempt(attempt())
    x = repair(body={"failed_attempts": ["attempt.timeout"]})
    assert m.admit(**submission(x))["status"] == "admitted"
    r = ask(m, environment=ENV)
    [h] = r["hits"]
    assert h["body"]["cause"]["id"] == "cause.wall-clock" and len(h["receipt_digests"]) == 3 and h["counterevidence"]
    assert (h["trust"], h["status"], h["environment_matches"], r["ambiguous"]) == ("simulated", "current", True, False)
    assert ask(m, environment={"runtime": "node 24"})["hits"][0]["environment_matches"] is False and ask(m)["hits"][0]["environment_matches"] is None
    assert m.admit(**submission(x))["status"] == "duplicate"
    refused("experience_changed", m.admit, **submission(repair()))


def test_a_model_conclusion_stays_an_unverified_attempt(world) -> None:
    m = world().m
    assert m.record_attempt(attempt("attempt.ok", outcome="unverified", why="The model says that this works.")) == {"status": "recorded", "trust": "unverified"}
    assert ask(m)["hits"] == [] and [a["trust"] for a in m.attempts(fingerprint=FP, as_of=NOW)] == ["unverified"]
    refused("memory_malformed", m.record_attempt, attempt("attempt.x", outcome="verified"))
    refused("attempt_changed", m.record_attempt, attempt("attempt.ok"))
    judge = {"decided_by": {"id": "actor.judge", "role": "security-reviewer", "kind": "model"}}
    refused("not_admitted", m.admit, **submission(repair(), decision=judge))


def test_a_repair_needs_a_failing_test_independent_passes_and_a_different_approver(world) -> None:
    m, x = world().m, repair()
    good = receipts_for(x)

    def go(i: int | None, o: dict | None = None, decision: dict | None = None) -> str | None:
        receipts = deepcopy(good)
        if i is not None:
            receipts[i] = {**receipts[i], **(o or {})}
        try:
            m.admit(**submission(x, receipts=receipts, decision=decision))
        except DsiError as e:
            return e.code
        return None

    actor = lambda id, kind: {"id": id, "role": "test-simulation-engineer", "kind": kind}
    assert go(0, receipt(x, good[0]["subject"], "passed")) == "not_reproduced"
    assert go(1, receipt(x, good[1]["subject"], "failed")) == "not_reproduced"
    assert go(1, {"subject": {"kind": "patch", "digest": hexa("other")}}) == "not_reproduced"
    assert go(2, {"subject": {"kind": "replay", "digest": hexa("other")}}) == "not_reproduced"
    assert go(1, {"base_sha": hexa("elsewhere", 40)}) == "not_reproduced"
    assert go(1, {"finished_at": "2026-01-11T00:00:00Z"}) == "not_reproduced"
    assert go(1, {"independent": False}) == "not_independent"
    assert go(1, {"verifier": actor("actor.other", "model")}) == "not_independent"
    assert go(1, {"verifier": actor("actor.model", "tool"), "author": actor("actor.a", "tool")}) == "not_independent"
    assert go(None, None, {"decided_by": {"id": "actor.writer", "role": "human-owner", "kind": "human"}}) == "self_review"
    refused("not_reproduced", m.admit, **submission(x, receipts=good[:2]))
    assert go(None) is None


def test_one_symptom_with_two_causes_returns_both_and_is_ambiguous(world) -> None:
    m = world().m
    m.admit(**submission(repair()))
    m.admit(**submission(repair("exp.shared-state", {"cause": {"id": "cause.shared-state", "text": "Two tests share one limiter."}})))
    r = ask(m)
    assert r["ambiguous"] is True and [h["body"]["cause"]["id"] for h in r["hits"]] == ["cause.wall-clock", "cause.shared-state"]


def test_superseded_and_reverted_repairs_become_history_from_that_date_on(world) -> None:
    m = world().m
    m.admit(**submission(repair()))
    m.admit(**submission(repair("exp.clock-2", supersedes="exp.clock"), at="2026-01-20T00:00:00Z"))
    r = ask(m)
    assert ids(r["hits"]) == ["exp.clock-2"] and [(h["id"], h["status"]) for h in r["history"]] == [("exp.clock", "superseded")]
    assert ids(ask(m, as_of="2026-01-15T00:00:00Z")["hits"]) == ["exp.clock"]
    m.revert(id="exp.clock-2", reverted_by=hexa("revert", 40), reason="It broke the daily reset.", at="2026-01-25T00:00:00Z")
    after = ask(m)
    assert after["hits"] == [] and next(h for h in after["history"] if h["id"] == "exp.clock-2")["reverted"]["reason"] == "It broke the daily reset."
    assert len(ask(m, as_of="2026-01-22T00:00:00Z")["hits"]) == 1 and ask(m, as_of="2027-02-01T00:00:00Z")["hits"] == []


def test_a_replay_sees_neither_later_entries_nor_the_entry_that_solved_it(world) -> None:
    m, x = world().m, repair("exp.answer", task_id="task.past")
    m.admit(**submission(x))
    m.admit(**submission(repair("exp.later", task_id="task.other"), at="2026-03-01T00:00:00Z"))
    early = ask(m, as_of="2026-01-09T00:00:00Z")
    assert (early["hits"], early["history"], early["withheld"]) == ([], [], 0) and "exp.later" not in json.dumps(ask(m))
    assert ask(m, replay={"task_id": "task.past", "base_sha": hexa("z", 40)})["hits"] == []
    assert ask(m, replay={"task_id": "task.renamed", "base_sha": x["body"]["pre_fix_sha"]})["hits"] == []


def test_each_replay_read_uses_one_attempt_snapshot(world, monkeypatch) -> None:
    m = world().m
    m.record_attempt(attempt())
    reads = 0
    entries = m._tried.entries

    def counted():
        nonlocal reads
        reads += 1
        return entries()

    monkeypatch.setattr(m._tried, "entries", counted)
    replay = {"task_id": "task.future", "base_sha": hexa("other", 40)}
    ask(m, replay=replay)
    assert reads == 1
    m.attempts(fingerprint=FP, as_of=NOW, replay=replay)
    assert reads == 2


def test_revoking_an_input_removes_its_memories_and_marks_pending_plans_stale(world) -> None:
    w = world()
    m, impact = w.m, w.impact
    m.record_attempt(attempt())
    m.admit(**submission(repair(body={"failed_attempts": ["attempt.timeout"]})))
    m.admit(**submission(repair("exp.free", parents=[])))
    impact.register(id="plan.next", kind="plan", parents=[ask(m)["hits"][0]["node"]])
    impact.register(id="plan.free", kind="plan", parents=["memory:exp.free"])
    w.state.update(sequence=2, withdrawn=["doc.input"])
    assert m.refresh() == {"purge": [], "invalidate": ["memory:exp.clock"], "stale": ["plan.next"]}
    r = ask(m)
    assert (ids(r["hits"]), r["withheld"]) == (["exp.free"], 1) and impact.is_live("plan.free")
    refused("input_withdrawn", m.admit, **submission(repair("exp.new")))
    gone = m.withdraw(input=r["hits"][0]["receipt_digests"][0], reason="The runner was misconfigured.", at=LATER)
    assert gone["stale"] == ["plan.free"] and ask(m)["hits"] == []


def test_a_whole_entry_can_be_withdrawn(world) -> None:
    w = world()
    w.m.admit(**submission(repair()))
    w.impact.register(id="plan.a", kind="plan", parents=["memory:exp.clock"])
    assert w.m.withdraw(input="memory:exp.clock", reason="Wrong.", at=LATER)["stale"] == ["plan.a"] and ask(w.m)["hits"] == []


def test_a_restored_backup_does_not_bring_back_what_was_withdrawn(world) -> None:
    w = world()
    w.m.admit(**submission(repair()))
    shutil.copytree(w.base / "verified", w.base / "backup")

    def restore():
        shutil.rmtree(w.base / "verified")
        shutil.copytree(w.base / "backup", w.base / "verified")
        return w.open(impact=create_impact_map())

    w.state.update(sequence=5, withdrawn=["doc.input"])
    assert ask(restore())["hits"] == [], "a release revocation applies to old data"
    w.open().withdraw(input="exp.other", reason="x", at=LATER)
    refused("journal_behind_watermark", ask, restore())
    shutil.rmtree(w.base / "marks")
    refused("watermark_missing", lambda: ask(w.open()))


def test_an_older_or_missing_revocation_state_returns_nothing(world) -> None:
    w = world(state={"sequence": 4, "withdrawn": []})
    w.m.admit(**submission(repair()))
    w.state["sequence"] = 3
    refused("stale_revocation_state", ask, w.m)
    for broken in (None, lambda: None, lambda: {"sequence": 4}, lambda: {"sequence": True, "withdrawn": []}, lambda: {"sequence": 4, "withdrawn": [1]}):
        refused("revocation_state_missing", ask, w.open(revocations=broken))


def test_a_changed_reordered_or_forked_journal_is_refused_and_a_torn_line_ignored(world) -> None:
    w = world()
    m = w.m
    m.admit(**submission(repair()))
    m.admit(**submission(repair("exp.b")))
    f = w.base / "verified" / "journal.jsonl"
    good = f.read_text("utf-8")
    f.write_text(good.replace("wall clock", "wall-clock"), "utf-8")
    refused("journal_corrupt", ask, m)
    f.write_text("\n".join(reversed(good.split("\n")[:2])) + "\n", "utf-8")
    refused("journal_corrupt", ask, m)
    f.write_text(good + '{"seq":2,"ev', "utf-8")
    assert len(ask(m)["hits"]) == 2
    m.admit(**submission(repair("exp.c")))
    assert len(ask(m)["hits"]) == 3


def test_an_interrupted_write_is_repeated_without_a_second_entry(world) -> None:
    stop = True

    def crash(_: str) -> None:
        if stop:
            raise RuntimeError("crash")

    m = world(faults=crash).m
    with pytest.raises(RuntimeError, match="crash"):
        m.admit(**submission(repair()))
    stop = False
    assert m.admit(**submission(repair()))["status"] == "duplicate" and len(ask(m)["hits"]) == 1


def test_blind_prompts_answers_reviewer_secrets_and_credentials_are_refused(world) -> None:
    w = world()
    for k in ("blind_prompt", "expected_answer", "reviewer_notes", "transcript"):
        refused("evaluation_material", w.m.record_attempt, attempt("attempt.a", environment={k: "CANARY"}))
    refused("secret_like_value", w.m.record_attempt, attempt("attempt.a", why="key " + "AKIA" + "A" * 16))
    held = w.open(exclusion=exclusion_list(version="1", ids=["task.limiter"]))
    refused("evaluation_material", held.record_attempt, attempt())
    refused("evaluation_material", held.admit, **submission(repair()))
    refused("evaluation_material", w.open(exclusion=None).record_attempt, attempt())
    assert not (w.base / "attempts" / "journal.jsonl").exists()


def test_decisions_and_review_findings_need_a_citation_and_a_human_approval(world) -> None:
    m = world().m
    entry = lambda kind, body: {**repair(f"exp.{kind.replace('_', '-')}"), "kind": kind, "body": body}
    d = entry("decision", {
        "statement": "Digests use code-unit order.", "rationale": "Locale order differs between machines.",
        "rejected_options": [{"option": "localeCompare", "reason": "It gave two digests."}], "citations": [sample("citation")],
    })
    m.admit(**submission(d))
    m.admit(**submission(entry("review_finding", {
        "statement": "The lock had no owner check.", "subject_digest": hexa("s"), "severity": "medium", "resolution": "fixed", "citations": [sample("citation")],
    })))
    assert [h["body"]["rejected_options"][0]["option"] for h in m.lookup(kind="decision", as_of=NOW)["hits"]] == ["localeCompare"]
    refused("memory_malformed", m.admit, **submission({**d, "id": "exp.none", "body": {**d["body"], "citations": []}}))


def test_the_two_stores_must_be_separate_directories(world) -> None:
    w = world()
    refused("stores_must_be_separate", w.open, attempts=w.base / "verified")


def test_a_fingerprint_ignores_paths_times_and_numbers() -> None:
    f = lambda **o: fingerprint(**{"test": "t", "error": "E", "message": "timeout after 31ms at /home/a/x.mjs:12:3 (0xabc)", **o})["id"]
    assert f() == f(message="timeout after 9ms at /tmp/b/x.mjs:99:1 (0xdef)")
    assert f() != f(test="u") and f() != f(message="refused at /home/a/x.mjs:12:3")
    assert normalize_message("at 2026-01-01T00:00:00Z commit 0123456789abcdef0123") == "at <time> commit <hash>"
    for bad in ({"test": ""}, {"error": None}, {"frames": None}, {"frames": [{}]}, {"frames": [{"file": "a", "name": 1}]}):
        refused("failure_malformed", f, **bad)
    refused("secret_like_value", f, message="key " + "AKIA" + "A" * 16)


def test_a_fixture_is_minimal_repeatable_and_paired_with_a_negative_example() -> None:
    async def fails(p: list[str]) -> bool:
        return "b" in p and "g" in p

    o = {"parts": list("abcdefgh"), "fails": fails, "negative": ["b"], "scope": ["both present"]}
    go = lambda **k: asyncio.run(build_fixture(**{**o, **k}))
    assert go()["positive"] == ["b", "g"]
    refused("negative_example_fails_too", go, negative=["b", "g", "x"])
    refused("fixture_needs_negative_example_and_scope", go, negative=[])
    refused("failure_not_reproduced", lambda: asyncio.run(minimize(["a"], fails)))
    refused("fixture_run_limit", lambda: asyncio.run(minimize(list("abcdefgh"), fails, max_runs=3)))
    answers = iter([True])
    refused("failure_is_flaky", go, parts=["b"], fails=lambda _: next(answers, False))
    refused("failure_not_reproduced", go, fails=lambda _: 1)


def test_a_replay_measures_the_effect_and_is_invalid_when_an_answer_is_visible(world) -> None:
    m, first = world().m, repair("exp.first", task_id="task.first")
    m.admit(**submission(first))
    own = {k: first["body"][k] for k in ("patch_digest", "post_fix_sha")}

    def task(id: str, **o):
        return {
            "id": id, "task_id": f"task.{id}", "fingerprint": FP, "as_of": NOW, "repo": REPO, "base_sha": hexa(id, 40), "true_cause": "cause.wall-clock",
            "answer": {"patch_digest": hexa(f"p{id}"), "post_fix_sha": hexa(f"q{id}", 40)}, **o,
        }

    go = lambda *tasks: asyncio.run(replay_tasks(memory=m, tasks=list(tasks)))
    r = go(task("again"), task("early", as_of="2026-01-04T00:00:00Z"), task("first", answer=own), task("misled", true_cause="cause.other"))
    assert (r["valid"], r["leaks"], r["better"], r["worse"]) == (True, 0, 1, 1)
    assert [x["after"] for x in r["rows"]] == ["right", "none", "none", "wrong"]
    assert go(task("leak", answer={**own, "post_fix_sha": hexa("n", 40)}))["valid"] is False and go()["valid"] is False

    def nosy(given, _found):
        assert "true_cause" not in given and "answer" not in given

    asyncio.run(replay_tasks(memory=m, tasks=[task("again")], diagnose=nosy))

    def never_shown(given, found):
        assert found is None and "private_hint" not in given

    leak = task("leak", answer={**own, "post_fix_sha": hexa("n", 40)}, private_hint=own["patch_digest"])
    stopped = asyncio.run(replay_tasks(memory=m, tasks=[leak], diagnose=never_shown))
    assert (stopped["valid"], stopped["leaks"]) == (False, 1)

    def should_not_run(*_):
        pytest.fail("the task itself contains the answer's commit")

    bad_cutoff = task("after-fix", base_sha=own["post_fix_sha"], answer=own)
    stopped = asyncio.run(replay_tasks(memory=m, tasks=[bad_cutoff], diagnose=should_not_run))
    assert (stopped["valid"], stopped["leaks"]) == (False, 1)


# Cases from the independent review of this module.
def test_withdrawing_by_a_plain_id_works_and_an_unused_input_is_reported(world) -> None:
    w = world()
    m = w.m
    m.record_attempt(attempt())
    m.admit(**submission(repair()))
    gone = lambda input: m.withdraw(input=input, reason="Wrong.", at=LATER)["known"]
    assert gone("doc.nobody") is False and gone("exp.clock") is True
    assert ask(m)["hits"] == [] and tries(m) == ["attempt.timeout"]
    assert gone("attempt.timeout") is True and tries(m) == [] and "memory:exp.clock" in w.impact.withdrawn()
    for bad in ({"input": ""}, {"input": None}, {"reason": ""}, {"at": "2026-02-30T00:00:00Z"}):
        refused("memory_malformed", m.withdraw, **{"input": "x", "reason": "x", "at": LATER, **bad})


def test_revoking_the_source_of_an_attempt_reaches_the_repair_and_its_plans(world) -> None:
    w = world()
    w.m.record_attempt(attempt("attempt.a", parents=["doc.raw"]))
    w.m.admit(**submission(repair(body={"failed_attempts": ["attempt.a"]})))
    w.impact.register(id="plan.p", kind="plan", parents=["attempt:attempt.a"])
    w.state.update(sequence=2, withdrawn=["doc.raw"])
    assert ask(w.m)["hits"] == [] and tries(w.m) == [] and w.impact.is_live("plan.p") is False
    refused("input_withdrawn", w.m.admit, **submission(repair("exp.new", {"failed_attempts": ["attempt.a"]})))
    refused("unknown_attempt", w.m.admit, **submission(repair("exp.new", {"failed_attempts": ["attempt.none"]})))
    refused("supersedes_unknown_entry", w.m.admit, **submission(repair("exp.new", supersedes="exp.none")))


DOC = {
    "schema": "dsi.citation.v1", "kind": "document", "source_id": f"src_{'1' * 32}", "revision": "rev_1", "object_digest": "1" * 64,
    "text_digest": "2" * 64, "locator": {"start_char": 0, "end_char": 9},
}


def decided(citation: dict, **o) -> dict:
    body = {"statement": "Use code-unit order.", "rationale": "Locale order differs.", "rejected_options": [], "citations": [citation]}
    return {**repair("exp.decision", **o), "kind": "decision", "body": body}


def test_a_cited_source_is_a_parent_and_a_cited_evaluation_file_is_refused(world) -> None:
    w, git = world(), sample("citation")
    refused("memory_malformed", w.m.admit, **submission(decided(DOC, parents=[])))
    w.m.admit(**submission(decided(DOC)))
    look = lambda: len(w.m.lookup(kind="decision", as_of=NOW)["hits"])
    assert look() == 1 and git["kind"] == "git"
    refused("evaluation_material", w.m.admit, **submission({**decided({**git, "path": "tools/intel/bench/answers.json"}), "id": "exp.x"}))
    held = w.open(exclusion=exclusion_list(version="1", digests=[git["span_sha256"]]))
    refused("evaluation_material", held.admit, **submission({**decided(git), "id": "exp.x"}))
    w.state.update(sequence=2, withdrawn=[DOC["source_id"]])
    assert look() == 0


def test_an_exclusion_that_is_added_later_hides_stored_entries_and_attempts(world) -> None:
    w = world()
    w.m.record_attempt(attempt())
    w.m.admit(**submission(repair()))
    held = w.open(exclusion=exclusion_list(version="2", ids=["task.limiter"]))
    r = ask(held)
    assert (r["hits"], r["history"], r["withheld"]) == ([], [], 1) and tries(held) == []


def test_a_second_writer_cannot_replace_an_entry_between_check_and_write(world) -> None:
    race = []

    def revocations():
        if race:
            race.pop()()
        return {"sequence": 1, "withdrawn": []}

    w = world(revocations=revocations)
    other = w.open()
    race.append(lambda: other.admit(**submission(repair(body={"cause": {"id": "cause.other", "text": "Another cause."}}))))
    refused("experience_changed", w.m.admit, **submission(repair()))
    assert [h["body"]["cause"]["id"] for h in ask(w.open())["hits"]] == ["cause.other"]
    killed_writer(w.base / "verified" / "writer.lockdb")
    assert w.m.admit(**submission(repair("exp.after-kill")))["status"] == "admitted"


def test_an_attempt_counts_from_the_day_it_was_written_down(world) -> None:
    m = world(now=lambda: utc_ms("2026-06-01T00:00:00Z")).m
    m.record_attempt(attempt())
    assert tries(m) == [] and tries(m, "2026-06-02T00:00:00Z") == ["attempt.timeout"]


def test_a_replay_hides_the_answer_and_its_traces_and_refuses_a_task_it_cannot_check(world) -> None:
    m = world().m
    m.admit(**submission(repair("exp.old")))
    m.admit(**submission(repair("exp.answer", task_id="task.past", supersedes="exp.old"), at="2026-01-11T00:00:00Z"))
    m.admit(**submission(repair("exp.answer-2", supersedes="exp.answer"), at="2026-01-12T00:00:00Z"))
    m.withdraw(input="exp.answer", reason="x", at=LATER)
    r = ask(m, replay={"task_id": "task.past", "base_sha": hexa("z", 40)})
    assert (ids(r["hits"]), r["history"], r["withheld"]) == (["exp.old"], [], 0)
    refused("replay_task_malformed", ask, m, replay={"task_id": "task.past"})
    task = {"id": "a", "fingerprint": FP, "as_of": LATER, "repo": REPO, "true_cause": "c", "answer": {}}
    refused("replay_task_malformed", lambda: asyncio.run(replay_tasks(memory=m, tasks=[task])))


# Cases from the second independent review.
def test_an_attempt_cannot_take_the_name_of_a_record_and_a_plain_parent_id_reaches_an_entry(world) -> None:
    m = world().m
    for id in ("doc.input", "exp.clock"):
        refused("memory_malformed", m.record_attempt, attempt(id))
    refused("memory_malformed", m.admit, **submission(repair("doc.input")))
    m.admit(**submission(repair()))
    m.admit(**submission(repair("exp.child", parents=["exp.clock"])))
    m.withdraw(input="exp.clock", reason="wrong", at="2026-01-20T00:00:00Z")
    assert ask(m)["hits"] == []


def test_an_entry_that_was_withdrawn_before_it_existed_stays_out(world) -> None:
    w = world()
    w.m.withdraw(input="exp.clock", reason="wrong", at="2026-01-20T00:00:00Z")
    for m in (w.m, w.open()):
        refused("input_withdrawn", m.admit, **submission(repair()))
        assert ask(m)["hits"] == []


def test_a_replay_shows_nothing_that_was_derived_from_the_answer_at_any_distance(world) -> None:
    m, other = world().m, {"task_id": "task.other"}
    m.admit(**submission(repair("exp.answer")))
    m.record_attempt(attempt("attempt.leak", **other, parents=["memory:exp.answer"]))
    m.admit(**submission(repair("exp.by-attempt", {"failed_attempts": ["attempt.leak"]}, **other)))
    m.admit(**submission(repair("exp.by-id", **other, parents=["exp.answer"])))
    m.admit(**submission(repair("exp.free", **other)))
    replay = {"task_id": "task.limiter", "base_sha": hexa("elsewhere", 40)}
    assert ids(ask(m, replay=replay)["hits"]) == ["exp.free"] and m.attempts(fingerprint=FP, as_of=NOW, replay=replay) == []
    assert tries(m) == ["attempt.leak"]


def test_a_replay_follows_the_receipts_and_the_patch_of_the_answer(world) -> None:
    m, a, other = world().m, repair("exp.answer"), {"task_id": "task.other"}
    m.admit(**submission(a))
    first = ask(m)["hits"][0]["receipt_digests"][0]
    m.admit(**submission(repair("exp.by-receipt", **other, parents=[first])))
    m.admit(**submission(repair("exp.by-patch", **other, parents=[a["body"]["patch_digest"]])))
    m.record_attempt(attempt("attempt.same-patch", **other, patch_digest=a["body"]["patch_digest"]))
    replay = {"task_id": "task.limiter", "base_sha": hexa("elsewhere", 40)}
    assert ask(m, replay=replay)["hits"] == [] and m.attempts(fingerprint=FP, as_of=NOW, replay=replay) == []


def test_a_replay_hides_an_entry_that_carries_the_patch_of_the_answer(world) -> None:
    m, a = world().m, repair("exp.answer")
    m.admit(**submission(a))
    m.admit(**submission(repair("exp.copy", {"patch_digest": a["body"]["patch_digest"]}, task_id="task.other")))
    assert ask(m, replay={"task_id": "task.limiter", "base_sha": hexa("elsewhere", 40)})["hits"] == []


def test_with_an_authenticator_only_a_proven_decision_admits(world) -> None:
    calls = []

    def authenticate(envelope, context):
        calls.append(context["purpose"])
        if envelope.get("proof") != "ok":
            raise DsiError("refused", "signature_invalid")
        return envelope["decision"]

    async def promise():
        return x["decision"]

    signed, x = world(authenticate=authenticate), submission(repair())
    refused("signature_invalid", signed.m.admit, **x)
    refused("signature_invalid", signed.m.admit, **{**x, "decision": {"proof": "no", "decision": x["decision"]}})
    assert signed.m.admit(**{**x, "decision": {"proof": "ok", "decision": x["decision"]}})["status"] == "admitted"
    [h] = ask(signed.m)["hits"]
    assert (h["authenticated"], h["trust"]) == (True, "reviewed") and set(calls) == {"experience_admit"}
    w = world()
    w.m.admit(**x)
    [h] = ask(w.m)["hits"]
    assert (h["authenticated"], h["trust"]) == (False, "simulated")
    refused("authentication_required", world(simulated=False).m.admit, **x)
    refused("authentication_required", world(simulated="yes").m.admit, **x)
    refused("mixed_store", w.open(simulated=False, authenticate=lambda e, _: e).admit, **x)
    refused("mixed_store", signed.open(simulated=True, authenticate=None).admit, **submission(repair("exp.new")))
    pending = promise()
    for answer in (None, True, pending):
        refused("decision_not_authenticated", world(authenticate=lambda *_, a=answer: a).m.admit, **x)
    pending.close()
    refused("authenticator_malformed", world(authenticate="yes").m.admit, **x)


def test_withdrawing_anything_that_an_entry_states_about_its_origin_ends_it(world) -> None:
    x = repair()
    b = x["body"]
    commits = [name for k in ("pre_fix_sha", "post_fix_sha") for name in (b[k], f"{REPO}@{b[k]}")]
    for input in (b["patch_digest"], b["fixture_digest"], *commits, f"task:{x['task_id']}", b["fingerprint"]):
        w = world()
        w.m.admit(**submission(x))
        assert w.m.withdraw(input=input, reason="wrong", at="2026-01-11T00:00:00Z")["known"] is True, input
        assert ask(w.m)["hits"] == [] and ask(w.open(impact=create_impact_map()))["hits"] == [], input
        early = world().m
        early.withdraw(input=input, reason="wrong", at="2026-01-09T00:00:00Z")
        refused("input_withdrawn", early.admit, **submission(x))


def test_the_author_of_the_patch_cannot_verify_the_fixture(world) -> None:
    x = repair()
    before, after, fixture = receipts_for(x)
    assert after["author"]["id"] != fixture["verifier"]["id"]
    bad = {**fixture, "author": {**fixture["author"], "id": "actor.other"}, "verifier": {**fixture["verifier"], "id": after["author"]["id"]}}
    refused("not_independent", world().m.admit, **submission(x, receipts=[before, after, bad]))


def test_an_entry_that_was_written_down_in_june_is_not_known_in_february(world) -> None:
    m = world(now=lambda: utc_ms("2026-06-01T00:00:00Z")).m
    m.admit(**submission(repair()))
    assert (ask(m)["hits"], ask(m)["history"], m.entries(as_of=NOW)) == ([], [], [])
    assert len(ask(m, as_of="2026-06-02T00:00:00Z")["hits"]) == 1


def test_one_digest_or_commit_in_several_spellings_names_the_same_input(world) -> None:
    x = repair()
    b = x["body"]
    spellings = (
        b["patch_digest"].upper(), f"sha256:{b['patch_digest']}", f" {b['patch_digest']}\n", " doc.input ", b["pre_fix_sha"].upper(),
        f"{REPO}@{b['post_fix_sha'].upper()}",
    )
    for input in spellings:
        m = world().m
        m.admit(**submission(x))
        assert m.withdraw(input=input, reason="wrong", at="2026-01-11T00:00:00Z")["known"] is True, input
        assert ask(m)["hits"] == [], input
        listed = world()
        listed.m.admit(**submission(x))
        listed.state.update(sequence=2, withdrawn=[input])
        assert ask(listed.m)["hits"] == [], input


def test_a_time_that_is_none_is_refused(world) -> None:
    m = world().m
    for at in (None, "", "2026-02-30T00:00:00Z", "2026-01-01"):
        refused("as_of_required", ask, m, as_of=at)
        refused("as_of_required", m.entries, as_of=at)
        refused("as_of_required", m.attempts, fingerprint=FP, as_of=at)
