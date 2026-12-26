"""Asks one local native process, one request at a time, with a deadline and a bound on every line. No shell and no retry."""

from __future__ import annotations

import os
import selectors
import subprocess
import time
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, Self

from ..core.canonical import canonical
from ..core.errors import DsiError, fail
from .messages import NativeError, read_answer, request


class Process:
    def __init__(self, argv: Sequence[str], *, env: Mapping[str, str] | None = None, cwd: str | None = None, max_line_bytes: int = 8 * 1024 * 1024) -> None:
        if isinstance(argv, str) or not argv or not os.path.isabs(argv[0]):
            fail("usage", "program_path_not_absolute")
        self._max, self._buffer, self._n, self._dead = max_line_bytes, bytearray(), 0, False
        try:
            # Standard error is thrown away, because it can hold private data.
            self._child = subprocess.Popen(list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=dict(env or {}), cwd=cwd)
        except OSError:
            fail("unavailable", "process_did_not_start")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        self._dead = True
        self._child.kill()
        self._child.wait()
        for pipe in (self._child.stdin, self._child.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except BrokenPipeError:
                    pass

    def ask(self, method: str, value: Any, *, revision: str = "", timeout_ms: int = 10_000) -> Any:
        if self._dead:
            fail("unavailable", "process_ended")
        self._n += 1
        message = request(f"request.{self._n}", method, value, revision=revision, timeout_ms=timeout_ms)
        line = canonical(message).encode() + b"\n"
        if len(line) > self._max:
            fail("usage", "request_too_large")
        try:
            return read_answer(self._exchange(line, time.monotonic() + timeout_ms / 1000), message)
        except NativeError:
            raise
        except DsiError:
            # After a missing or foreign answer nobody knows to which request the next line belongs.
            self.close()
            raise

    def _exchange(self, line: bytes, end: float) -> bytes:
        assert self._child.stdin is not None and self._child.stdout is not None  # noqa: S101
        source, target = self._child.stdout.fileno(), self._child.stdin.fileno()
        os.set_blocking(target, False)
        rest = memoryview(line)
        with selectors.DefaultSelector() as ready:
            ready.register(source, selectors.EVENT_READ)
            ready.register(target, selectors.EVENT_WRITE)
            while (at := self._buffer.find(b"\n")) < 0:
                left = end - time.monotonic()
                if left <= 0:
                    fail("unavailable", "deadline_exceeded")
                for key, _ in ready.select(left):
                    if key.fd == target:
                        try:
                            rest = rest[os.write(target, rest[:65536]) :]
                        except BrokenPipeError:
                            fail("unavailable", "process_closed_its_input")
                        if not rest:
                            ready.unregister(target)
                    else:
                        part = os.read(source, 65536)
                        if not part:
                            fail("unavailable", "process_ended")
                        self._buffer += part
                if len(self._buffer) > self._max and self._buffer.find(b"\n", 0, self._max) < 0:
                    fail("unavailable", "response_too_large")
        if rest:
            fail("internal", "answer_before_the_request")
        answer = bytes(self._buffer[:at])
        del self._buffer[: at + 1]
        if self._buffer:
            fail("internal", "unexpected_output")
        return answer
