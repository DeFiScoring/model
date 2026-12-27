"""The research store after a crash, and who may read its files."""

from __future__ import annotations

import os
from pathlib import Path

from intake.intake_support import killed_writer, load, one, refused, texts

from dsi_intelligence.intake.store import open_store


def test_a_killed_writer_does_not_block_the_next_import(tmp_path: Path) -> None:
    store = open_store(tmp_path / "store")
    load(store, one("a.md", "first"))
    killed_writer(store.root / "writer.lockdb")
    assert load(store, one("b.md", "second"), id="syn-2")["added"] == 1
    assert texts(store) == ["first", "second"]


def test_an_import_inside_an_import_is_refused_and_every_file_is_private(tmp_path: Path) -> None:
    store = open_store(tmp_path / "store")
    with refused("store_locked"):
        store.with_lock(lambda: load(open_store(store.root), one("a.md", "x")))
    load(store, one("a.md", "x"))
    assert os.stat(store.root).st_mode & 0o077 == 0
    for base, dirs, files in os.walk(store.root):
        # The lock file is always empty, and its folder is closed.
        for name in {*dirs, *files} - {"writer.lockdb"}:
            assert os.stat(Path(base) / name).st_mode & 0o077 == 0, name
