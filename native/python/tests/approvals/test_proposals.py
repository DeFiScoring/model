"""`inference.propose_patch`: one answer of a scripted model for another program, decided by the authority. No model runs here."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from approvals import test_sessions as offices

from dsi_intelligence.assistant.demo import DEMO_BACKEND
from dsi_intelligence.assistant.proposals import propose
from dsi_intelligence.assistant.service import METHODS
from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.telemetry.kill_switch import set_switch

ROLE = "typescript-cloudflare-engineer"
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["edits"], "properties": {"edits": {"type": "array", "maxItems": 3, "items": {"type": "string"}}}}
TEXT = '{"edits": ["Synthetic edit."]}'
NOTHING = {"ok": False, "text": None, "tool_proposals": [], "run": None, "tokens_in": None, "tokens_out": None}


def scripted(text: str = TEXT) -> Any:
    return create_scripted_provider(model={"id": "scripted", "context_tokens": 32768, "max_output_tokens": 2048}, respond=lambda _: text)


class Desk:
    def __init__(self, office: Any, home: Path) -> None:
        self.office, self.home, self.backend = office, home, home / "backend.json"
        (home / "attempts").mkdir(parents=True)
        self.backend.write_text(json.dumps(dict(DEMO_BACKEND)))
        set_switch(home / "attempts" / "inference.switch", "enabled")
        self.settings()

    def settings(self, mode: int = 0o600, **over: Any) -> None:
        file = self.home / "engineering.v1.json"
        file.write_text(json.dumps({"backend": str(self.backend), "authority": str(self.office.file()), "role": ROLE, **over}))
        file.chmod(mode)

    def question(self, **over: Any) -> dict[str, Any]:
        return {
            "purpose": "patch_proposal", "risk": "low", "classification": "public", "actor": "agent.writer", "task_id": "task.one.r0", "attempt": 1,
            "model_id": "scripted", "model_digest": "0" * 64, "allow_unqualified": True,
            "messages": [{"role": "system", "content": "Return JSON."}, {"role": "user", "content": "Synthetic."}], "schema": SCHEMA, "max_output_tokens": 200,
            "timeout_ms": 20_000, "temperature": 0, **over}

    def ask(self, provider: Any = None, **over: Any) -> tuple[dict[str, Any], int]:
        provider = provider or scripted()
        a = propose(self.question(**over), env={"DSI_HOME": str(self.home)}, provider=provider)
        assert self.office.token not in json.dumps(a)
        return a, len(provider.calls)

    def code(self, **over: Any) -> str:
        with pytest.raises(DsiError) as e:
            self.ask(**over)
        return e.value.code


@pytest.fixture(params=[pytest.param(offices.StandIn, id="stand-in"), offices.rust])
def desk(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    monkeypatch.setitem(offices.WHO, "role", ROLE)
    monkeypatch.setitem(offices.WHO, "purpose", "implement")
    (tmp_path / "office").mkdir()
    return Desk(request.param(tmp_path / "office"), tmp_path / "home")


def test_an_answer_belongs_to_the_request_the_output_and_the_model(desk: Desk) -> None:
    a, calls = desk.ask()
    assert calls == 1 and set(a) == {"ok", "error", *NOTHING}
    assert (a["ok"], a["error"], a["text"], a["tool_proposals"]) == (True, None, TEXT, [])
    assert a["run"] == {
        "request_digest": digest(desk.question()), "output_digest": sha256(TEXT), "model_id": "scripted", "model_digest": "0" * 64, "synthetic": True}
    assert a["tokens_in"] > 0 and a["tokens_out"] > 0


def test_the_authority_decides_about_each_request(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    assert desk.ask(classification="restricted") == ({**NOTHING, "error": {"code": "policy_denied"}}, 0)
    assert capsys.readouterr().err == "authority: data_class_exceeds_clearance\n"
    desk.settings(role="repository-analyst")
    assert desk.ask() == ({**NOTHING, "error": {"code": "policy_denied"}}, 0)
    assert capsys.readouterr().err == "authority: session_missing_for_role\n"
    desk.settings()
    desk.office.halt()
    assert desk.ask() == ({**NOTHING, "error": {"code": "policy_denied"}}, 0)


def test_a_failed_run_is_an_answer_with_its_code(desk: Desk) -> None:
    for text, over, code in (
        ("no json", {}, "malformed_output"), ('{"edits": 1}', {}, "schema_mismatch"), ('{"edits": ["' + "long " * 100 + '"]}', {"max_output_tokens": 70}, "truncated"),
        (TEXT, {"messages": [{"role": "tool", "content": "x"}]}, "unsupported_role"),
    ):
        assert desk.ask(scripted(text), **over)[0] == {**NOTHING, "error": {"code": code}}, code
    for over in ({"model_id": "other"}, {"model_digest": "1" * 64}):
        assert desk.ask(**over) == ({**NOTHING, "error": {"code": "backend_identity_mismatch"}}, 0)
    set_switch(desk.home / "attempts" / "inference.switch", "stopped")
    assert desk.ask() == ({**NOTHING, "error": {"code": "halted"}}, 0)


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    monkeypatch.setitem(offices.WHO, "role", ROLE)
    (tmp_path / "office").mkdir()
    return Desk(offices.StandIn(tmp_path / "office"), tmp_path / "home")


def test_a_message_alone_starts_no_model(stand_in: Desk) -> None:
    file = stand_in.home / "engineering.v1.json"
    for mode in (0o644, 0o620):
        stand_in.settings(mode=mode)
        assert stand_in.code() == "authority_file_not_private"
    for over in ({"role": 1}, {"more": "x"}, {"backend": "backend.json"}, {"authority": "authority.json"}):
        stand_in.settings(**over)
        assert stand_in.code() == "bad_engineering_file", over
    stand_in.settings()
    stand_in.backend.write_text(json.dumps({**DEMO_BACKEND, "allow_unqualified": False}))
    assert stand_in.code() == "no_model_is_qualified"
    file.unlink()
    assert stand_in.code() == "model_not_configured"


def test_only_the_exact_question_is_taken(stand_in: Desk) -> None:
    for over in (
        {"purpose": "answer"}, {"risk": "high"}, {"allow_unqualified": False}, {"attempt": 0}, {"attempt": True}, {"model_digest": "x"}, {"schema": None},
        {"max_output_tokens": 0}, {"timeout_ms": 600_001}, {"temperature": 1}, {"messages": []}, {"messages": ["x"]}, {"messages": [{"role": "user", "content": 1}]},
        {"messages": [{"role": "user", "content": "x", "tool": "y"}]}, {"backend": "/etc/other.json"}, {"actor": ""},
    ):
        assert stand_in.code(**over) == "invalid_question", over


def test_the_process_offers_it_and_refuses_without_the_file_of_the_operator(stand_in: Desk) -> None:
    from dsi_intelligence.core.wire import call

    assert "inference.propose_patch" in METHODS
    (stand_in.home / "engineering.v1.json").unlink()
    env = {"DSI_HOME": str(stand_in.home), "PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
    with pytest.raises(DsiError, match="model_not_configured"):
        call([sys.executable, "-m", "dsi_intelligence", "serve"], env=env, cwd="/", command="inference.propose_patch", value=stand_in.question(), deadline_ms=60_000)
