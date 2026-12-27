"""Restricted parse process.

The child has a time limit, a memory limit, no environment, no file writing, no child processes and no sockets, and reads only
the parser code. This is containment for a parser without foreign code, not a qualified sandbox. PDF and any other foreign parser
stay refused until the isolation work in issue 14 is qualified.
"""

from __future__ import annotations

import json
import os
import selectors
import struct
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.errors import fail

_WORKER = Path(__file__).resolve().with_name("parse_worker.py")
#: memory_mb covers the whole address space of the child, interpreter and input included.
RESTRICTED: dict[str, int] = {"timeout_ms": 60_000, "memory_mb": 2048, "max_output_bytes": 256 * 1024 * 1024}


def parse_restricted(
    *, name: str, bytes: bytes, limits: Mapping[str, Any] | None = None, timeout_ms: int = RESTRICTED["timeout_ms"],
    memory_mb: int = RESTRICTED["memory_mb"], max_output_bytes: int = RESTRICTED["max_output_bytes"],
) -> dict[str, Any]:
    """{ok: True, result} or {ok: False, code}. A process that breaks a limit is killed and gives no partial result."""
    if not sys.platform.startswith("linux"):
        # Elsewhere the operating system does not enforce the memory limit, so nothing would hold a hostile file.
        fail("unavailable", "parser_isolation_unavailable", "the parse process needs the resource limits of Linux")
    head = json.dumps({"name": name, **({"limits": dict(limits)} if limits is not None else {})}).encode()
    try:
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", str(_WORKER), str(memory_mb), str(timeout_ms // 1000 + 5)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={}, cwd="/", close_fds=True,
        )
    except OSError:
        return {"ok": False, "code": "parser_crashed"}
    try:
        out = _exchange(child, [struct.pack(">I", len(head)) + head, bytes], time.monotonic() + timeout_ms / 1000, max_output_bytes)
    except TimeoutError:
        return {"ok": False, "code": "parser_timeout"}
    finally:
        child.kill()
        child.wait()
        child.stdin.close()
        child.stdout.close()
    if out is None or child.returncode != 0:
        return {"ok": False, "code": "parser_crashed"}
    try:
        answer = json.loads(out)
    except ValueError:
        return {"ok": False, "code": "parser_crashed"}
    return answer


def _exchange(child: subprocess.Popen[bytes], given: list[bytes], deadline: float, max_output: int) -> bytearray | None:
    """Writes the input and reads the answer at once, so neither side waits for the other. None means too much output."""
    out, pending = bytearray(), [memoryview(b) for b in given if b]
    with selectors.DefaultSelector() as ready:
        for pipe, event in ((child.stdin, selectors.EVENT_WRITE), (child.stdout, selectors.EVENT_READ)):
            os.set_blocking(pipe.fileno(), False)
            ready.register(pipe, event)
        while ready.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            for key, _ in ready.select(left):
                if key.fileobj is child.stdin:
                    try:
                        pending[0] = pending[0][os.write(key.fd, pending[0]) :]
                    except BrokenPipeError:
                        pending = []
                    pending = [p for p in pending if p]
                    if not pending:
                        ready.unregister(child.stdin)
                        child.stdin.close()
                    continue
                piece = os.read(key.fd, 1 << 20)
                if not piece:
                    ready.unregister(child.stdout)
                out += piece
                if len(out) > max_output:
                    return None
    try:
        child.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise TimeoutError from None
    return out
