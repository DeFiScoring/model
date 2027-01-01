"""The shared vectors of issue 108, and the process protocol against bad peers."""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dsi_intelligence.core import wire
from dsi_intelligence.core.canonical import canonical, digest, loads, pretty
from dsi_intelligence.core.contracts import decision_allows, in_scope, problems
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.strict import parse
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.core.wire import call, is_message

VECTORS = Path(__file__).resolve().parents[4] / "migration/contracts/vectors"


def vectors(name: str) -> dict[str, Any]:
    return json.loads((VECTORS / f"{name}.v1.json").read_text("utf-8"))


def test_documents() -> None:
    v = vectors("documents")
    assert len(v["accepted"]) > 30
    for c in v["accepted"]:
        if c["strict"] is not None:
            with pytest.raises(DsiError) as e:
                parse(c["text"].encode("utf-8", "surrogatepass"))
            assert e.value.code == c["strict"], c["name"]
            # A stored document is read as the legacy version did, so an old digest can be repeated.
            old = loads(c["text"])
            if c["canonical"] is None:
                with pytest.raises(TypeError):
                    canonical(old)
                continue
            assert (canonical(old), digest(old)) == (c["canonical"], c["digest"]), c["name"]
            continue
        value = parse(c["text"].encode())
        assert (canonical(value), digest(value), pretty(value)) == (c["canonical"], c["digest"], c["pretty"]), c["name"]
    for c in v["refused"]:
        data = base64.b64decode(c["base64"]) if "base64" in c else c["text"].encode()
        with pytest.raises(DsiError) as e:
            parse(data)
        assert e.value.code == c["strict"], c["name"]


def test_times() -> None:
    for c in vectors("times")["cases"]:
        assert utc_ms(c["text"]) == c["millis"], c["text"]


def test_messages() -> None:
    for c in vectors("messages")["cases"]:
        assert is_message(c["message"], c["value"]) is (c["problems"] == []), c["name"]


def change(value: Any, changes: dict[str, Any]) -> Any:
    """JSON pointer to new value. The last part may be one past the end of an array."""
    value = deepcopy(value)
    for pointer, new in changes.items():
        if not pointer:
            value = new
            continue
        *path, last = pointer[1:].split("/")
        at = value
        for part in path:
            at = at[int(part)] if isinstance(at, list) else at[part]
        if new == {"$delete": True}:
            del at[last]
        elif isinstance(at, list):
            at[int(last) :] = [new]
        else:
            at[last] = new
    return value


def test_contracts() -> None:
    v = vectors("contracts")
    for c in v["cases"]:
        assert problems(c["contract"], change(v["samples"][c["contract"]], c["changes"])) == c["problems"], (c["contract"], c["name"])
    for c in v["decisions"]:
        a = c["ask"]
        allowed, reason = decision_allows(c["decision"], kind=a["kind"], subject_kind=a["subjectKind"], subject=a["subject"], at=a["at"])
        assert (reason, allowed) == (c["reason"], reason == "allowed"), c["name"]
    for c in v["scopes"]:
        assert in_scope(c["path"], c["scopes"]) is c["inside"], c


ECHO = "import sys,json\nfrom dsi_intelligence.core.wire import serve\nserve(sys.stdin.buffer,sys.stdout.buffer,lambda r:{body})"


def peer(body: str, tmp_path: Path, deadline_ms: int = 5000, value: Any = None) -> Any:
    env = {"PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    return call([sys.executable, "-c", body], env=env, cwd=str(tmp_path), command="x.y", value=value, deadline_ms=deadline_ms)


def test_a_good_peer_and_its_typed_errors(tmp_path: Path) -> None:
    big = {"t": "ü" * 1_000_000}
    assert peer(ECHO.replace("{body}", "r['input']"), tmp_path, value=big) == big
    body = "from dsi_intelligence.core.errors import fail\n" + ECHO.replace("{body}", "fail('refused','not_yours','secret words')")
    with pytest.raises(DsiError) as e:
        peer(body, tmp_path)
    assert (e.value.kind, e.value.code, e.value.detail) == ("refused", "not_yours", "")


# The reply is built from the request, then damaged in one way.
REPLY = "import sys,json,time,os\nr=json.loads(sys.stdin.readline())\na={'schema':'dsi.process-response.v1','id':r['id'],'input_digest':r['input_digest'],'output':None,'output_digest':r['input_digest'],'error':None}\n"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("pass", "peer_gave_no_answer"),
        ("sys.stdout.write(json.dumps(a))", "message_truncated"),
        ("print(json.dumps(a)); print(json.dumps(a))", "answer_repeated"),
        ("print(json.dumps(a)); sys.stdout.flush(); os._exit(3)", "peer_failed"),
        ("a['id']='request.two'; print(json.dumps(a))", "answer_for_another_request"),
        ("a['output_digest']='0'*64; print(json.dumps(a))", "invalid_process_response"),
        ("a['more']=1; print(json.dumps(a))", "invalid_process_response"),
        ('print(\'{"a":1,"a":1}\')', "duplicate_name"),
        ("print('x'*9000000)", "message_too_large"),
        ("time.sleep(30)", "deadline_exceeded"),
        ("print(json.dumps(a)); sys.stdout.flush(); time.sleep(30)", "deadline_exceeded"),
        ("print(json.dumps(a)); sys.stdout.flush(); os.close(1); time.sleep(30)", "deadline_exceeded"),
    ],
)
def test_a_bad_peer_is_a_failure_and_never_a_result(body: str, code: str, tmp_path: Path) -> None:
    began = time.monotonic()
    with pytest.raises(DsiError) as e:
        peer(REPLY + body, tmp_path, deadline_ms=1500)
    assert e.value.code == code and time.monotonic() - began < 4


def test_no_process_is_left_behind(tmp_path: Path) -> None:
    note = tmp_path / "pid"
    body = f"import subprocess,sys,time\np=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\nopen({str(note)!r},'w').write(str(p.pid))\ntime.sleep(60)"
    with pytest.raises(DsiError, match="deadline_exceeded"):
        peer(body, tmp_path, deadline_ms=1500)
    stat = Path(f"/proc/{note.read_text()}/stat")
    time.sleep(0.1)
    assert not stat.exists() or stat.read_text().split(")")[1].split()[0] == "Z"
    with pytest.raises(DsiError, match="program_path_not_absolute"):
        call(["python3"], env={}, cwd=str(tmp_path), command="x.y", value=None, deadline_ms=10)
    with pytest.raises(DsiError, match="peer_not_started"):
        call(["/nonexistent/x"], env={}, cwd=str(tmp_path), command="x.y", value=None, deadline_ms=10)


def test_cancellation_reaps_the_peer_without_returning_a_partial_result(tmp_path: Path) -> None:
    pid = tmp_path / "pid"
    pending = pid.with_suffix(".pending")
    body = (
        REPLY + f"print(json.dumps(a),flush=True); open({str(pending)!r},'w').write(str(os.getpid())); os.rename({str(pending)!r},{str(pid)!r}); time.sleep(60)"
    )
    began = time.monotonic()
    with pytest.raises(DsiError, match="cancelled"):
        call([sys.executable, "-c", body], env={}, cwd=str(tmp_path), command="x.y", value=None, deadline_ms=10_000, cancelled=pid.exists)
    assert time.monotonic() - began < 4
    assert not Path(f"/proc/{int(pid.read_text())}").exists()
    with pytest.raises(DsiError, match="cancelled"):
        call(["/nonexistent/x"], env={}, cwd=str(tmp_path), command="x.y", value=None, deadline_ms=10_000, cancelled=lambda: True)


def test_executes_the_opened_executable_after_path_replacement(tmp_path: Path) -> None:
    executable = tmp_path / "python"
    executable.symlink_to(sys.executable)
    with executable.open("rb") as opened:
        executable.unlink()
        fd = opened.fileno()
        result = call(
            [f"/proc/self/fd/{fd}", "-c", REPLY + "print(json.dumps(a))"],
            env={},
            cwd=str(tmp_path),
            command="x.y",
            value=None,
            deadline_ms=5000,
            pass_fds=(fd,),
        )
    assert result is None


def test_canonical_replies_can_be_required_without_changing_the_v1_default(tmp_path: Path) -> None:
    body = REPLY + "print(json.dumps(a))"
    assert peer(body, tmp_path) is None
    with pytest.raises(DsiError, match="noncanonical_process_response"):
        call([sys.executable, "-c", body], env={}, cwd=str(tmp_path), command="x.y", value=None, deadline_ms=5000, require_canonical=True)
    body = REPLY + "print(json.dumps(a,sort_keys=True,separators=(',',':')))"
    assert call([sys.executable, "-c", body], env={}, cwd=str(tmp_path), command="x.y", value=None, deadline_ms=5000, require_canonical=True) is None


def test_response_budget_reads_only_one_byte_past_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read = os.read
    received: list[int] = []

    def observe(fd: int, maximum: int) -> bytes:
        part = read(fd, maximum)
        received.append(len(part))
        return part

    monkeypatch.setattr(wire, "MAX_LINE", 2048)
    monkeypatch.setattr(os, "read", observe)
    with pytest.raises(DsiError, match="message_too_large"):
        peer(REPLY + "print('x'*8192)", tmp_path)
    assert sum(received) == wire.MAX_LINE + 1


def test_an_oversized_request_never_starts_the_peer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_start(*args: Any, **kwargs: Any) -> None:
        pytest.fail("oversized request reached the peer")

    monkeypatch.setattr(wire, "MAX_LINE", 2048)
    monkeypatch.setattr(wire.subprocess, "Popen", unexpected_start)
    with pytest.raises(DsiError, match="message_too_large"):
        peer(REPLY, tmp_path, value="x" * 2048)


def test_deadline_includes_response_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0

    def decode(data: bytes) -> Any:
        nonlocal now
        result = parse(data)
        now = 6.0
        return result

    monkeypatch.setattr(wire, "time", SimpleNamespace(monotonic=lambda: now, sleep=time.sleep))
    monkeypatch.setattr(wire, "parse", decode)
    with pytest.raises(DsiError, match="deadline_exceeded"):
        peer(REPLY + "print(json.dumps(a))", tmp_path)
