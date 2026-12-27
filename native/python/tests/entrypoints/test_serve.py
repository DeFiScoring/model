from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.wire import call
from dsi_intelligence.entrypoints import command as status
from dsi_intelligence.entrypoints.serve.command import cli_run

SERVE = [sys.executable, "-m", "dsi_intelligence", "serve"]


def env(home: Path) -> dict[str, str]:
    return {"DSI_HOME": str(home), "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}


def ask(home: Path, command: str, *argv: str, to: str = "cli.run") -> Any:
    value = {"schema": "dsi.cli-call.v1", "command": command, "argv": list(argv)}
    return call(SERVE, env=env(home), cwd=str(home.parent), command=to, value=value, deadline_ms=20_000)


def test_a_command_answers_through_the_protocol(tmp_path: Path) -> None:
    r = ask(tmp_path / "home", "status")
    assert r["schema"] == "dsi.cli-result.v1" and r["exit"] == 0 and r["stderr"] == "" and json.loads(r["stdout"])["authority"] == "unavailable"
    r = ask(tmp_path / "home", "nothing-like-this")
    assert r["exit"] == 2 and r["stdout"] == "" and r["stderr"].startswith("unknown command")


def test_what_is_not_a_call_is_refused(tmp_path: Path) -> None:
    for args, to, code in ((("status",), "cli.other", "unknown_command"), (("serve",), "cli.run", "serve_inside_serve"), (("status", "a\0"), "cli.run", "invalid_cli_call")):
        with pytest.raises(DsiError) as e:
            ask(tmp_path / "home", *args, to=to)
        assert e.value.code == code
    for value in (None, {}, {"schema": "dsi.cli-call.v1", "command": "status", "argv": "x"}, {"schema": "dsi.cli-call.v2", "command": "status", "argv": []}):
        with pytest.raises(DsiError, match="invalid_cli_call"):
            cli_run(value)


def test_one_stream_answers_in_order_and_stops_at_the_first_malformed_line(tmp_path: Path) -> None:
    def line(n: str) -> str:
        value = {"schema": "dsi.cli-call.v1", "command": "help", "argv": []}
        return json.dumps({"schema": "dsi.process-request.v1", "id": n, "command": "cli.run", "revision": None, "input": value, "input_digest": digest(value), "deadline_ms": 1000}) + "\n"

    r = subprocess.run(SERVE, input=(line("a") + line("b") + "{}\n" + line("c")).encode(), capture_output=True, env=env(tmp_path / "home"), check=False)
    assert [json.loads(x)["id"] for x in r.stdout.splitlines()] == ["a", "b"] and r.returncode == 2
    assert r.stderr == b"usage: invalid_process_request\n"
    r = subprocess.run(SERVE, input=(line("a") * 2).encode(), capture_output=True, env=env(tmp_path / "home"), check=False)
    assert r.returncode == 2 and b"request_repeated" in r.stderr and len(r.stdout.splitlines()) == 1


def test_stray_or_cut_output_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    value = {"schema": "dsi.cli-call.v1", "command": "status", "argv": []}

    def stray(_: Any, io: Any) -> int:
        print("private words")
        return 0

    def huge(_: Any, io: Any) -> int:
        for _ in range(9):
            io.out("x" * 1024 * 1024)
        return 0

    def reads(_: Any, io: Any) -> int:
        io.out(repr(sys.stdin.read()))
        return 0

    for run, code in ((stray, "output_outside_result"), (huge, "output_too_large")):
        monkeypatch.setattr(status, "run", run)
        with pytest.raises(DsiError, match=code):
            cli_run(value)
    monkeypatch.setattr(status, "run", reads)
    assert cli_run(value)["stdout"] == "''", "a command cannot read the stream of the protocol"
