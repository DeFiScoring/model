"""One bounded local process: JSON in on stdin, one JSON document out on stdout.

Parts that another session owns (the anomaly detector, the engineering application, a tool) are reached only through
this door. A command is a list of arguments and never a shell text. A process that is too slow, prints too much, fails
or prints something else gives a `ProcessFailure` with a stable code, never a result.
"""

from __future__ import annotations

import contextlib
import json
import os
import selectors
import signal as signals
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, loads

MAX_OUTPUT = 1 << 20
_POLL_S = 0.02


class ProcessFailure(Exception):
    """`code` is one of tool_unavailable, tool_failed, tool_output, output_too_large, tool_timeout and aborted."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UnreadableReply(ProcessFailure):
    """The program or model wrote JSON that the shared rules refuse, such as an unsafe integer. `reason` says which rule."""

    def __init__(self, reason: str) -> None:
        super().__init__("tool_output")
        self.reason = reason


def read_reply(text: bytes | str) -> Any:
    """Reads one JSON document from outside. Text that is not JSON at all fails as `tool_output`."""
    try:
        return loads(text)
    except CanonicalError as refused:
        if str(refused) in ("malformed_json", "invalid_utf8"):
            raise ProcessFailure("tool_output") from None
        raise UnreadableReply(str(refused)) from None


def checked_command(command: Sequence[str]) -> list[str]:
    """Refuses a shell text and anything else that is not a list of plain arguments."""
    if isinstance(command, str) or not isinstance(command, list | tuple) or not command:
        raise TypeError("command")
    if not all(isinstance(part, str) and "\0" not in part for part in command):
        raise TypeError("command")
    return list(command)


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Ends the process and everything it started. It leads its own session, so nothing else is hit."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signals.SIGKILL)
    process.wait()


def _feed(process: subprocess.Popen[bytes], data: bytes) -> None:
    # A process that ends early is reported by its exit code, not by the broken pipe.
    assert process.stdin is not None  # noqa: S101
    with contextlib.suppress(OSError, ValueError):
        process.stdin.write(data)
    with contextlib.suppress(OSError, ValueError):
        process.stdin.close()


def _collect(process: subprocess.Popen[bytes], deadline: float, max_output: int, cancelled: threading.Event | None) -> bytes:
    assert process.stdout is not None  # noqa: S101
    chunks: list[bytes] = []
    size = 0
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            if cancelled is not None and cancelled.is_set():
                raise ProcessFailure("aborted")
            if time.monotonic() >= deadline:
                raise ProcessFailure("tool_timeout")
            if not selector.select(_POLL_S):
                continue
            chunk = os.read(process.stdout.fileno(), 65_536)
            if not chunk:
                return b"".join(chunks)
            size += len(chunk)
            if size > max_output:
                raise ProcessFailure("output_too_large")
            chunks.append(chunk)


def run_process(
    command: Sequence[str],
    data: bytes,
    *,
    timeout_s: float,
    max_output: int = MAX_OUTPUT,
    cancelled: threading.Event | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> bytes:
    """The bytes that the process printed. It gets PATH and `env`, and nothing else of our environment."""
    argv = checked_command(command)
    deadline = time.monotonic() + timeout_s
    variables = {"PATH": os.environ.get("PATH", ""), **(env or {})}
    try:
        process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=variables, cwd=cwd, start_new_session=True)
    except OSError:
        raise ProcessFailure("tool_unavailable") from None
    writer = threading.Thread(target=_feed, args=(process, data), daemon=True)
    writer.start()
    try:
        out = _collect(process, deadline, max_output, cancelled)
        try:
            code = process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise ProcessFailure("tool_timeout") from None
        if code != 0:
            raise ProcessFailure("tool_failed")
        return out
    finally:
        _stop(process)
        writer.join(1)
        if process.stdout is not None:
            process.stdout.close()


def call_json(command: Sequence[str], request: Any, **limits: Any) -> Any:
    """Sends one JSON line and reads one JSON document, strictly."""
    line = json.dumps(request, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
    return read_reply(run_process(command, line.encode("ascii"), **limits))
