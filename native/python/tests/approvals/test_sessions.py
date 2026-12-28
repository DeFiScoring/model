"""`ask --authority`: the authority decides whether a local model may read internal research. The model is a script."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from approvals.approval_support import BIN, now_ms, person
from assistant.test_assistant_release import NOTE, PRODUCT, QUESTION, Released
from conftest import Repo
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dsi_intelligence.approvals import worker
from dsi_intelligence.approvals.worker import open_sessions, pin_of
from dsi_intelligence.assistant.backend import create_backend
from dsi_intelligence.assistant.command import run
from dsi_intelligence.assistant.demo import DEMO_BACKEND
from dsi_intelligence.core.canonical import canonical, digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.core.wire import call
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.telemetry import command as inference
from dsi_intelligence.telemetry.kill_switch import set_switch

SESSION = "application/vnd.dsi.session-request.v1+json"
WHO = {"actor": "analyst", "role": "repository-analyst", "purpose": "answer", "task_id": "task.read"}


def scripted(latency_ms: float = 0) -> Any:
    claim = {"text": NOTE, "quote": NOTE, "evidence": ["E1", "E2"]}
    said = json.dumps({"claims": [claim], "uncertainty": [], "missing": []})
    return create_scripted_provider(
        model={"id": "scripted", "context_tokens": 32768, "max_output_tokens": 2048}, respond=lambda _: said, latency_ms=latency_ms)


class Office:
    """An authority with one analyst whose session is open."""

    def __init__(self, root: Path) -> None:
        self.root, self.places = root, {"state": root / "authority", "anchor": root / "anchor", "policy": root / "policy.json", "tools": root / "tools.json"}
        self.pin()

    def pin(self, tools: Any = None) -> None:
        backend = create_backend(DEMO_BACKEND, provider=scripted())
        assert backend is not None
        self.places["tools"].write_text(json.dumps(pin_of(backend.tool) if tools is None else tools))
        backend.close()

    def file(self, *, mode: int = 0o600, **over: Any) -> Path:
        file = self.root / "authority.json"
        file.unlink(missing_ok=True)
        given = {"program": self.program, **self.places, "sessions": [{**WHO, "session": self.token}], **over}
        file.write_text(json.dumps(given, default=str))
        file.chmod(mode)
        return file


class StandIn(Office):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.token, self.program = "5" * 64, root / "dsi-authority"
        self.program.write_text(f"#!/bin/sh\nexec {sys.executable} {Path(__file__).with_name('worker_stand_in.py')} \"$@\"\n")
        self.program.chmod(0o700)
        self.places["state"].mkdir()
        (self.places["state"] / "sessions.json").write_text(json.dumps({self.token: [WHO[k] for k in ("actor", "role", "purpose", "task_id")]}))

    def halt(self) -> None:
        (self.places["state"] / "halted").touch()


class Rust(Office):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        assert BIN
        self.program, key, t = Path(BIN).absolute(), Ed25519PrivateKey.generate(), now_ms()
        public = base64.urlsafe_b64encode(key.public_key().public_bytes_raw()).rstrip(b"=").decode()
        entry = {"keyid": "key-analyst", "public_key": public, "not_before": iso(t - 3_600_000), "not_after": iso(t + 3_600_000), "status": "active"}
        self.places["policy"].write_text(json.dumps({
            "schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test",
            "principals": {"owner-1": person("owner-1", "human", "human-owner"), "analyst": person("model-a", "model", WHO["role"])},
            "issuers": {"issuer-analyst": {"principals": ["analyst"], "audiences": ["knowledge"], "keys": [entry]}},
            "operations": {"knowledge_admit": {"reviewer_roles": ["human-owner"], "purposes": ["delivery"], "max_age_ms": 3_600_000, "max_run_ms": 60_000}},
        }))
        self._do("init", "state", "anchor", "policy")
        wish = {
            "schema": "dsi.session-request.v1", **WHO, "ttl_ms": 600_000, "nonce": digest(str(root)), "issued_at": iso(t), "authority_epoch": self._ask("status", {})["epoch"],
        }
        body = canonical(wish).encode()
        sig = key.sign(b"DSSEv1 %d %s %d %s" % (len(SESSION), SESSION.encode(), len(body), body))
        signatures = [{"keyid": "key-analyst", "sig": base64.b64encode(sig).decode()}]
        self.token = self._ask("session.open", {"envelope": {"payloadType": SESSION, "payload": base64.b64encode(body).decode(), "signatures": signatures}})["session"]

    def _named(self, *names: str) -> list[str]:
        return [str(x) for n in names for x in (f"--{n}", self.places[n])]

    def _do(self, action: str, *names: str, more: tuple[str, ...] = ()) -> None:
        subprocess.run([str(self.program), action, *self._named(*names), *more], check=True, capture_output=True, env={}, cwd="/")

    def _ask(self, command: str, value: Any) -> Any:
        return call([str(self.program), "serve", "worker", *self._named(*self.places)], env={}, cwd="/", command=command, value=value, deadline_ms=10_000)

    def halt(self) -> None:
        self._do("halt", "state", "anchor", more=("--by", "operator", "--reason", "drill"))


rust = pytest.param(Rust, id="rust", marks=pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority"))


class Desk:
    def __init__(self, office: Any, released: Released) -> None:
        self.office, self.released = office, released
        self.backend = released.home / "backend.json"
        self.backend.write_text(json.dumps(dict(DEMO_BACKEND)))
        (released.home / "attempts").mkdir(exist_ok=True)
        set_switch(released.home / "attempts" / "inference.switch", "enabled")

    def ask(self, file: Path | None, provider: Any = None) -> tuple[Any, list[str], int]:
        f, out, err = self.released, [], []
        provider = provider or scripted()
        argv = ["--website", str(f.repo.dir), "--repo", PRODUCT, "--revision", f.revision, "--release", f.id, "--knowledge", str(f.file)]
        argv += ["--backend", str(self.backend), "--json", *(["--authority", str(file)] if file else []), QUESTION]
        io = SimpleNamespace(out=out.append, err=err.append)
        asyncio.run(run(argv, io, env={"DSI_HOME": str(f.home)}, clock=lambda: f.ch.time, provider=provider))
        assert self.office.token not in "".join(out + err)
        return json.loads("".join(out)), err, len(provider.calls)


@pytest.fixture(params=[pytest.param(StandIn, id="stand-in"), rust])
def desk(request: pytest.FixtureRequest, repo: Repo, tmp_path: Path) -> Desk:
    root = tmp_path / "office"
    root.mkdir()
    return Desk(request.param(root), Released(repo, tmp_path))


def test_internal_research_reaches_the_model_only_with_a_session(desk: Desk) -> None:
    a, err, calls = desk.ask(None)
    assert (a["abstention_reason"], err, calls) == ("inference_policy_denied", [], 0), "without the option the rule for public text stays"
    assert any(e["citations"][0]["kind"] == "document" for e in a["evidence"])
    a, err, calls = desk.ask(desk.office.file())
    assert (err, calls) == ([], 1) and not (a["abstention_reason"] or "").startswith("inference_")


def test_the_reason_of_a_refusal_goes_to_the_operator(desk: Desk) -> None:
    session = {**WHO, "session": desk.office.token}
    for over, code in (
        ({"session": "6" * 64}, "session_unknown"), ({"purpose": "research"}, "session_mismatch"), ({"task_id": "task.other"}, "session_mismatch"),
        ({"actor": "somebody"}, "session_mismatch"), ({"role": "defi-researcher"}, "session_missing_for_role"),
    ):
        a, err, calls = desk.ask(desk.office.file(sessions=[{**session, **over}]))
        assert (a["abstention_reason"], err, calls) == ("inference_policy_denied", [f"authority: {code}\n"], 0), over
    for tools, code in (({}, "tool_unpinned"), ({"model-gateway": {"version": "1", "digest": "0" * 64}}, "tool_mismatch")):
        desk.office.pin(tools)
        assert desk.ask(desk.office.file())[1:] == ([f"authority: {code}\n"], 0)


def test_restricted_text_stays_away_from_the_model(desk: Desk) -> None:
    async def infer() -> Any:
        sessions = open_sessions(desk.office.file())
        provider = scripted()
        backend = create_backend(DEMO_BACKEND, provider=provider, sessions=sessions)
        assert backend is not None
        try:
            r = await backend.infer(messages=[{"role": "user", "content": "q"}], schema={"type": "object"}, classification="restricted")
        finally:
            backend.close()
        return r["error"]["code"], r["error"]["detail"], sessions.refusals, len(provider.calls)

    code = "data_class_exceeds_clearance"
    assert asyncio.run(infer()) == ("policy_denied", code, [code], 0)


def test_a_halt_stops_a_model_that_is_already_running(desk: Desk) -> None:
    provider, t = scripted(60_000), time.monotonic()

    def halt_when_it_runs() -> None:
        while not provider.calls:
            time.sleep(0.02)
        desk.office.halt()

    threading.Thread(target=halt_when_it_runs, daemon=True).start()
    a, err, calls = desk.ask(desk.office.file(), provider)
    assert (a["abstention_reason"], calls) == ("inference_policy_denied", 1) and time.monotonic() - t < 15
    assert err and all(e.startswith("authority: ") for e in err)
    a, err, calls = desk.ask(desk.office.file())
    assert a["abstention_reason"] == "inference_policy_denied" and err and calls == 0


@pytest.fixture
def stand_in(repo: Repo, tmp_path: Path) -> Desk:
    (tmp_path / "office").mkdir()
    return Desk(StandIn(tmp_path / "office"), Released(repo, tmp_path))


def test_no_usable_answer_means_no(stand_in: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "_DEADLINE_MS", 1500)
    for mode, want in (("true", "authority_answer_malformed"), ("late", "deadline_exceeded")):
        (stand_in.office.places["state"] / "mode.txt").write_text(mode)
        a, err, calls = stand_in.ask(stand_in.office.file())
        assert (a["abstention_reason"], calls) == ("inference_policy_denied", 0) and err == [f"authority: {want}\n"], mode
    # A yes for another request is no yes. The gateway finds it.
    (stand_in.office.places["state"] / "mode.txt").write_text("other-subject")
    a, _, calls = stand_in.ask(stand_in.office.file())
    assert (a["abstention_reason"], calls) == ("inference_policy_denied", 0)
    a, err, calls = stand_in.ask(stand_in.office.file(program="/nowhere/dsi-authority"))
    assert (a["abstention_reason"], err, calls) == ("inference_policy_denied", ["authority: peer_not_started\n"], 0)


def test_the_file_is_private_and_has_one_exact_form(stand_in: Desk) -> None:
    office = stand_in.office
    one = {**WHO, "session": office.token}

    def code(file: Path) -> str:
        with pytest.raises(DsiError) as e:
            stand_in.ask(file)
        assert office.token not in f"{e.value} {e.value.detail}"
        return e.value.code

    for mode in (0o640, 0o604, 0o620):
        assert code(office.file(mode=mode)) == "authority_file_not_private"
    for over in (
        {"program": "dsi-authority"}, {"state": None}, {"sessions": []}, {"sessions": {}}, {"sessions": [one, one]}, {"sessions": [{**one, "session": ""}]},
        {"sessions": [{**one, "more": 1}]}, {"sessions": [{**one, "role": "human-owner"}]}, {"sessions": ["x"]}, {"more": 1},
    ):
        assert code(office.file(**over)) == "bad_authority_file", over
    file = office.file()
    file.write_text("{")
    assert code(file) == "bad_authority_file"
    assert code(office.root / "none.json") == "input_unreadable"
    assert code(office.root) in ("input_unreadable", "authority_file_not_private")
    assert office.token not in repr(open_sessions(office.file()))


def test_the_pin_of_a_backend_is_printed_for_the_tools_file(stand_in: Desk) -> None:
    out: list[str] = []
    assert inference.run(["pin", str(stand_in.backend)], SimpleNamespace(out=out.append)) == 0
    [(name, pin)] = json.loads("".join(out)).items()
    assert name == "model-gateway" and pin["version"] == "1" and len(pin["digest"]) == 64
    changed = stand_in.released.home / "other.json"
    changed.write_text(json.dumps({**DEMO_BACKEND, "model_digest": "1" * 64}))
    out.clear()
    inference.run(["pin", str(changed)], SimpleNamespace(out=out.append))
    assert json.loads("".join(out))[name]["digest"] != pin["digest"]
    changed.write_text(json.dumps({**DEMO_BACKEND, "allow_unqualified": False}))
    with pytest.raises(DsiError, match="no_model_is_qualified"):
        inference.run(["pin", str(changed)], SimpleNamespace(out=out.append))


def test_the_option_needs_a_backend(stand_in: Desk) -> None:
    f = stand_in.released
    argv = ["--website", str(f.repo.dir), "--revision", f.revision, "--release", "none", "--authority", str(stand_in.office.file()), "q"]
    with pytest.raises(DsiError, match="authority_needs_a_backend"):
        asyncio.run(run(argv, SimpleNamespace(out=print, err=print), env={"DSI_HOME": str(f.home), "PATH": os.environ["PATH"]}))
