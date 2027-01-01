"""Version 1 of the process protocol between the languages (migration/contracts/README.md).

One line of JSON each way. A message is never an authorization. A failure is never a result. The reference client of the
shared contracts is the model for this file, and tests/core/test_wire.py runs the shared vectors.
"""

from __future__ import annotations

import os
import selectors
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from typing import IO, Any

from .canonical import canonical, digest
from .errors import EXIT, DsiError, fail
from .jsre import js
from .kit import is_digest, is_int
from .strict import parse

MAX_LINE = 8 * 1024 * 1024
MAX_DEADLINE_MS = 3_600_000
_ID = js(r"^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$")
_COMMIT = js(r"^[0-9a-f]{40}$")
_REASON = js(r"^[a-z][a-z0-9_]{0,79}$")
_REQUEST = {"schema", "id", "command", "revision", "input", "input_digest", "deadline_ms"}
_RESPONSE = {"schema", "id", "input_digest", "output", "output_digest", "error"}
_KINDS = set(EXIT) - {"ok"}


def _matches(pattern: Any, value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 128 and pattern.search(value) is not None


def is_message(name: str, m: Any) -> bool:
    """True when a value fits process-request.v1 or process-response.v1, with a digest that matches."""
    if not isinstance(m, dict) or m.keys() != (_REQUEST if name == "process-request" else _RESPONSE):
        return False
    if m["schema"] != f"dsi.{name}.v1" or not _matches(_ID, m["id"]) or not is_digest(m["input_digest"]):
        return False
    if name == "process-request":
        fits = _matches(_ID, m["command"]) and (m["revision"] is None or _matches(_COMMIT, m["revision"]))
        limit = is_int(m["deadline_ms"], 1) and m["deadline_ms"] <= MAX_DEADLINE_MS
        return fits and limit and m["input_digest"] == digest(m["input"])
    e = m["error"]
    if e is None:
        return m["output_digest"] == digest(m["output"])
    fits = isinstance(e, dict) and e.keys() == {"kind", "code"} and isinstance(e["kind"], str) and e["kind"] in _KINDS and _matches(_REASON, e["code"])
    return fits and m["output"] is None and m["output_digest"] is None


def _line(name: str, message: dict[str, Any]) -> bytes:
    if not is_message(name, message):
        fail("usage", "invalid_" + name.replace("-", "_"))
    data = canonical(message).encode() + b"\n"
    if len(data) > MAX_LINE:
        fail("usage", "message_too_large")
    return data


def read_message(stream: IO[bytes], name: str) -> dict[str, Any] | None:
    """The next message, or None at the end of the stream."""
    data = stream.readline(MAX_LINE)
    if not data:
        return None
    if not data.endswith(b"\n"):
        fail("usage", "message_too_large" if len(data) == MAX_LINE else "message_truncated")
    message = parse(data)
    if not is_message(name, message):
        fail("usage", "invalid_" + name.replace("-", "_"))
    return message


def serve(stdin: IO[bytes], stdout: IO[bytes], handle: Callable[[dict[str, Any]], Any]) -> None:
    """Answers requests until the input ends. The first malformed message raises, because nothing after it can be trusted."""
    seen: set[str] = set()
    while (request := read_message(stdin, "process-request")) is not None:
        if request["id"] in seen:
            fail("usage", "request_repeated")
        seen.add(request["id"])
        base = {"schema": "dsi.process-response.v1", "id": request["id"], "input_digest": request["input_digest"]}
        try:
            output = handle(request)
            data = _line("process-response", {**base, "output": output, "output_digest": digest(output), "error": None})
        except DsiError as e:
            data = _line("process-response", {**base, "output": None, "output_digest": None, "error": {"kind": e.kind, "code": e.code}})
        stdout.write(data)
        stdout.flush()


def call(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    cwd: str,
    command: str,
    value: Any,
    deadline_ms: int,
    revision: str | None = None,
    cancelled: Callable[[], bool] | None = None,
    pass_fds: tuple[int, ...] = (),
    require_canonical: bool = False,
) -> Any:
    """Starts a program by its path, sends one request and returns the output. The process group is stopped on every path."""
    _check_cancelled(cancelled)
    began = time.monotonic()
    request = {
        "schema": "dsi.process-request.v1",
        "id": "request.one",
        "command": command,
        "revision": revision,
        "input": value,
        "input_digest": digest(value),
        "deadline_ms": deadline_ms,
    }
    data = _line("process-request", request)
    if not argv or not os.path.isabs(argv[0]):
        fail("usage", "program_path_not_absolute")
    until = began + deadline_ms / 1000
    _time_left(until, cancelled)
    try:
        child = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(env),
            cwd=cwd,
            start_new_session=True,
            pass_fds=pass_fds,
        )
    except OSError:
        raise DsiError("unavailable", "peer_not_started") from None
    try:
        out = _exchange(child, data, until, cancelled)
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    answer, newline, more = out.partition(b"\n")
    if not out:
        fail("unavailable", "peer_gave_no_answer")
    if len(out) > MAX_LINE and len(answer) >= MAX_LINE:
        fail("usage", "message_too_large")
    if not newline:
        fail("usage", "message_truncated")
    message = parse(answer)
    if not is_message("process-response", message):
        fail("usage", "invalid_process_response")
    if require_canonical and answer != canonical(message).encode():
        fail("usage", "noncanonical_process_response")
    if more:
        fail("usage", "answer_repeated")
    if message["id"] != request["id"] or message["input_digest"] != request["input_digest"]:
        fail("usage", "answer_for_another_request")
    _time_left(until, cancelled)
    if child.returncode != 0:
        fail("unavailable", "peer_failed")
    if message["error"] is not None:
        fail(message["error"]["kind"], message["error"]["code"])
    return message["output"]


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        fail("unavailable", "cancelled")


def _time_left(until: float, cancelled: Callable[[], bool] | None) -> float:
    _check_cancelled(cancelled)
    left = until - time.monotonic()
    if left <= 0:
        fail("unavailable", "deadline_exceeded")
    return left


def _exchange(child: subprocess.Popen[bytes], data: bytes, until: float, cancelled: Callable[[], bool] | None) -> bytes:
    """Writes the request and reads at most one message and one byte more, within the deadline."""
    assert child.stdin and child.stdout
    out, rest = bytearray(), memoryview(data)
    with selectors.DefaultSelector() as ready, child.stdin as stdin, child.stdout as stdout:
        os.set_blocking(stdin.fileno(), False)
        ready.register(stdin, selectors.EVENT_WRITE)
        ready.register(stdout, selectors.EVENT_READ)
        reading = True
        while reading:
            left = _time_left(until, cancelled)
            events = ready.select(left if cancelled is None else min(left, 0.02))
            for key, _ in events:
                if key.fileobj is stdout:
                    part = os.read(stdout.fileno(), min(65536, MAX_LINE + 1 - len(out)))
                    out += part
                    reading = bool(part) and len(out) <= MAX_LINE
                    continue
                try:
                    rest = rest[os.write(stdin.fileno(), rest[:65536]) :]
                except BrokenPipeError:
                    rest = rest[:0]
                if not rest:
                    ready.unregister(stdin)
                    stdin.close()
    # The process is not reaped here, so its number still names its group when the group is stopped.
    while os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
        if len(out) > MAX_LINE:
            break
        _time_left(until, cancelled)
        time.sleep(0.001)
    return bytes(out)
