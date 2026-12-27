"""Read-only capture of a workbook or folder into a private snapshot.

This module holds no credentials and makes no request. The caller supplies a port backed by a separately authorized read-only
exporter, or by an XLSX file that the owner downloaded. Only the named read methods are ever called.
"""

from __future__ import annotations

import hashlib
import hmac
import unicodedata
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from ...core.canonical import digest as digest_of
from ...core.canonical import u16, utf8
from ...core.errors import refuse
from ...core.times import is_utc
from ..jstext import trim
from ..parsers.ooxml import col_name

SNAPSHOT_SCHEMA = "dsi.drive-snapshot.v1"
ACCESS_CLASSES = ("programme-internal", "restricted", "withheld", "public")
Record = dict[str, Any]


class WorkbookPort(Protocol):
    async def revision(self) -> str: ...
    async def modified_at(self) -> str | None: ...
    async def tab_count(self) -> int: ...
    async def list_tabs(self, token: str | None) -> Record:
        """{tabs: [{tab_id, title, index, hidden}], next}"""
    async def read_tab(self, tab_id: str) -> Record:
        """{rows: [{r, cells: [{c, v, f, t}]}], complete}"""


class FolderPort(Protocol):
    async def list_children(self, folder_id: str, token: str | None) -> Record:
        """{items: [{id, name, kind, mime, revision, modified_at, bytes, sha256}], next}"""


def source_key(hmac_key: bytes, id: str) -> str:
    """Opaque, stable key for a Drive object. The HMAC key stays in the private store, so a known ID cannot be confirmed from a key."""
    if not isinstance(hmac_key, bytes | bytearray) or len(hmac_key) < 32:
        refuse("source_key_secret", "a private key of 32 bytes or more is required")
    return f"src_{hmac.new(hmac_key, utf8(f'dsi-source{chr(0)}{id}'), hashlib.sha256).hexdigest()[:32]}"


def describe_tab(tab: Record, rows: list[Record]) -> Record:
    """Typed header, value digest and formula digest of one tab, each separate."""
    body = rows[1:]
    types: dict[int, set[str]] = {}
    for r in body:
        for c in r["cells"]:
            types.setdefault(c["c"], set()).add(c["t"] if c["f"] is None else "formula")
    header = [
        {"column": col_name(c["c"]), "name": trim(unicodedata.normalize("NFC", c["v"])), "types": sorted(types.get(c["c"], ()), key=u16)}
        for c in (rows[0]["cells"] if rows else [])
    ]
    cells = [(r["r"], c["c"], c["v"], c["f"]) for r in rows for c in r["cells"]]
    formulas = [(r, c, f) for r, c, _, f in cells if f is not None]
    width = max([1, *(r["cells"][-1]["c"] for r in rows if r["cells"])])
    return {
        "tab_id": tab.get("tab_id"), "title": tab["title"], "index": tab["index"], "hidden": tab.get("hidden", False),
        "range": f"A1:{col_name(width)}{rows[-1]['r']}" if rows else None,
        "header": header, "header_digest": digest_of([h["name"] for h in header]), "header_types_digest": digest_of(header),
        "values_digest": digest_of([(r, c, v) for r, c, v, _ in cells]), "formulas_digest": digest_of(formulas), "formula_count": len(formulas),
        "data_rows": sum(any(trim(c["v"]) for c in r["cells"]) for r in body),
    }


async def _pages(read: Callable[[str | None], Awaitable[Any]], limit: int, code: str) -> list[Record]:
    out: list[Record] = []
    seen: set[str] = set()
    token: str | None = None
    for _ in range(limit):
        p = await read(token)
        if not isinstance(p, dict) or not isinstance(p.get("items"), list):
            refuse(code, "malformed page")
        out += p["items"]
        token = p.get("next")
        if token is None:
            return out
        if token in seen:
            refuse(code, "page token repeated")
        seen.add(token)
    refuse(code, "page limit reached before the end")


async def capture_workbook(
    port: WorkbookPort, *, source_key: str, captured_at: str, access_class: str = "programme-internal", parent_key: str | None = None, max_pages: int = 100,
) -> Record:
    """Captures every tab, then proves that nothing moved while reading. Returns {snapshot, rows: index -> rows}."""
    if not is_utc(captured_at):
        refuse("captured_at", "UTC time required")
    if access_class not in ACCESS_CLASSES:
        refuse("access_class")

    async def page(token: str | None) -> Record:
        p = await port.list_tabs(token) or {}
        return {"items": p.get("tabs"), "next": p.get("next")}

    listed = lambda: _pages(page, max_pages, "partial_snapshot")
    revision, modified_at, tabs = await port.revision(), await port.modified_at(), await listed()
    if await port.tab_count() != len(tabs):
        refuse("partial_snapshot", "tab count differs from the tabs listed")
    described, rows = [], {}
    for t in tabs:
        r = await port.read_tab(t["title"] if t.get("tab_id") is None else t["tab_id"])
        if not isinstance(r, dict) or r.get("complete") is not True or not isinstance(r.get("rows"), list):
            refuse("partial_snapshot", "a tab was not read to the end")
        described.append(describe_tab(t, r["rows"]))
        rows[t["index"]] = r["rows"]
    if await port.revision() != revision or digest_of(await listed()) != digest_of(tabs):
        refuse("mixed_snapshot", "the workbook changed during the read")
    body = {
        "schema": SNAPSHOT_SCHEMA, "version": 1, "kind": "workbook", "source_key": source_key, "revision": revision, "modified_at": modified_at,
        "access_class": access_class, "parent_key": parent_key, "tab_count": len(described), "tabs": described,
    }
    # captured_at is outside the content digest: the same bytes read twice are one snapshot.
    return {"snapshot": {**body, "content_digest": digest_of(body), "captured_at": captured_at}, "rows": rows}


class _XlsxPort:
    def __init__(self, tabs: list[Record], digest: str, modified_at: str | None) -> None:
        self._tabs, self._digest, self._modified_at = tabs, digest, modified_at
        self._by_title = {t["title"]: t for t in tabs}

    async def revision(self) -> str:
        return self._digest

    async def modified_at(self) -> str | None:
        return self._modified_at

    async def tab_count(self) -> int:
        return len(self._tabs)

    async def list_tabs(self, token: str | None) -> Record:
        # sheetId is reassigned by an export, so it is not an identity. Titles are, and renames need review.
        return {"tabs": [{"tab_id": None, **{k: t[k] for k in ("title", "index", "hidden")}} for t in self._tabs], "next": None}

    async def read_tab(self, tab_id: str) -> Record:
        tab = self._by_title.get(tab_id)
        return {"rows": tab["rows"] if tab else [], "complete": tab is not None}


def xlsx_port(*, tabs: list[Record], digest: str, modified_at: str | None) -> WorkbookPort:
    """Port over an XLSX that the owner downloaded, already parsed by intake/restricted.py."""
    if any("title" not in t for t in tabs):
        refuse("ooxml_malformed", "a sheet has no name")
    return _XlsxPort(tabs, digest, modified_at)


async def capture_folder(
    port: FolderPort, root_id: str, *, hmac_key: bytes, captured_at: str, classify: Callable[[Record], str] = lambda _: "programme-internal",
    max_depth: int = 12, max_pages: int = 200,
) -> Record:
    """Inventory of a folder tree. Listing it twice detects an edit in between."""
    if not is_utc(captured_at):
        refuse("captured_at", "UTC time required")

    async def walk() -> list[Record]:
        out: list[Record] = []
        seen, queue = {root_id}, deque([(root_id, [])])
        while queue:
            id, lineage = queue.popleft()
            if len(lineage) > max_depth:
                refuse("partial_snapshot", "folder depth limit")
            parent = source_key(hmac_key, id)
            for f in await _pages(lambda token, folder=id: port.list_children(folder, token), max_pages, "partial_snapshot"):
                out.append({
                    "source_key": source_key(hmac_key, f["id"]), "name": f["name"], "kind": f["kind"],
                    **{k: f.get(k) for k in ("mime", "revision", "modified_at", "bytes", "sha256")}, "parent_key": parent, "lineage": [*lineage, parent],
                })
                if f["kind"] == "folder" and f["id"] not in seen:
                    seen.add(f["id"])
                    queue.append((f["id"], [*lineage, parent]))
        return sorted(out, key=lambda f: f["source_key"] + f["parent_key"])

    first = await walk()
    if digest_of(await walk()) != digest_of(first):
        refuse("mixed_snapshot", "the folder changed during the read")
    files = []
    for f in first:
        access_class = classify(f)
        if access_class not in ACCESS_CLASSES:
            refuse("access_class")
        files.append({**f, "access_class": access_class})
    body = {
        "schema": SNAPSHOT_SCHEMA, "version": 1, "kind": "folder", "root_key": source_key(hmac_key, root_id), "file_count": len(files), "files": files,
    }
    return {**body, "content_digest": digest_of(body), "captured_at": captured_at}
