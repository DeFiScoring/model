"""The report of one run as files that nobody changes, named by the digest over all of them."""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import stat
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.cancel import CancelToken
from ..core.canonical import canonical, sha256
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from .calculation import MAX_OUTPUT
from .request import MAX_COHORT

Json = dict[str, Any]
Files = Mapping[str, bytes]
SCHEMA = "dsi.workflow-bundle.v1"
MANIFEST = "manifest.json"
_ALWAYS = frozenset({"request.json", "cohort.json", "record.json", "report.json", "evidence.json", "receipts.json", "evaluation-request.json"})
NAMES = _ALWAYS | {"calculation.ndjson", "specialist.json"}
CHUNK = 64 * 1024
_MAX_MANIFEST = 8 * 1024  # At most nine fixed names and one digest and byte count per entry.
# The request has a 1 MiB CLI cap. Derived JSON can include a calculation's figures or a
# recorded answer. Give it the calculator's output budget per member.
_LIMITS = {**dict.fromkeys(NAMES, MAX_OUTPUT), "request.json": 1024 * 1024, "cohort.json": MAX_COHORT}


@dataclass(frozen=True)
class Snapshot:
    files: dict[str, bytes]
    entries: dict[str, Json]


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
    if not _ALWAYS <= files.keys() <= NAMES:
        fail("drift", "bundle_changed", "member_set")
    if any(len(value) > _LIMITS[name] for name, value in files.items()):
        fail("refused", "bundle_too_large")
    id = bundle_id(files)
    if (root / id).exists():
        read_selected(root, id, ())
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
            read_selected(root, id, ())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return id


def read(root: Path, id: str) -> dict[str, bytes]:
    """Every file of a bundle, or a refusal when one byte, one file or the name differs."""
    return read_selected(root, id, NAMES).files


def _signature(s: os.stat_result) -> tuple[int, ...]:
    return (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _member(dirfd: int, name: str) -> os.stat_result:
    found = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
    if not stat.S_ISREG(found.st_mode):
        fail("drift", "bundle_changed", "member_type")
    return found


def _stream(
    dirfd: int, name: str, expected: os.stat_result, *, retain: bool, signal: CancelToken | None,
) -> tuple[bytes, str]:
    h, count = hashlib.sha256(), 0
    kept = bytearray() if retain else None
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirfd)
    try:
        if _signature(os.fstat(fd)) != _signature(expected):
            fail("drift", "bundle_changed", "member_replaced")
        while True:
            if signal is not None and signal.cancelled:
                fail("failed", "bundle_verification_cancelled")
            block = os.read(fd, min(CHUNK, expected.st_size - count + 1))
            if not block:
                break
            count += len(block)
            if count > expected.st_size:
                fail("drift", "bundle_changed", "member_grew")
            h.update(block)
            if kept is not None:
                kept.extend(block)
        if count != expected.st_size or _signature(os.fstat(fd)) != _signature(expected):
            fail("drift", "bundle_changed", "member_changed")
    finally:
        os.close(fd)
    return bytes(kept) if kept is not None else b"", h.hexdigest()


def _manifest(dirfd: int, id: str, info: os.stat_result, signal: CancelToken | None) -> dict[str, Json]:
    if info.st_size > _MAX_MANIFEST:
        fail("refused", "bundle_too_large", "manifest")
    listed, sha = _stream(dirfd, MANIFEST, info, retain=True, signal=signal)
    if sha != id:
        fail("drift", "bundle_changed", "manifest_digest")
    try:
        m = parse(listed)
    except DsiError:
        fail("drift", "bundle_changed", "manifest_invalid")
    entries = m["files"] if has_exactly(m, ["schema", "files"]) and m["schema"] == SCHEMA else None
    if not isinstance(entries, dict) or not _ALWAYS <= entries.keys() <= NAMES:
        fail("drift", "bundle_changed", "manifest_entries")
    for name, e in entries.items():
        if not has_exactly(e, ["sha256", "bytes"]) or not is_int(e["bytes"], 0) or not is_digest(e["sha256"]):
            fail("drift", "bundle_changed", "manifest_member")
        if e["bytes"] > _LIMITS[name]:
            fail("refused", "bundle_too_large", "member")
    if listed != as_bytes(m):
        fail("drift", "bundle_changed", "manifest_noncanonical")
    return entries


def read_selected(root: Path, id: str, names: Collection[str], *, signal: CancelToken | None = None) -> Snapshot:
    """Verify every member on one directory handle and retain only the selected payloads."""
    if not is_digest(id):
        fail("usage", "invalid_bundle_id")
    if not NAMES.issuperset(names):
        fail("usage", "invalid_bundle_members")
    path = root / id
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        fail("unavailable", "bundle_not_found")
    try:
        start = _signature(os.fstat(fd))
        marks = {MANIFEST: _member(fd, MANIFEST)}
        entries = _manifest(fd, id, marks[MANIFEST], signal)
        wanted = {*entries, MANIFEST}
        with os.scandir(fd) as actual:
            for entry in actual:
                if entry.name not in wanted:
                    fail("drift", "bundle_changed", "unexpected_member")
        for name, e in entries.items():
            marks[name] = info = _member(fd, name)
            if info.st_size != e["bytes"]:
                fail("drift", "bundle_changed", "member_length")
        files = {}
        for name, e in entries.items():
            retain = name in names
            data, sha = _stream(fd, name, marks[name], retain=retain, signal=signal)
            if sha != e["sha256"]:
                fail("drift", "bundle_changed", "member_digest")
            if retain:
                files[name] = data
        if signal is not None and signal.cancelled:
            fail("failed", "bundle_verification_cancelled")
        if start != _signature(os.stat(path, follow_symlinks=False)) or any(
            _signature(info) != _signature(_member(fd, name)) for name, info in marks.items()
        ):
            fail("drift", "bundle_changed", "snapshot_changed")
    except MemoryError:
        fail("unavailable", "bundle_memory_exhausted")
    except FileNotFoundError:
        fail("drift", "bundle_changed", "missing_member")
    except OSError:
        fail("drift", "bundle_changed", "unreadable_member")
    finally:
        os.close(fd)
    return Snapshot(files, entries)
