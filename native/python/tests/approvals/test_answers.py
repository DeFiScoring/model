"""Only one exact answer counts as a yes. Everything else is a refusal, and no effect runs."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import BIN, CONTEXT, StandIn

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.approvals.operation import run
from dsi_intelligence.approvals.service import AuthorityService, connect
from dsi_intelligence.core.errors import DsiError

REQUEST = request_of("knowledge_admit", "knowledge", CONTEXT, "subject", ["model-writer"])


def changed(command: str, change: Any, tmp_path: Path) -> tuple[AuthorityService, Any]:
    w = StandIn(tmp_path)

    def ask(c: str, v: Any) -> Any:
        out = w.ask(c, v)
        return change(out) if c == f"operation.{command}" else out

    return AuthorityService(ask), w.approve(REQUEST)


@pytest.mark.parametrize(
    "change",
    [
        lambda o: None, lambda o: [], lambda o: {}, lambda o: {**o, "state": True}, lambda o: {**o, "extra": 1},
        lambda o: {"state": "started"}, lambda o: {k: v for k, v in o.items() if k != "accepted"}, lambda o: {**o, "ticket": {}},
        lambda o: {**o, "accepted": {**o["accepted"], "decision": {**o["accepted"]["decision"], "outcome": "deny"}}},
        lambda o: {**o, "accepted": {**o["accepted"], "decision": {**o["accepted"]["decision"], "subject": {"kind": "evidence", "digest": "0" * 64}}}},
        lambda o: {**o, "accepted": {**o["accepted"], "reviewer": "owner-2"}}, lambda o: {"state": "already_done", "op_key": "x", "result_digest": None},
        lambda o: {"state": ["started"]},
    ],
)
def test_an_odd_start_is_refused(change: Any, tmp_path: Path) -> None:
    service, e = changed("begin", change, tmp_path)
    assert run(service, REQUEST, e, perform=pytest.fail, probe=pytest.fail) == {"status": "refused", "code": "authority_answer_malformed"}


@pytest.mark.parametrize("command", ["confirm", "check"])
@pytest.mark.parametrize("answer", [None, {}, True, {"active": False}, {"active": 1}, {"confirmed": 1}, {"active": True, "confirmed": True}])
def test_an_odd_yes_is_a_no(command: str, answer: Any, tmp_path: Path) -> None:
    service, e = changed(command, lambda _: answer, tmp_path)
    effects: list[int] = []

    def perform(visit: Any) -> None:
        visit.authenticate(e, "subject")
        effects.append(1)

    out = run(service, REQUEST, e, perform=perform, probe=lambda _: "done" if effects else "not_done")
    assert (out["status"], out["code"], effects) == ("not_done", "authority_answer_malformed", [])


def test_standing_is_only_none_for_the_exact_yes(tmp_path: Path) -> None:
    for answer in (None, {}, {"standing": 1}, {"standing": False}, {"standing": True, "x": 1}):
        assert AuthorityService(lambda *_, a=answer: a).standing(REQUEST) == "authority_answer_malformed"
    assert AuthorityService(lambda *_: {"standing": True}).standing(REQUEST) is None


def test_odd_outcomes_are_refused() -> None:
    for answer in (None, {}, {"state": "started"}, {"state": None}, {"state": "fine"}):
        with pytest.raises(DsiError, match="authority_answer_malformed"):
            AuthorityService(lambda *_, a=answer: a).finish({}, "done")
    for answer in ({"state": None, "wait": False}, {"state": "done", "wait": True}, {"state": "done", "wait": 0}):
        with pytest.raises(DsiError, match="authority_answer_malformed"):
            AuthorityService(lambda *_, a=answer: a).reconcile("k", "done", by="host-1")
    for answer in ({"op_key": "0" * 64, "state": "done", "attempt": None}, {"op_key": "0" * 64, "state": "fine", "attempt": 1}, {}):
        with pytest.raises(DsiError, match="authority_answer_malformed"):
            AuthorityService(lambda *_, a=answer: a).outcome(REQUEST)


def _program(tmp_path: Path, body: str) -> Path:
    file = tmp_path / "authority"
    file.write_text(f"#!{sys.executable}\nimport sys, time\n{body}\n")
    file.chmod(0o755)
    return file


@pytest.mark.parametrize(
    ("body", "code"),
    [("time.sleep(30)", "deadline_exceeded"), ("sys.exit(3)", "peer_gave_no_answer"), ("print('yes')", None), (None, "peer_not_started")],
)
def test_a_program_that_is_missing_silent_or_late_permits_nothing(body: str | None, code: str | None, tmp_path: Path) -> None:
    program = _program(tmp_path, body) if body else tmp_path / "missing"
    places = {k: tmp_path / k for k in ("state", "anchor", "policy", "tools")}
    service = connect(program=program, **places, deadline_ms=1000)
    out = run(service, REQUEST, {}, perform=pytest.fail, probe=pytest.fail)
    assert out["status"] == "refused" and (code is None or out["code"] == code)
    assert service.standing(REQUEST) is not None


def test_relative_paths_are_refused(tmp_path: Path) -> None:
    good = {k: tmp_path / k for k in ("program", "state", "anchor", "policy", "tools")}
    for name in good:
        with pytest.raises(DsiError, match="authority_path_not_absolute"):
            connect(**{**good, name: "here"})


@pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority")
def test_the_real_program_without_a_store_permits_nothing(tmp_path: Path) -> None:
    assert BIN
    service = connect(program=BIN, **{k: tmp_path / k for k in ("state", "anchor", "policy", "tools")})
    assert run(service, REQUEST, {}, perform=pytest.fail, probe=pytest.fail)["status"] == "refused"
    assert service.standing(REQUEST) is not None and list(tmp_path.iterdir()) == []
