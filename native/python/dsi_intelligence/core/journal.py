"""Append-only, hash-chained log in a private directory.

Its length and head are also kept in a watermark file outside the directory, so a restored backup is recognised as old and
refused. The bytes are those of the legacy journal, so an existing store opens unchanged.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .canonical import canonical, digest, loads
from .errors import fail, refuse
from .lock import store_lock
from .state import private_dir, state_root

START = "0" * 64


def read_journal(file: Path, mark: Path) -> tuple[list[Any], str, int]:
    """(events, digest of the last one, length of the confirmed bytes), checked against the watermark. It writes nothing."""
    seen = loads(mark.read_bytes()) if mark.exists() else None
    raw = file.read_bytes() if file.exists() else b""
    # A crash during a write leaves a last line without its newline. That entry was never confirmed.
    whole = raw[: raw.rfind(b"\n") + 1]
    entries, head = [], START
    for i, line in enumerate(whole.split(b"\n")[:-1]):
        try:
            e = loads(line.decode("utf-8"))
            good = e["seq"] == i and e["prev"] == head and digest({k: e[k] for k in ("seq", "prev", "event")}) == e["digest"]
        except (ValueError, KeyError, TypeError):
            good = False
        if not good:
            refuse("journal_corrupt")
        head = e["digest"]
        entries.append(e["event"])
        if seen and seen["count"] == i + 1 and seen["head"] != head:
            refuse("journal_forked")
    if seen is None and entries:
        refuse("watermark_missing")
    if seen and seen["count"] > len(entries):
        refuse("journal_behind_watermark", "this copy is older than the last confirmed entry")
    return entries, head, len(whole)


class Journal:
    def __init__(self, *, dir: str | Path, watermark: str | Path, faults: Callable[[str], None] = lambda _: None) -> None:
        self._root, self._mark = state_root({"DSI_HOME": str(dir)}), state_root({"DSI_HOME": str(watermark)})
        if self._mark == self._root or self._root in self._mark.parents:
            fail("refused", "watermark_inside_store")
        private_dir(self._root)
        private_dir(self._mark.parent)
        self._file, self._faults = self._root / "journal.jsonl", faults

    def _read(self) -> tuple[list[Any], str, int]:
        return read_journal(self._file, self._mark)

    def _set_mark(self, value: dict[str, Any]) -> None:
        tmp = self._mark.with_name(f"{self._mark.name}.{secrets.token_hex(6)}")
        write_private(tmp, canonical(value).encode())
        os.replace(tmp, self._mark)

    def entries(self) -> list[Any]:
        return self._read()[0]

    def append(self, event: Any, guard: Callable[[list[Any]], Any] = lambda _: True) -> str | None:
        """guard(entries) sees the log under the lock. It raises, or returns False when there is nothing to add."""
        with store_lock(self._root / "writer.lockdb"):
            entries, head, size = self._read()
            body = {"seq": len(entries), "prev": head, "event": event}
            e = {**body, "digest": digest(body)}
            if guard(entries) is False:
                return None
            # The first mark comes before the first entry. A crash between them would otherwise look like a lost mark.
            if not entries and not self._mark.exists():
                self._set_mark({"count": 0, "head": START})
            fd = os.open(self._file, os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, "r+b") as f:
                f.truncate(size)
                f.seek(size)
                f.write(f"{canonical(e)}\n".encode())
                f.flush()
                os.fsync(f.fileno())
            self._faults("appended")
            self._set_mark({"count": len(entries) + 1, "head": e["digest"]})
            return e["digest"]


def write_private(file: Path, data: bytes) -> None:
    """Creates a new owner-only file. An existing one is an error."""
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
