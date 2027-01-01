"""The bounded maintenance run, and the memory interface that it and the planner read."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from copy import deepcopy

import pytest
from memory.memory_support import REPO
from research.maintenance_support import AT, LATER, tree
from research.research_support import refused

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.journal import Journal
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.memory.access import open_access
from dsi_intelligence.research.maintenance import check_scope, run_maintenance

DAYS = [f"2026-01-{d}T00:00:00Z" for d in (21, 22, 23)]


def test_repeating_a_complete_run_rechecks_plan_standing(tmp_path) -> None:
    journal = Journal(dir=tmp_path / "run", watermark=tmp_path / "marks" / "run.json")
    stale = False

    def plans(**_):
        return {"status": "done", "stale": ["plan.test"] if stale else []}

    def run():
        return asyncio.run(run_maintenance(
            scope={"id": "scope.test"}, input_digests={}, steps=[("plans", plans)], at=AT, journal=journal,
            dir=tmp_path / "run", recheck_plans=True,
        ))

    first = run()
    assert first["steps"][0]["stale"] == []
    stale = True
    updated = run()
    assert updated["steps"][0]["stale"] == ["plan.test"]
    assert updated["run"] == first["run"] and updated["digest"] != first["digest"] and not updated["repeated"]
    assert run()["repeated"] is True


def queued(r) -> int:
    return sum(s.get("queue", {}).get("added", 0) for s in r.r["steps"])


def test_a_scope_names_every_input_and_an_unknown_missing_or_unbounded_one_is_refused(worlds) -> None:
    s = worlds().scope()
    assert check_scope(s) is s
    for bad in (
        {"extra": 1}, {"inputs": {"url": "x"}}, {"inputs": {"before": "a"}}, {"limits": {"max_gaps": 0, "max_input_bytes": 1}}, {"limits": {"max_gaps": 1}},
        {"inputs": {}, "history": None}, {"history": {"clone": "x"}}, {"limits": {"max_gaps": True, "max_input_bytes": 1}}, {"id": None}, {"id": "scope.a\n"},
    ):
        refused("scope_malformed", check_scope, {**s, **bad})


def test_a_dry_run_reports_the_same_work_and_leaves_no_trace_on_the_disk(worlds) -> None:
    w = worlds()
    w.admit()
    w.undo()
    before, dry = tree(w.home), w.run(dry=True)
    assert tree(w.home) == before and dry.r["mode"] == "dry_run" and dry.step("history")["reverted"] == ["exp.limiter"]
    real = w.run()
    assert real.code == 0 and real.step("history")["reverted"] == ["exp.limiter"]
    for n in ("sources", "reliability", "withdrawals"):
        assert real.step(n)["gaps"] == dry.step(n)["gaps"] and real.step(n)["queue"]["added"] > 0, n
    assert real.step("plans")["stale"] == [{"plan_id": "plan.one", "status": "stale", "reasons": [{"id": "exp.limiter", "status": "reverted"}]}]
    empty = worlds()
    empty.run(dry=True)
    assert tree(empty.home) is None, "not even an empty store"


def test_the_same_run_is_done_once_and_the_next_run_adds_only_what_is_new_and_reads_only_new_commits(worlds) -> None:
    w = worlds()
    w.admit()
    first, saved = w.run(), tree(w.home)
    again = w.run()
    assert again.r["repeated"] is True and {**again.r, "repeated": False} == first.r and tree(w.home) == saved
    following = w.run(at=LATER)
    for n in ("sources", "withdrawals"):
        assert following.step(n)["queue"]["added"] + following.step(n)["queue"]["updated"] == 0, n
    assert first.step("history")["since"] is None and following.step("history")["since"] == first.step("history")["head"]
    w.admit(id="exp.second")
    assert w.run(at=DAYS[0]).step("history")["since"] is None, "a new entry can rest on an old revert"


def test_a_stopped_run_goes_on_after_its_last_finished_step(worlds) -> None:
    w, ran, stop = worlds(), [], CancelToken()
    dir = w.home / "m"
    journal, scope = Journal(dir=dir, watermark=w.home / "watermarks" / "m.json"), w.scope()

    def step(name, then=lambda: None):
        def work(**_):
            ran.append(name)
            then()
            return {"status": "done"}

        return name, work

    def go(*steps, at=AT, journal=journal, signal=None):
        return asyncio.run(run_maintenance(scope=scope, input_digests={}, steps=steps, at=at, journal=journal, dir=dir, signal=signal))

    first = go(step("one", stop.cancel), step("two"), signal=stop)
    assert first["status"] == "interrupted" and [s["name"] for s in first["steps"]] == ["one"]
    second = go(step("one"), step("two"))
    assert second["status"] == "complete" and ran == ["one", "two"] and second["run"] == first["run"]

    class Dying:
        """The process ends after the work and before the note about it."""

        entries = staticmethod(journal.entries)

        def append(self, event, *guard):
            if event["type"] == "step":
                raise TypeError("killed")
            return journal.append(event, *guard)

    with pytest.raises(TypeError):
        go(step("cut"), at=LATER, journal=Dying())
    assert go(step("cut"), at=LATER)["status"] == "complete" and ran.count("cut") == 2, "the step runs again"
    stopped = CancelToken()
    stopped.cancel()
    c = w.run(signal=stopped)
    assert c.code != 0 and c.r["status"] == "interrupted"


def test_a_step_that_fails_is_named_the_others_go_on_and_it_is_tried_again(worlds) -> None:
    w = worlds()
    w.admit()
    small = w.scope(limits={"max_gaps": 5, "max_input_bytes": 1_000_000})
    r = w.run(small)
    assert r.code != 0 and r.r["status"] == "incomplete" and (r.step("sources")["status"], r.step("sources")["code"]) == ("failed", "too_many_gaps")
    assert r.step("history")["status"] == "done" and w.run(small).r["repeated"] is False
    listed = w.scope()
    w.put("withdrawn", ["s-swap"])
    assert w.run(listed, at=LATER).step("history")["code"] == "revocation_state_missing"
    refused("input_too_large", w.run, w.scope(limits={"max_gaps": 5, "max_input_bytes": 10}))
    refused("input_unreadable", w.run, {**w.scope(), "inputs": {"plans": "none.json"}})


def test_nothing_is_admitted_or_released_and_a_receipt_holds_no_text_of_a_source(worlds) -> None:
    w = worlds()
    s = w.scope()
    (w.home / "research" / "objects").mkdir(parents=True)
    s["inputs"]["release"] = w.put("release", {"purpose": "engineering", "audience": "programme"})
    r = w.run(s)
    assert r.step("release")["status"] == "done" and r.step("release")["propose_withdrawal"] == [] and r.step("history")["reason"] == "no_memory"
    assert not any((w.home / d).exists() for d in ("research/admissions", "research/releases", "verified", "authority"))
    assert "Example Swap" not in json.dumps(r.r) and "Lend Pool" not in json.dumps(r.r)


def planner(memory, paths, **question):
    """What the planner asks and keeps: current and signed entries about its files. The planner itself is not part of this package."""
    hits = memory.lookup(**question, environment=None)["hits"]
    return [h["id"] for h in hits if h["authenticated"] is True and h["trust"] == "reviewed" and h["status"] == "current" and set(h["scope"]) & set(paths)]


def test_advice_is_current_and_authenticated_and_history_never_shows_the_repair(worlds) -> None:
    w, paths = worlds(), ["src/limiter.mjs"]
    q = {"repo": REPO, "as_of": AT}
    w.admit(w.signed())
    a = open_access(w.signed())
    x = a.advice(**q, paths=paths)
    assert (x["status"], [h["id"] for h in x["advice"]]) == ("ok", ["exp.limiter"]) and planner(a, paths, **q) == ["exp.limiter"]
    assert a.advice(**q, paths=["docs/x.md"])["status"] == "none"
    assert a.advice(**q, paths=paths, environment={"runtime": "node 24"})["not_advice"]["other_environment"] == ["exp.limiter"]
    assert sorted(n for n in dir(a) if not n.startswith("_")) == ["advice", "check_plan", "interface", "lookup"]
    plan = lambda id="exp.limiter": a.check_plan(plan_id="plan.one", memory_ids=[id], as_of=AT)
    assert plan()["status"] == "current" and plan("exp.none")["reasons"] == [{"id": "exp.none", "status": "unknown"}]
    w.signed().revert(id="exp.limiter", reverted_by="a" * 40, reason="Reverted.", at="2026-01-12T00:00:00Z")
    y = a.advice(**q, paths=paths)
    assert y["status"] == "none" and "patch_digest" not in json.dumps(y) and plan()["status"] == "stale"
    assert [(h["id"], h["status"], h["cause"]["id"]) for h in y["not_advice"]["history"]] == [("exp.limiter", "reverted", "cause.clock")]


def test_a_withdrawn_incident_report_ends_the_advice_and_every_plan_on_it_and_an_unsigned_entry_is_none(worlds) -> None:
    w, q = worlds(), {"repo": REPO, "as_of": AT}
    w.admit()
    u = open_access(w.open())
    status = lambda a=u: a.check_plan(plan_id="p", memory_ids=["exp.limiter"], as_of=AT)["reasons"][0]["status"]
    assert status() == "not_authenticated"
    assert u.advice(**q)["status"] == "none" and u.advice(**q)["not_advice"]["not_authenticated"] == ["exp.limiter"]
    w.state.update(sequence=2, withdrawn=["doc.incident"])
    assert u.advice(**q)["not_advice"]["withheld"] == 1 and status() == "withdrawn"
    w.state.update(withdrawn=[])
    assert status(open_access(w.open(exclusion=exclusion_list(version="x", ids=["task.limiter"])))) == "withheld"
    refused("bad_memory", open_access, {})


def test_a_corrected_scope_a_commit_that_was_unknown_and_a_late_entry_make_the_history_step_read_everything(worlds) -> None:
    w = worlds()
    w.admit()
    w.undo()
    s = w.scope()
    history = lambda scope, at: w.run(scope, at=at).step("history")
    assert history({**s, "history": {**s["history"], "repo": "example/synthetc"}}, AT)["reverted"] == []
    r = history(s, LATER)
    assert r["since"] is None and r["reverted"] == ["exp.limiter"]
    following = history(s, DAYS[0])
    assert following["since"] is not None and (following["reverted"], following["all_reverted"]) == ([], ["exp.limiter"])
    w.undo("9" * 40, {"x.md": "x"})
    assert len(history(s, DAYS[1])["unresolved"]) == 1
    assert history(s, DAYS[2])["since"] is None, "an unknown commit is looked up again"


def test_a_malformed_input_fails_its_own_step_only_and_a_dry_run_opens_no_store(worlds) -> None:
    w = worlds()
    w.admit()
    w.undo()
    s = w.scope()
    w.put("reliability", {"records": 5})
    r = w.run(s)
    assert r.r["status"] == "incomplete" and r.step("reliability")["status"] == "failed" and r.step("history")["reverted"] == ["exp.limiter"]
    e = worlds()
    x = e.scope()
    (e.home / "research").mkdir(parents=True)
    x["inputs"]["release"] = e.put("release", {"purpose": "engineering", "audience": "programme"})
    before, dry = tree(e.home), e.run(x, dry=True)
    assert tree(e.home) == before and dry.step("release")["status"] == e.run(x).step("release")["status"]


def test_a_dry_run_names_the_same_dependents_and_a_correction_of_the_reverted_entry_is_none(worlds) -> None:
    w = worlds()
    w.admit()
    w.admit(**{**deepcopy(w.draft), "id": "exp.fix", "parents": ["exp.limiter"], "supersedes": "exp.limiter"})
    w.undo()
    dry, real = w.run(dry=True).step("history"), w.run().step("history")
    assert (dry["reverted"], dry["dependents"]) == (real["reverted"], real["dependents"])


def test_the_rollback_example_of_the_guide_empties_the_queue_and_a_run_with_a_new_time_fills_it_again(worlds) -> None:
    w = worlds()
    assert queued(w.run()) > 0
    (w.home / "research/queue").rename(w.home / "research/queue.old")
    (w.home / "watermarks/research-queue.json").rename(w.home / "watermarks/research-queue.old.json")
    assert w.run().r["repeated"] is True, "the old time gives only the stored receipt"
    assert queued(w.run(at=LATER)) == queued(worlds().run(at=LATER)), "as many as in a new store"


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_a_signal_stops_the_process_between_two_steps_and_the_run_goes_on_later(worlds, number) -> None:
    w = worlds()
    file, cut = w.files / w.put("scope", w.scope()), w.home.parent / "cut"
    # The first step waits, so the signal arrives while it works.
    slow = (
        "import sys, time, pathlib\nfrom dsi_intelligence.research import maintenance\nfrom dsi_intelligence.entrypoints.cli import main\n"
        "real = maintenance.diff_snapshots\ndef wait(*a, **k):\n pathlib.Path(sys.argv[1]).touch()\n time.sleep(1)\n return real(*a, **k)\n"
        "maintenance.diff_snapshots = wait\nsys.exit(main(sys.argv[2:]))"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", slow, str(cut), "research", "maintain", str(file), "--at", AT], env={**os.environ, "DSI_HOME": str(w.home)}, stdout=subprocess.PIPE,
    )
    while not cut.exists():
        assert p.poll() is None
        time.sleep(0.01)
    p.send_signal(number)
    out, _ = p.communicate(timeout=30)
    r = json.loads(out)
    assert p.returncode == 1 and r["status"] == "interrupted" and [s["name"] for s in r["steps"]] == ["sources"]
    done = w.run(json.loads(file.read_text()))
    assert done.r["status"] == "complete" and done.r["run"] == r["run"] and done.r["steps"][0] == r["steps"][0]
