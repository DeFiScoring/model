"""One deadline and a verified executable for a domain tool exchange."""

from __future__ import annotations

import hashlib
import math
import os
import stat
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.errors import fail
from ..core.wire import call

MAX_DEADLINE_MS = 120_000
MAX_PROGRAM_BYTES = 512 << 20
Cancelled = Callable[[], bool] | None


@dataclass(frozen=True)
class Deadline:
    until: float
    cancelled: Cancelled

    @classmethod
    def start(cls, milliseconds: int, cancelled: Cancelled) -> Deadline:
        return cls(time.monotonic() + milliseconds / 1000, cancelled)

    def remaining_ms(self) -> int:
        if self.cancelled is not None and self.cancelled():
            fail("unavailable", "cancelled")
        remaining = math.floor((self.until - time.monotonic()) * 1000)
        if remaining <= 0:
            fail("unavailable", "deadline_exceeded")
        return remaining


def exchange(argv: Sequence[str], expected_digest: str, command: str, request: Any, revision: str | None, deadline: Deadline) -> Any:
    """Verify the installed file before it receives a session secret and execute that open inode."""
    deadline.remaining_ms()
    try:
        fd = os.open(argv[0], os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        fail("unavailable", "peer_not_started")
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_PROGRAM_BYTES or before.st_mode & 0o022:
            fail("refused", "unsafe_tool_program")
        hashed, total = hashlib.sha256(), 0
        while chunk := os.read(fd, 1 << 20):
            deadline.remaining_ms()
            total += len(chunk)
            if total > before.st_size:
                fail("refused", "tool_mismatch")
            hashed.update(chunk)
        after = os.fstat(fd)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ) or hashed.hexdigest() != expected_digest:
            fail("refused", "tool_mismatch")
        return call(
            [f"/proc/self/fd/{fd}", *argv[1:]],
            env={},
            cwd="/",
            command=command,
            value=request,
            revision=revision,
            deadline_ms=deadline.remaining_ms(),
            cancelled=deadline.cancelled,
            pass_fds=(fd,),
            require_canonical=True,
        )
    except OSError:
        fail("unavailable", "tool_program_unreadable")
    finally:
        os.close(fd)
