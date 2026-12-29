"""Append-only, hash-chained log in a private directory.

Its length and head are also kept in a watermark file outside the directory, so a restored backup is recognised as old and
refused. The bytes are those of the legacy journal, so an existing store opens unchanged.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .canonical import canonical, digest, loads
from .errors import fail, refuse
from .lock import store_lock
from .state import private_dir, state_root

START = "0" * 64
MAX_BATCH = 2048


def read_journal(file: Path, mark: Path) -> tuple[list[Any], str, int]:
    """(events, digest of the last one, length of the confirmed bytes), checked against the watermark. It writes nothing."""
    seen = loads(mark.read_bytes()) if mark.exists() else None
    entries, head, size = [], START, 0
    try:
        source = file.open("rb")
    except FileNotFoundError:
        source = None
    if source is not None:
        with source:
            for line in source:
                # The last line has no effect until its newline has been written.
                if not line.endswith(b"\n"):
                    break
                event, head = _checked_line(line, len(entries), head)
                entries.append(event)
                size += len(line)
                if seen and seen["count"] == len(entries) and seen["head"] != head:
                    refuse("journal_forked")
    if seen is None and entries:
        refuse("watermark_missing")
    if seen and seen["count"] > len(entries):
        refuse("journal_behind_watermark", "this copy is older than the last confirmed entry")
    return entries, head, size


def _checked_line(line: bytes, seq: int, head: str) -> tuple[Any, str]:
    try:
        e = loads(line[:-1].decode("utf-8"))
        good = e["seq"] == seq and e["prev"] == head and digest({k: e[k] for k in ("seq", "prev", "event")}) == e["digest"]
    except (ValueError, KeyError, TypeError):
        good = False
    if not good:
        refuse("journal_corrupt")
    return e["event"], e["digest"]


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
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(canonical(value).encode())
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._mark)
            _sync_dir(self._mark.parent)
        finally:
            tmp.unlink(missing_ok=True)

    def entries(self) -> list[Any]:
        return self._read()[0]

    def append(self, event: Any, guard: Callable[[list[Any]], Any] = lambda _: True) -> str | None:
        """guard(entries) sees the log under the lock. It raises, or returns False when there is nothing to add."""
        added = self._append(lambda entries: [] if guard(entries) is False else [event], batch=False)
        return added[0] if added else None

    def append_batch(self, plan: Callable[[list[Any]], Sequence[Any]]) -> list[str]:
        """Plan at most MAX_BATCH events against one verified prefix under the writer lock.

        On interruption, a retry plans against any intact newline-terminated prefix. A partial line has no effect.
        The planner must compare events with existing state so retries can be idempotent.
        """
        return self._append(plan, batch=True)

    def _append(self, plan: Callable[[list[Any]], Sequence[Any]], *, batch: bool) -> list[str]:
        with store_lock(self._root / "writer.lockdb"):
            entries, head, size = self._read()
            count = len(entries)
            planned = plan(entries)
            if len(planned) > MAX_BATCH:
                refuse("journal_batch_too_large")
            rows, added = [], []
            for event in planned:
                body = {"seq": count + len(rows), "prev": head, "event": event}
                head = digest(body)
                rows.append(f"{canonical({**body, 'digest': head})}\n".encode())
                added.append(head)
            if not rows:
                # A retry may find all its effects in the unmarked, complete prefix left by the previous writer.
                if count and loads(self._mark.read_bytes())["count"] < count:
                    with self._file.open("rb") as f:
                        os.fsync(f.fileno())
                    _sync_dir(self._root)
                    self._set_mark({"count": count, "head": head})
                return []
            if batch:
                self._faults("before_write")
            # The first mark comes before the first entry. A crash between them would otherwise look like a lost mark.
            if not count and not self._mark.exists():
                self._set_mark({"count": 0, "head": START})
            created = not self._file.exists()
            fd = os.open(self._file, os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, "r+b") as f:
                f.truncate(size)
                f.seek(size)
                for row in rows:
                    f.write(row)
                    if batch:
                        self._faults("line_written")
                f.flush()
                os.fsync(f.fileno())
            if created:
                _sync_dir(self._root)
            self._faults("appended")
            self._set_mark({"count": count + len(rows), "head": head})
            return added


def _sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_private(file: Path, data: bytes) -> None:
    """Creates a new owner-only file. An existing one is an error."""
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(data)
