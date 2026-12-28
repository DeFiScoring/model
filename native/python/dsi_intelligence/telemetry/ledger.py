"""Append-only, hash-chained task ledger.

One JSON object per line. Every field is checked against an allowlist of names and shapes, so a prompt, an answer, an
absolute path or a free-text message has no field it could be written to. An event_id seen before with the same content
is a no-op. With other content it is an error.

A SQLite file beside the ledger does two things. Its exclusive lock allows one writer, and the operating system drops the
lock when that process ends. It also stores the last entry, so a ledger that lost its final lines is refused instead of
giving its budget back. Someone who can change both files can still rewrite history: this finds loss and accidents, not a
determined owner of the account.

Both files have the bytes and the tables of the legacy implementation, and each side opens what the other wrote.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, quote, sha256
from ..core.errors import DsiError
from ..core.kit import is_int
from ..core.times import iso
from .jsontext import parse_json

LEDGER_SCHEMA = "dsi.ledger.v1"
KINDS = ("reserve", "settle", "memory_released", "breach", "halt", "resume", "review")
OUTCOMES = ("completed", "failed", "cancelled", "timeout", "halted", "refused", "orphaned")
DECISIONS = ("accepted", "rejected")
_START = "0" * 64

Check = Callable[[Any], bool]


def _text(pattern: str) -> Check:
    found = re.compile(pattern, re.ASCII).fullmatch
    return lambda v: isinstance(v, str) and found(v) is not None


def _or_none(f: Check) -> Check:
    return lambda v: v is None or f(v)


def _one_of(allowed: tuple[str, ...]) -> Check:
    return lambda v: isinstance(v, str) and v in allowed


def _measure(v: Any) -> bool:
    return is_int(v, 0) or (type(v) is float and math.isfinite(v) and v >= 0)


_count: Check = lambda v: is_int(v, 0)
_flag: Check = lambda v: type(v) is bool
_id = _text(r"[A-Za-z0-9][A-Za-z0-9._:@#-]{0,127}(?:/[A-Za-z0-9][A-Za-z0-9._:@#-]{0,127})?")
_code = _text(r"[a-z][a-z0-9_]{0,79}")

FIELDS: dict[str, Check] = {
    "event_id": _id, "kind": _one_of(KINDS), "at": _text(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z"),
    "task_id": _id, "attempt": _count, "span_id": _id, "reservation_id": _id, "owner": _id, "actor": _id,
    "pool": _code, "model_id": _id, "backend": _id, "synthetic": _flag,
    "context_tokens": _count, "tokens_reserved": _count, "tokens_in": _or_none(_count), "tokens_out": _or_none(_count),
    "tokens_charged": _count, "tokens_basis": _one_of(("actual", "reserved", "none")),
    "steps": _count, "wall_reserved_ms": _count, "wall_ms": _measure, "queue_ms": _or_none(_measure), "cold_load_ms": _or_none(_measure),
    "ttft_ms": _or_none(_measure), "decode_ms": _or_none(_measure),
    "shared_bytes": _count, "own_bytes": _count, "peak_bytes": _or_none(_count), "energy_wh": _or_none(_measure),
    "currency": _text(r"[A-Z]{3}"), "review_minutes": _or_none(_measure),
    "outcome": _one_of(OUTCOMES), "decision": _one_of(DECISIONS), "error_code": _or_none(_code), "reason": _code, "limit": _code, "retry": _flag,
}
_ALWAYS = ("event_id", "kind", "at")
_REQUIRED: dict[str, tuple[str, ...]] = {
    "reserve": ("task_id", "attempt", "reservation_id", "pool", "owner", "tokens_reserved", "wall_reserved_ms", "steps", "shared_bytes", "own_bytes"),
    "settle": ("task_id", "attempt", "reservation_id", "outcome", "tokens_charged", "tokens_basis", "wall_ms"),
    "memory_released": ("reservation_id",), "breach": ("task_id", "reason", "limit"), "halt": ("reason",), "resume": ("actor", "reason"),
    "review": ("task_id", "actor", "decision", "review_minutes"),
}
_KIND_OF = {"ledger_unavailable": "unavailable", "ledger_locked": "unavailable", "ledger_corrupt": "drift"}
_FIELD_NAME = re.compile(r"[a-z_]{1,32}")


class LedgerError(DsiError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(_KIND_OF.get(code, "usage"), code, detail)


def validate_event(e: dict[str, Any]) -> None:
    """Names the field, never its value: the value may be what must not be logged."""
    for k, v in e.items():
        check = FIELDS.get(k) if isinstance(k, str) else None
        if check is None:
            raise LedgerError("field_not_allowed", k if isinstance(k, str) and _FIELD_NAME.fullmatch(k) else "unnamed")
        if not check(v):
            raise LedgerError("field_invalid", k)
    for k in (*_ALWAYS, *_REQUIRED.get(e.get("kind", ""), ())):
        if k not in e:
            raise LedgerError("field_missing", k)


def _chain(prev: str, event: dict[str, Any], seq: int) -> str:
    return sha256(f"{prev}{canonical(event)}{seq}")


class _State:
    """What the bytes of a ledger file say. Text after the last newline is an append that a crash cut short."""

    def __init__(self, raw: bytes = b"") -> None:
        self.events: list[dict[str, Any]] = []
        self.hashes: list[str] = []
        self.prev = _START
        lines = raw.split(b"\n")
        self.torn, self.end = lines[-1] != b"", len(raw) - len(lines[-1])
        for i, line in enumerate(lines[:-1]):
            self._read(i, line)

    def _read(self, i: int, line: bytes) -> None:
        try:
            r = parse_json(line.decode("utf-8"))
            event, digest = r["event"], r["hash"]
            good = isinstance(event, dict) and type(r["seq"]) is int and r["seq"] == i and r["prev"] == self.prev and digest == _chain(self.prev, event, i)
        except (ValueError, KeyError, TypeError, RecursionError):
            good = False
        if not good:
            raise LedgerError("ledger_corrupt", f"line {i + 1}")
        validate_event(event)
        self.prev = digest
        self.hashes.append(digest)
        self.events.append(event)


class _Head:
    """The writer lock and the record of the last entry."""

    def __init__(self, file: str) -> None:
        self._db: sqlite3.Connection | None = None
        # Nothing else in this process may open this file: closing any other handle to it would drop the lock of SQLite.
        try:
            self._db = sqlite3.connect(file, timeout=0, isolation_level=None)
            for sql in (
                "PRAGMA busy_timeout = 0", "PRAGMA locking_mode = EXCLUSIVE", "PRAGMA synchronous = FULL", "BEGIN EXCLUSIVE",
                "CREATE TABLE IF NOT EXISTS head (one INTEGER PRIMARY KEY CHECK (one = 1), count INTEGER NOT NULL, hash TEXT NOT NULL)", "COMMIT",
            ):
                self._db.execute(sql).fetchall()
            os.chmod(file, 0o600)
            self.row: tuple[int, str] | None = self._db.execute("SELECT count, hash FROM head").fetchone()
        except (sqlite3.Error, OSError, ValueError) as e:
            self.close()
            busy = (getattr(e, "sqlite_errorcode", None) or 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            raise LedgerError("ledger_locked" if busy else "ledger_unavailable") from None

    def set(self, count: int, digest: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO head VALUES (1, ?, ?)", (count, digest)).fetchall()

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None


def _compare(state: _State, row: tuple[int, str] | None) -> None:
    """A crash between the line and the record leaves the file ahead, which is safe. Behind means that lines are gone."""
    if row is None and state.events:
        raise LedgerError("ledger_corrupt", "no record of the last entry")
    n = row[0] if row else 0
    if len(state.events) < n or (n > 0 and state.hashes[n - 1] != row[1]):
        raise LedgerError("ledger_corrupt", f"expected {n} entries")


def _read_all(io: Any, fd: int) -> bytes:
    parts = []
    while part := io.read(fd, 1 << 20):
        parts.append(part)
    return b"".join(parts)


class Ledger:
    """One writer. Use open_ledger()."""

    def __init__(self, file: str | Path | None, io: Any, now: Callable[[], float]) -> None:
        self._io, self._now = io, now
        self._fd: int | None = None
        self._head: _Head | None = None
        self._broken = False
        state = _State() if file is None else self._open(str(file))
        #: True when the last append of an earlier run was cut short. It was never confirmed, and it is gone now.
        self.recovered_torn_line = state.torn
        self._events, self._prev, self._size = state.events, state.prev, state.end
        self._by_id = {e["event_id"]: e for e in state.events}

    def _open(self, file: str) -> _State:
        self._head = _Head(f"{file}.head")
        try:
            try:
                self._fd = self._io.open(file, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
                state = _State(_read_all(self._io, self._fd))
            except OSError:
                raise LedgerError("ledger_unavailable") from None
            _compare(state, self._head.row)
            if state.torn:
                self._io.ftruncate(self._fd, state.end)
            self._head.set(len(state.events), state.prev)
        except BaseException:
            self.close()
            raise
        return state

    def events(self) -> list[dict[str, Any]]:
        return [dict(e) for e in self._events]

    def available(self) -> bool:
        return not self._broken

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        """Returns {duplicate, event}. A failure to write is final for this handle."""
        if self._broken:
            raise LedgerError("ledger_unavailable")
        e = {"at": iso(self._now()), **event}
        validate_event(e)
        old = self._by_id.get(e["event_id"])
        if old is not None:
            if _without_time(old) != _without_time(e):
                raise LedgerError("event_conflict", e["event_id"])
            return {"duplicate": True, "event": dict(old)}
        seq = len(self._events)
        digest = _chain(self._prev, e, seq)
        if self._fd is not None:
            self._write(seq, digest, e)
        self._events.append(e)
        self._by_id[e["event_id"]] = e
        self._prev = digest
        return {"duplicate": False, "event": dict(e)}

    def _write(self, seq: int, digest: str, e: dict[str, Any]) -> None:
        fields = ",".join(f"{quote(k)}:{canonical(v)}" for k, v in e.items())
        line = f'{{"seq":{seq},"prev":"{self._prev}","hash":"{digest}","event":{{{fields}}}}}\n'.encode()
        try:
            # A full disk can write part of a line without an error, so count the bytes.
            done = 0
            while done < len(line):
                n = self._io.write(self._fd, line[done:])
                if not n or n < 0:
                    raise OSError("short write")
                done += n
            self._io.fsync(self._fd)
            self._head.set(seq + 1, digest)
        except (OSError, sqlite3.Error):
            # Disk full or gone. Drop a half-written line and take no more events. The next open drops what is left of it.
            self._broken = True
            try:
                self._io.ftruncate(self._fd, self._size)
            except OSError:
                pass
            raise LedgerError("ledger_unavailable") from None
        self._size += len(line)

    def close(self) -> None:
        if self._fd is not None:
            self._io.close(self._fd)
            self._fd = None
            self._broken = True
        if self._head is not None:
            self._head.close()
            self._head = None


def _without_time(e: dict[str, Any]) -> str:
    return canonical({k: v for k, v in e.items() if k != "at"})


def open_ledger(*, file: str | Path | None = None, io: Any = os, now: Callable[[], float] = lambda: time.time() * 1000) -> Ledger:
    """Without a file the ledger lives in memory. io has the functions of `os`, so that a test can make the disk fail."""
    return Ledger(file, io, now)


def read_ledger(file: str | Path) -> list[dict[str, Any]]:
    """The checked events of a ledger that nobody uses. It takes no lock and changes nothing, not even an unfinished line."""
    try:
        state = _State(Path(file).read_bytes())
        # SQLite may have to repair its file after a crash, so it gets a copy.
        with tempfile.TemporaryDirectory() as folder:
            mine = Path(folder) / "head"
            for end in ("", "-journal"):
                if Path(f"{file}.head{end}").exists():
                    shutil.copyfile(f"{file}.head{end}", f"{mine}{end}")
            row = None
            if mine.exists():
                with closing(sqlite3.connect(mine)) as db:
                    # A crash can come before the table.
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'head'").fetchone():
                        row = db.execute("SELECT count, hash FROM head").fetchone()
    except (OSError, sqlite3.Error):
        raise LedgerError("ledger_unavailable") from None
    _compare(state, row)
    return state.events
