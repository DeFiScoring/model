"""The separate parse process: its limits, what it may touch, and what comes back when it dies."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from intake.intake_support import make_docx, make_xlsx, make_zip

import dsi_intelligence
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake import parse_worker, restricted
from dsi_intelligence.intake.restricted import parse_restricted

ROOT = str(Path(dsi_intelligence.__file__).parents[1])
_PROBE = """
import json, os, subprocess, socket, sys, ctypes
sys.path.insert(0, sys.argv[1])
from dsi_intelligence.intake import parse_worker
parse = parse_worker._load()
parse_worker._confine(2048, 5)
tries = {
    "read": lambda: open(sys.argv[2]).read(), "write": lambda: open(sys.argv[2] + ".new", "w"), "list": lambda: os.listdir("/"), "remove": lambda: os.remove(sys.argv[2]),
    "low_level_write": lambda: os.open(parse_worker.__file__, os.O_WRONLY), "up": lambda: open(os.path.dirname(parse_worker.__file__) + "/../../pyproject.toml"),
    "process": lambda: subprocess.run(["true"]), "system": lambda: os.system("true"), "fork": lambda: os.fork(), "socket": lambda: socket.socket(), "library": lambda: ctypes.CDLL(None),
    "code": lambda: open(parse_worker.__file__).read(1),
}
out = {}
for name, act in tries.items():
    try:
        act()
        out[name] = "open"
    except PermissionError:
        out[name] = "closed"
print(json.dumps(out))
"""


def test_the_process_reads_its_own_code_and_nothing_else(tmp_path: Path) -> None:
    (tmp_path / "secret").write_text("x")
    r = subprocess.run([sys.executable, "-I", "-c", _PROBE, ROOT, str(tmp_path / "secret")], env={}, capture_output=True, text=True, check=True)
    out = json.loads(r.stdout)
    assert out.pop("code") == "open"
    assert set(out.values()) == {"closed"}, out
    assert [f.name for f in tmp_path.iterdir()] == ["secret"]


def test_a_process_that_breaks_a_limit_gives_no_partial_result() -> None:
    big = make_xlsx([{"title": "T", "rows": [[f"value {r}.{c}" for c in range(20)] for r in range(4000)]}])
    start = time.monotonic()
    assert parse_restricted(name="a.xlsx", bytes=big, timeout_ms=300) == {"ok": False, "code": "parser_timeout"}
    assert time.monotonic() - start < 5
    assert parse_restricted(name="a.md", bytes=b"text " * 1000, max_output_bytes=100) == {"ok": False, "code": "parser_crashed"}
    assert parse_restricted(name="a.md", bytes=b"x" * 40_000_000, memory_mb=80) == {"ok": False, "code": "parser_crashed"}
    assert parse_restricted(name="a.md", bytes=b"fine")["ok"]


def test_refusals_and_text_come_back_as_they_are_in_this_process() -> None:
    assert parse_restricted(name="a.md", bytes=b"a\0") == {"ok": False, "code": parse_worker._answer(parse_worker._load(), _message("a.md", b"a\0"))["code"]}
    got = parse_restricted(name="a.docx", bytes=make_docx(["One 😀", "Two"]))
    assert got == json.loads(json.dumps(parse_worker._answer(parse_worker._load(), _message("a.docx", make_docx(["One 😀", "Two"])))))
    assert parse_restricted(name="a.zip", bytes=make_zip([{"name": f"{i}.md", "data": "x"} for i in range(4)]), limits={"max_members": 3})["code"] == "archive_too_many_members"


def _message(name: str, data: bytes) -> bytes:
    head = json.dumps({"name": name}).encode()
    return len(head).to_bytes(4, "big") + head + data


def test_an_unknown_error_leaves_no_text_behind() -> None:
    def broken(**_: object) -> None:
        raise ValueError("PRIVATE")

    assert parse_worker._answer(broken, _message("a.md", b"x")) == {"ok": False, "code": "parser_error"}


def test_the_process_gets_no_environment_and_no_open_file(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}
    real = subprocess.Popen

    def spy(argv: list[str], **o: object) -> subprocess.Popen[bytes]:
        seen.update(o, argv=argv)
        return real(argv, **o)

    monkeypatch.setenv("SECRET_TOKEN", "x")
    monkeypatch.setattr(subprocess, "Popen", spy)
    assert parse_restricted(name="a.md", bytes=b"x")["ok"]
    assert seen["env"] == {} and seen["close_fds"] is True and "-I" in seen["argv"]
    assert os.path.isabs(seen["argv"][0])


def test_without_the_limits_of_linux_nothing_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restricted.sys, "platform", "darwin")
    with pytest.raises(DsiError) as e:
        parse_restricted(name="a.md", bytes=b"x")
    assert (e.value.kind, e.value.code) == ("unavailable", "parser_isolation_unavailable")
