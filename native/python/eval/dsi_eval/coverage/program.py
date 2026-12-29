"""A program that somebody else built, run for one bounded batch.

The digest of the program is required. Checked bytes are copied and the copy is what runs, so a file that changes between
the check and the start is not run. A program that is absent gives `unavailable`, other bytes give `drift`, and every
other problem gives `failed`. Nothing here is a sandbox: name only a program that you built.
"""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..core.canonical import is_digest, sha256
from ..core.errors import fail
from ..runner.process import ProcessFailure, run_process

MAX_PROGRAM_BYTES = 1 << 28
_CODES = {"tool_timeout": "program_timeout", "output_too_large": "answer_too_large"}


@dataclass(frozen=True)
class Program:
    """`name` starts every code of this program, such as lending_program_missing."""

    name: str
    path: Path
    sha256: str
    timeout_s: float = 60

    def _bytes(self) -> bytes:
        try:
            if not self.path.is_absolute() or not self.path.is_file():
                fail("unavailable", f"{self.name}_program_missing")
            with self.path.open("rb") as program:
                body = program.read(MAX_PROGRAM_BYTES + 1)
            if len(body) > MAX_PROGRAM_BYTES:
                fail("failed", f"{self.name}_program_too_large")
            return body
        except OSError:
            fail("unavailable", f"{self.name}_program_missing")

    def run(self, data: bytes, *, max_output: int) -> bytes:
        body = self._bytes()
        if sha256(body) != self.sha256:
            fail("drift", f"{self.name}_program_changed")
        with tempfile.TemporaryDirectory(prefix=f"dsi-{self.name}-") as folder:
            copy = Path(folder).resolve() / "program"
            copy.write_bytes(body)
            copy.chmod(0o500)
            try:
                return run_process([str(copy)], data, timeout_s=self.timeout_s, max_output=max_output)
            except ProcessFailure as e:
                if e.code == "tool_unavailable":
                    fail("unavailable", f"{self.name}_program_cannot_start")
                fail("failed", f"{self.name}_{_CODES.get(e.code, 'program_failed')}")


def named(name: str, variables: Mapping[str, str], path: str, digest: str) -> Program | None:
    """The program in the variables `path` and `digest`, or None when neither is set. One without the other is a mistake in the call."""
    program, wanted = variables.get(path), variables.get(digest)
    if not program and not wanted:
        return None
    if not program or not wanted or not is_digest(wanted):
        fail("usage", f"{name}_program_and_digest_are_needed")
    return Program(name, Path(program), wanted)
