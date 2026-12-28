"""Private content-addressed store, outside every Git checkout.

    objects/<hh>/<sha256>      original bytes and extracted text, write once
    snapshots/<digest>.json    one immutable result for each imported manifest
    index.json                 the only mutable file, replaced by one rename

An import becomes visible when the index is renamed. A crash before that leaves objects that nothing refers to. The next run
reuses or sweeps them. The legacy implementation reads and writes the same files.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, sha256
from ..core.errors import fail, refuse
from ..core.journal import write_private
from ..core.kit import is_digest
from ..core.lock import store_lock
from ..core.state import private_dir, state_root
from .jstext import parse_json


class Store:
    def __init__(self, dir: str | Path, *, watermark: str | Path | None = None, faults: Callable[[str], object] = lambda _: None) -> None:
        if not os.path.isabs(dir):
            refuse("store_path", "absolute path required")
        self.root = state_root({"DSI_HOME": str(dir)})
        self._mark = None if watermark is None else state_root({"DSI_HOME": str(watermark)})
        if self._mark is not None and self.root in (self._mark, *self._mark.parents):
            fail("refused", "watermark_inside_store")
        self._faults = faults
        for d in ("objects", "snapshots", "staging"):
            private_dir(self.root / d)

    def _file_of(self, digest: str) -> Path:
        if not is_digest(digest):
            refuse("object_digest")
        return self.root / "objects" / digest[:2] / digest

    def _write_atomic(self, file: Path, data: bytes) -> None:
        tmp = self.root / "staging" / secrets.token_hex(12)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        private_dir(file.parent)
        os.replace(tmp, file)

    def read_object(self, digest: str) -> bytes:
        try:
            data = self._file_of(digest).read_bytes()
        except FileNotFoundError:
            refuse("object_missing")
        if sha256(data) != digest:
            refuse("object_corrupt")
        return data

    def put_object(self, data: bytes) -> dict[str, Any]:
        digest = sha256(data)
        file = self._file_of(digest)
        if file.exists():
            self.read_object(digest)
            return {"digest": digest, "created": False}
        self._faults("object")
        self._write_atomic(file, data)
        return {"digest": digest, "created": True}

    def load_index(self) -> dict[str, Any]:
        return read_index(self.root)

    def commit_index(self, body: dict[str, Any]) -> None:
        self._faults("commit")
        parts = {k: canonical({k: v})[1:-1] for k, v in body.items()}
        join = lambda p: "{" + ",".join(p[k] for k in sorted(p)) + "}"
        digest = sha256(join(parts))
        old = None if self._mark is None else index_digest(self.root)
        # A crash after the first mark leaves both digests. Then the check cannot say which of the two is the newest.
        self._set_mark({"index": old, "next": digest})
        self._write_atomic(self.root / "index.json", join({**parts, "digest": f'"digest":"{digest}"'}).encode())
        self._faults("renamed")
        self._set_mark({"index": digest, "next": None})

    def _set_mark(self, value: dict[str, Any]) -> None:
        if self._mark is None:
            return
        private_dir(self._mark.parent)
        tmp = self._mark.with_name(f"{self._mark.name}.{secrets.token_hex(6)}")
        write_private(tmp, canonical(value).encode())
        os.replace(tmp, self._mark)

    def save_snapshot(self, id: str, body: dict[str, Any]) -> None:
        self._faults("snapshot")
        self._write_atomic(self.root / "snapshots" / f"{id}.json", canonical(body).encode())

    def read_snapshot(self, id: str) -> dict[str, Any]:
        return parse_json((self.root / "snapshots" / f"{id}.json").read_text("utf-8"))

    def with_lock[T](self, work: Callable[[], T]) -> T:
        with store_lock(self.root / "writer.lockdb"):
            return work()

    def sweep(self) -> None:
        for f in (self.root / "staging").iterdir():
            f.unlink(missing_ok=True)


def read_index(root: Path) -> dict[str, Any]:
    return _read(root)[0]


def index_digest(root: Path) -> str | None:
    """The digest that index.json carries, checked against its content. None without an index."""
    return _read(root)[1]


def _read(root: Path) -> tuple[dict[str, Any], str | None]:
    try:
        raw = (root / "index.json").read_bytes()
    except FileNotFoundError:
        return {"schema": "dsi.intake-index.v1", "version": 1, "snapshots": [], "records": {}, "aliases": []}, None
    try:
        body = parse_json(raw.decode("utf-8", "replace"))
    except ValueError:
        body = None
    digest = body.pop("digest", None) if isinstance(body, dict) else None
    if not isinstance(digest, str) or not (_is_canonical_with(raw, digest) or sha256(canonical(body)) == digest):
        refuse("index_corrupt")
    return body, digest


def _is_canonical_with(raw: bytes, digest: str) -> bool:
    """True when the file is the canonical text of its content plus this digest. It spares writing the whole index out again.

    A file in another layout is still valid. Then the caller compares the content.
    """
    member = f'"digest":"{digest}",'.encode()
    return raw.count(member) == 1 and sha256(raw.replace(member, b"")) == digest


def open_store(dir: str | Path, *, watermark: str | Path | None = None, faults: Callable[[str], object] = lambda _: None) -> Store:
    """dir is store_dir("research") in use. Links are resolved first, and a path inside a checkout is refused.

    watermark: a file outside dir that names the newest index. Everything that imports into the same store has to pass it.
    """
    return Store(dir, watermark=watermark, faults=faults)
