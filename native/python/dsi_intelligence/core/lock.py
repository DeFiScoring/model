"""One writer per store. The lock belongs to the operating system, through the file lock of SQLite.

It ends with the process that holds it, so a killed writer blocks nobody. The file stays and holds no data. The legacy
implementation takes the same lock on the same file, so both can never write to one store at once.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .errors import refuse


@contextmanager
def store_lock(file: str | Path) -> Iterator[None]:
    db = sqlite3.connect(str(file), timeout=0, isolation_level=None)
    try:
        try:
            db.execute("PRAGMA journal_mode = MEMORY").fetchall()
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.DatabaseError as e:
            if getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
                refuse("store_locked", "another writer is active")
            if getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_NOTADB:
                refuse("store_lock_damaged", "delete the lock file while no writer runs")
            raise
        yield
    finally:
        db.close()
