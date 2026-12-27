"""One effect for one signed decision, and what is recorded when something goes wrong."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from approvals.approval_support import CONTEXT, World, decision_in

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.approvals.operation import run
from dsi_intelligence.approvals.service import AuthorityService
from dsi_intelligence.core.errors import DsiError

SUBJECT = {"text": "Synthetic subject."}


def request(subject: Any = SUBJECT, **over: Any) -> dict[str, Any]:
    return request_of("knowledge_admit", "knowledge", {**CONTEXT, **over}, subject, ["model-writer"])


class Target:
    """A simulated store that counts what reaches it."""

    def __init__(self, envelope: Any, *, asks: bool = True, breaks: str | None = None) -> None:
        self.effects, self.envelope, self.asks, self.breaks, self.before = 0, envelope, asks, breaks, lambda: None

    def perform(self, visit: Any) -> dict[str, int]:
        self.before()
        if self.asks:
            visit.authenticate(self.envelope, SUBJECT)
        if self.breaks == "before":
            raise RuntimeError("synthetic secret=hunter2")
        self.effects += 1
        if self.breaks == "after":
            raise RuntimeError("synthetic secret=hunter2")
        return {"n": self.effects}

    def probe(self, _: Any) -> str:
        if self.breaks == "after" and self.effects > 1:
            raise RuntimeError
        return "done" if self.effects else "not_done"


def go(w: World, envelope: Any, target: Target, r: dict[str, Any] | None = None, service: AuthorityService | None = None) -> dict[str, Any]:
    return run(service or w.service, r or request(), envelope, perform=target.perform, probe=target.probe)


def test_a_signed_decision_lets_one_effect_run_once(world: World) -> None:
    e = world.approve(request())
    t = Target(e)
    out = go(world, e, t)
    assert (out["status"], out["code"], out["result"], out["assurance"], t.effects) == ("done", None, {"n": 1}, "human-approval", 1)
    assert go(world, e, t)["status"] == "already_done" and t.effects == 1
    # Another approval of the same effect does not run it again either.
    assert go(world, world.approve(request()), t)["status"] == "already_done" and t.effects == 1
    assert world.service.outcome(request()) == {"op_key": out["op_key"], "state": "done", "attempt": 1}
    assert world.service.standing(request()) is None


@pytest.mark.parametrize(
    ("made_for", "asked_for", "code"),
    [
        ({"subject": "other"}, {}, "input_changed"), ({"task_id": "task.two"}, {}, "wrong_task"), ({"revision": "b" * 40}, {}, "revision_changed"),
        ({"repo": "synthetic-owner/other"}, {}, "wrong_repository"),
    ],
)
def test_a_decision_for_something_else_starts_nothing(world: World, made_for: Any, asked_for: Any, code: str) -> None:
    e = world.approve(request(**made_for))
    t = Target(e)
    assert go(world, e, t, request(**asked_for)) == {"status": "refused", "code": code}
    assert t.effects == 0 and world.service.outcome(request())["state"] is None


def test_no_signature_a_foreign_signature_and_an_author_who_approves_are_refused(world: World, worlds: Any) -> None:
    r, t = request(), Target(None)
    assert go(world, None, t)["code"] == "decision_required"
    stranger = worlds()
    assert go(world, world.approve(r, key=stranger.key), t)["code"] == "signature_invalid"
    mine = {**r, "authors": ["owner-1"]}
    assert go(world, world.approve(mine), t, mine)["code"] == "reviewer_is_author"
    assert t.effects == 0


def test_a_stop_and_a_withdrawn_reviewer_refuse_before_and_during_the_operation(worlds: Any) -> None:
    for act, code in ((lambda w: w.halt(), "halted"), (lambda w: w.revoke("actor", "owner-1"), "reviewer_withdrawn")):
        w = worlds()
        e = w.approve(request())
        t = Target(e)
        t.before = lambda act=act, w=w: act(w)
        # It started, and the authority says no when the service asks right before the write.
        out = go(w, e, t)
        assert (out["status"], out["code"], t.effects) == ("not_done", code, 0)
        later = request(task_id="task.two")
        assert go(w, w.approve(later), t, later)["status"] == "refused" and t.effects == 0


def test_a_withdrawal_ends_the_standing_of_a_recorded_decision(worlds: Any) -> None:
    for kind, name, why in (("actor", lambda e: "owner-1", "reviewer_withdrawn"), ("approval", lambda e: decision_in(e)["id"], "decision_revoked")):
        w = worlds()
        e = w.approve(request())
        assert go(w, e, Target(e))["status"] == "done" and w.service.standing(request()) is None
        w.revoke(kind, name(e))
        assert w.service.standing(request()) == why
        assert w.service.outcome(request())["state"] == "done", "the record stays as history"


def test_a_failure_is_recorded_as_what_the_store_says_and_never_repeats_the_message(worlds: Any) -> None:
    for breaks, status, effects in (("before", "not_done", 0), ("after", "done", 1)):
        w = worlds()
        e = w.approve(request())
        t = Target(e, breaks=breaks)
        out = go(w, e, t)
        assert (out["status"], out["code"], t.effects) == (status, "effect_failed", effects) and "hunter2" not in str(out)
        assert w.service.outcome(request())["state"] == status


def test_after_not_done_a_new_decision_is_needed(world: World) -> None:
    e = world.approve(request())
    assert go(world, e, Target(e, breaks="before"))["status"] == "not_done"
    assert go(world, e, Target(e))["code"] == "decision_used"
    fresh = world.approve(request())
    assert go(world, fresh, Target(fresh))["status"] == "done"
    assert world.service.outcome(request())["attempt"] == 2


def test_an_unclear_outcome_stays_unknown_and_blocks_a_second_try(world: World) -> None:
    e = world.approve(request())
    t = Target(e, breaks="after")
    t.effects = 1
    assert go(world, e, t)["status"] == "unknown"
    assert go(world, world.approve(request()), Target(e))["status"] == "unknown"
    assert world.service.standing(request()) == "not_recorded"


def test_a_service_that_never_asked_who_decided_is_not_recorded_as_signed(world: World) -> None:
    e = world.approve(request())
    t = Target(e, asks=False)
    out = go(world, e, t)
    assert (out["status"], out["code"], t.effects) == ("unknown", "authentication_missing", 1)
    assert world.service.standing(request()) == "not_recorded"


def test_the_decision_is_given_only_for_this_envelope_and_this_subject(world: World) -> None:
    e = world.approve(request())
    seen: list[str] = []

    def perform(visit: Any) -> None:
        for envelope, subject in ((world.approve(request()), SUBJECT), (e, {"text": "Other."})):
            try:
                visit.authenticate(envelope, subject)
            except DsiError as x:
                seen.append(x.code)

    out = run(world.service, request(), e, perform=perform, probe=lambda _: "not_done")
    assert (seen, out["code"]) == (["envelope_not_authorized"] * 2, "authentication_missing")


def test_a_crashed_operation_waits_for_its_deadline_and_is_then_settled(worlds: Any) -> None:
    w = worlds(max_run_ms=1500)
    begun = w.service.begin(request(), w.approve(request()))
    key = begun["ticket"]["op_key"]
    assert go(w, w.approve(request()), Target(None))["status"] == "in_progress"
    assert w.service.reconcile(key, "not_done", by="host-1") is None
    time.sleep(1.6)
    with pytest.raises(DsiError, match="operation_deadline"):
        w.service.check(begun["ticket"])
    assert w.service.reconcile(key, "not_done", by="host-1") == "not_done"
    with pytest.raises(DsiError, match="operation_not_started"):
        w.service.confirm(begun["ticket"])


def test_an_outcome_that_could_not_be_recorded_is_unknown(world: World) -> None:
    def ask(command: str, value: Any) -> Any:
        if command == "operation.finish":
            raise DsiError("unavailable", "deadline_exceeded")
        return world.service._ask(command, value)

    e = world.approve(request())
    out = go(world, e, Target(e), service=AuthorityService(ask))
    assert (out["status"], out["code"]) == ("unknown", "outcome_not_recorded") and "result" not in out
    assert world.service.standing(request()) == "not_recorded"


def test_of_many_callers_at_once_only_one_runs_the_effect(world: World) -> None:
    envelopes = [world.approve(request()) for _ in range(3)] * 2
    targets = [Target(e) for e in envelopes]
    with ThreadPoolExecutor(len(targets)) as pool:
        outs = list(pool.map(lambda t: go(world, t.envelope, t), targets))
    assert sum(t.effects for t in targets) == 1 == sum("result" in o for o in outs)
    assert {o["status"] for o in outs} <= {"done", "already_done", "in_progress"}


def test_a_stop_right_after_the_start_keeps_the_service_from_being_called(world: World) -> None:
    def ask(command: str, value: Any) -> Any:
        out = world.service._ask(command, value)
        if command == "operation.begin":
            world.halt()
        return out

    e = world.approve(request())
    out = run(AuthorityService(ask), request(), e, perform=pytest.fail, probe=pytest.fail)
    assert (out["status"], out["code"]) == ("not_done", "halted")
