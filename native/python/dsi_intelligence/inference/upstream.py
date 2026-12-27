"""Reads pinned website modules, and only the ones a person has approved.

Every requested file, and every local file it imports, must pass the import gate and match the compat lock. The bytes come
from Git objects, so a dirty or moved checkout cannot change them. The gate refuses every file today.

The website modules are JavaScript. The legacy runtime could import approved ones. This runtime cannot, so load_upstream()
refuses even after an approval, and the gateway runs on ports.py.
"""

from __future__ import annotations

import posixpath
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from ..core.canonical import sha256
from ..core.errors import fail
from ..core.git import read_blobs
from ..core.jsre import js
from ._gate import import_gate

ENTRY_POINTS = {"runtime": "tools/intel/runtime/runtime.mjs", "routing": "tools/intel/lib/routing.js"}
_IMPORT = js(r"""(?:^|\n)\s*(?:import|export)\s(?:[^;'"]*?from\s*)?["'](\.[^"']+)["']""")


def approved_files(
    names: Sequence[str], *, repo: str | Path | None, lock: dict[str, Any], reviews: dict[str, Any], at: str, drifted_paths: Sequence[str] | None = None
) -> dict[str, bytes]:
    """path -> bytes of the entry points and everything they import. One refused file refuses all of them.

    Without drifted_paths nobody compared the revisions, so everything is refused.
    """
    if not repo:
        fail("unavailable", "website_clone_required")
    files: dict[str, bytes] = {}
    todo = [ENTRY_POINTS.get(n) or fail("usage", "unknown_entry_point") for n in names]
    while todo:
        file = todo.pop()
        if file in files:
            continue
        verdict = import_gate(lock, reviews, file, at=at, drifted_paths=drifted_paths)
        if not verdict["allowed"]:
            fail("refused", "upstream_import_refused", f"{file} {verdict['reason']}")
        artifact = lock["artifacts"][file]
        data = read_blobs(repo, [artifact["blob"]])[artifact["blob"]]
        if sha256(data) != artifact["sha256"]:
            fail("drift", "upstream_bytes_changed", file)
        files[file] = data
        if file.endswith((".js", ".mjs")):
            todo += [posixpath.normpath(posixpath.join(posixpath.dirname(file), m[1])) for m in _IMPORT.finditer(data.decode("utf-8", "replace"))]
    return files


async def load_upstream(
    names: Sequence[str], *, repo: str | Path | None, lock: dict[str, Any], reviews: dict[str, Any], at: str, drifted_paths: Sequence[str] | None = None
) -> NoReturn:
    """Always refuses: first for a missing approval or other bytes, and at last because no JavaScript runs here."""
    approved_files(names, repo=repo, lock=lock, reviews=reviews, at=at, drifted_paths=drifted_paths)
    fail("unavailable", "upstream_is_javascript", "an approved website module cannot run in this runtime")
