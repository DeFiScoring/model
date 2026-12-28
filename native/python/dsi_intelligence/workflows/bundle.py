"""The report of one run as files that nobody changes, named by the digest over all of them."""

from __future__ import annotations

import os
import secrets
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, loads, sha256
from ..core.errors import fail
from ..core.kit import has_exactly, is_digest, is_int

Json = dict[str, Any]
Files = Mapping[str, bytes]
SCHEMA = "dsi.workflow-bundle.v1"
MANIFEST = "manifest.json"
_ALWAYS = frozenset({"request.json", "cohort.json", "record.json", "report.json", "evidence.json", "receipts.json", "evaluation-request.json"})
NAMES = _ALWAYS | {"calculation.ndjson", "specialist.json"}


def as_bytes(value: Any) -> bytes:
    return canonical(value).encode() + b"\n"


def manifest_of(files: Files) -> bytes:
    return as_bytes({"schema": SCHEMA, "files": {n: {"sha256": sha256(files[n]), "bytes": len(files[n])} for n in sorted(files)}})


def bundle_id(files: Files) -> str:
    return sha256(manifest_of(files))


def _write(file: Path, data: bytes) -> None:
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def save(root: Path, files: Files) -> str:
    """Writes a bundle whole or not at all. The same bundle again changes nothing."""
    id = bundle_id(files)
    if (root / id).exists():
        read(root, id)
        return id
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = root / f".new-{secrets.token_hex(8)}"
    tmp.mkdir(mode=0o700)
    try:
        for name, data in {**files, MANIFEST: manifest_of(files)}.items():
            _write(tmp / name, data)
        try:
            os.rename(tmp, root / id)
        except OSError:
            # Another process may have written the same bundle meanwhile.
            read(root, id)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return id


def read(root: Path, id: str) -> dict[str, bytes]:
    """Every file of a bundle, or a refusal when one byte, one file or the name differs."""
    if not is_digest(id):
        fail("usage", "invalid_bundle_id")
    dir = root / id
    try:
        found = {f.name: f.read_bytes() for f in dir.iterdir() if f.is_file() and not f.is_symlink()}
        whole = len(found) == len(list(dir.iterdir()))
    except OSError:
        fail("unavailable", "bundle_not_found")
    listed = found.pop(MANIFEST, b"")
    if not whole or sha256(listed) != id:
        fail("drift", "bundle_changed")
    m = loads(listed)
    entries = m["files"] if has_exactly(m, ["schema", "files"]) and m["schema"] == SCHEMA else None
    if not isinstance(entries, dict) or not _ALWAYS <= entries.keys() <= NAMES or entries.keys() != found.keys():
        fail("drift", "bundle_changed")
    for name, e in entries.items():
        if not has_exactly(e, ["sha256", "bytes"]) or not is_int(e["bytes"], 0) or e["bytes"] != len(found[name]) or e["sha256"] != sha256(found[name]):
            fail("drift", "bundle_changed")
    return found
