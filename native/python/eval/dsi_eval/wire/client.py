"""Asks one local program one question. The process group ends on every path, which is also how a call is cancelled. No shell and no retry."""

from __future__ import annotations

import os
import selectors
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.errors import DsiError, fail
from .messages import MAX_LINE, REQUEST, RESPONSE, read, request, write


def call(argv: Sequence[str], command: str, value: Any, *, deadline_ms: int, revision: str | None = None, env: Mapping[str, str] | None = None, cwd: str = "/") -> Any:
    message = request(command, value, revision=revision, deadline_ms=deadline_ms)
    line = write(REQUEST, message)
    if isinstance(argv, str) or not argv or not os.path.isabs(argv[0]):
        fail("usage", "program_path_not_absolute")
    end = time.monotonic() + deadline_ms / 1000
    try:
        # Standard error is thrown away, because it can hold private data. The environment is only what the caller names.
        child = subprocess.Popen(list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=dict(env or {}), cwd=cwd, start_new_session=True)
    except OSError:
        fail("unavailable", "peer_not_started")
    try:
        got = _exchange(child, line, end)
        _await_end(child, end)
    finally:
        # The child is not reaped before this, so its number cannot belong to another group.
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        status = child.wait()
        _close(child)
    answer = _only_line(got)
    if answer["id"] != message["id"] or answer["input_digest"] != message["input_digest"]:
        fail("usage", "answer_for_another_request")
    if status != 0:
        fail("unavailable", "peer_failed")
    if answer["error"] is not None:
        raise DsiError(answer["error"]["kind"], answer["error"]["code"])
    return answer["output"]


def _close(child: subprocess.Popen[bytes]) -> None:
    for pipe in (child.stdin, child.stdout):
        try:
            if pipe is not None:
                pipe.close()
        except BrokenPipeError:
            pass


def _only_line(got: bytes) -> dict[str, Any]:
    if not got:
        fail("unavailable", "peer_gave_no_answer")
    line, newline, rest = got.partition(b"\n")
    if len(line) >= MAX_LINE:
        fail("usage", "message_too_large")
    if not newline:
        fail("usage", "message_truncated")
    answer = read(RESPONSE, line)
    if rest:
        fail("usage", "answer_repeated")
    return answer


def _await_end(child: subprocess.Popen[bytes], end: float) -> None:
    while os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
        if time.monotonic() >= end:
            fail("unavailable", "deadline_exceeded")
        time.sleep(0.001)


def _exchange(child: subprocess.Popen[bytes], line: bytes, end: float) -> bytes:
    """Everything that the program writes until it closes its output, but not more than one line can hold."""
    assert child.stdin is not None and child.stdout is not None  # noqa: S101
    source, target = child.stdout.fileno(), child.stdin.fileno()
    os.set_blocking(target, False)
    rest, got = memoryview(line), bytearray()
    with selectors.DefaultSelector() as ready:
        ready.register(source, selectors.EVENT_READ)
        ready.register(target, selectors.EVENT_WRITE)
        while True:
            left = end - time.monotonic()
            if left <= 0:
                fail("unavailable", "deadline_exceeded")
            for key, _ in ready.select(left):
                if key.fd == target:
                    try:
                        rest = rest[os.write(target, rest[:65536]) :]
                    except BrokenPipeError:  # A program that ends early is judged by its answer.
                        rest = rest[:0]
                    if not rest:
                        ready.unregister(target)
                        child.stdin.close()
                else:
                    part = os.read(source, 65536)
                    got += part
                    if not part:
                        return bytes(got)
                    if len(got) > MAX_LINE:
                        fail("usage", "answer_repeated" if b"\n" in got[:MAX_LINE] else "message_too_large")
