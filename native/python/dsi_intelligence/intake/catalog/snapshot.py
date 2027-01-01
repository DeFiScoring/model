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
from ...core.kit import is_digest
from ...core.times import is_utc
from ..jstext import trim
from ..parsers.ooxml import col_name

SNAPSHOT_SCHEMA = "dsi.drive-snapshot.v1"
ACCESS_CLASSES = ("programme-internal", "restricted", "withheld", "public")
MAX_FOLDER_ITEMS = 10_000
Record = dict[str, Any]


def export_revision(file: Record) -> str | None:
    """The provider revision stays private. Use the export digest only when the provider has no revision."""
    if file["revision"] is None:
        return file["sha256"]
    return digest_of({"source_key": file["source_key"], "revision": file["revision"]})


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


def _label(value: Any, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and bool(trim(value))


async def _pages(read: Callable[[str | None], Awaitable[Any]], limit: int, code: str, *, max_items: int) -> list[Record]:
    out: list[Record] = []
    seen: set[str] = set()
    token: str | None = None
    for _ in range(limit):
        p = await read(token)
        if not isinstance(p, dict) or not isinstance(p.get("items"), list) or "next" not in p or p.get("complete") is False:
            refuse(code, "malformed page")
        if len(out) + len(p["items"]) > max_items or any(not isinstance(item, dict) for item in p["items"]):
            refuse(code, "invalid or excessive page items")
        out += p["items"]
        token = p.get("next")
        if token is None:
            return out
        if not _label(token, 4096) or token in seen:
            refuse(code, "invalid or repeated page token")
        seen.add(token)
    refuse(code, "page limit reached before the end")


def _tab_address(tab: Record) -> str:
    title, address = tab.get("title"), tab.get("tab_id")
    if (
        not _label(title, 1024) or (address is not None and not _label(address, 512))
        or type(tab.get("index")) is not int or tab["index"] < 0 or type(tab.get("hidden", False)) is not bool
    ):
        refuse("partial_snapshot", "invalid tab metadata")
    return title if address is None else address


def _check_rows(rows: list[Any]) -> None:
    last_row = 0
    for row in rows:
        if not isinstance(row, dict) or type(row.get("r")) is not int or not last_row < row["r"] <= 1_048_576 or not isinstance(row.get("cells"), list):
            refuse("partial_snapshot", "invalid row order or metadata")
        last_row, last_column = row["r"], 0
        for cell in row["cells"]:
            if (
                not isinstance(cell, dict) or type(cell.get("c")) is not int or not last_column < cell["c"] <= 16_384
                or not isinstance(cell.get("v"), str) or not _label(cell.get("t"), 32)
                or "f" not in cell or (cell["f"] is not None and not isinstance(cell["f"], str))
            ):
                refuse("partial_snapshot", "invalid cell order or metadata")
            last_column = cell["c"]


async def capture_workbook(
    port: WorkbookPort, *, source_key: str, captured_at: str, access_class: str = "programme-internal", parent_key: str | None = None, max_pages: int = 100,
) -> Record:
    """Captures every tab, then proves that nothing moved while reading. Returns {snapshot, rows: index -> rows}."""
    if not is_utc(captured_at):
        refuse("captured_at", "UTC time required")
    if access_class not in ACCESS_CLASSES:
        refuse("access_class")

    async def page(token: str | None) -> Record:
        p = await port.list_tabs(token)
        if not isinstance(p, dict) or "next" not in p:
            refuse("partial_snapshot", "malformed tab page")
        return {**p, "items": p.get("tabs")}

    listed = lambda: _pages(page, max_pages, "partial_snapshot", max_items=1_000)
    revision, modified_at, tabs = await port.revision(), await port.modified_at(), await listed()
    count = await port.tab_count()
    if type(count) is not int or count != len(tabs) or not _label(revision, 512) or (modified_at is not None and not is_utc(modified_at)):
        refuse("partial_snapshot", "tab count differs from the tabs listed")
    addresses = [_tab_address(t) for t in tabs]
    if len(set(addresses)) != len(tabs) or len({t["index"] for t in tabs}) != len(tabs):
        refuse("partial_snapshot", "ambiguous tab addresses")
    described, rows = [], {}
    for t, address in zip(tabs, addresses, strict=True):
        r = await port.read_tab(address)
        if not isinstance(r, dict) or r.get("complete") is not True or not isinstance(r.get("rows"), list):
            refuse("partial_snapshot", "a tab was not read to the end")
        _check_rows(r["rows"])
        described.append(describe_tab(t, r["rows"]))
        rows[t["index"]] = r["rows"]
    if (
        digest_of(await listed()) != digest_of(tabs) or await port.tab_count() != count
        or await port.modified_at() != modified_at or await port.revision() != revision
    ):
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


def _folder_metadata(f: Record) -> None:
    if (
        not _label(f.get("id"), 512) or not isinstance(f.get("name"), str) or not 0 < len(f["name"]) <= 1024
        or f.get("kind") not in ("file", "folder", "shortcut")
        or any(f.get(k) is not None and not _label(f[k], 512) for k in ("mime", "revision"))
        or (f.get("modified_at") is not None and not is_utc(f["modified_at"]))
        or (f.get("bytes") is not None and (type(f["bytes"]) is not int or not 0 <= f["bytes"] <= 2**53 - 1))
        or (f.get("sha256") is not None and not is_digest(f["sha256"]))
    ):
        refuse("partial_snapshot", "invalid folder item metadata")


async def capture_folder(
    port: FolderPort, root_id: str, *, hmac_key: bytes, captured_at: str, classify: Callable[[Record], str] = lambda _: "programme-internal",
    max_depth: int = 12, max_pages: int = 200,
) -> Record:
    """Inventory of a folder tree. Listing it twice detects an edit in between."""
    if not is_utc(captured_at):
        refuse("captured_at", "UTC time required")
    if not _label(root_id, 512):
        refuse("partial_snapshot", "invalid root address")

    async def walk() -> list[Record]:
        out: list[Record] = []
        seen, queue = {root_id}, deque([(root_id, [])])
        while queue:
            id, lineage = queue.popleft()
            if len(lineage) > max_depth:
                refuse("partial_snapshot", "folder depth limit")
            parent = source_key(hmac_key, id)
            entries = await _pages(
                lambda token, folder=id: port.list_children(folder, token), max_pages, "partial_snapshot", max_items=MAX_FOLDER_ITEMS - len(out),
            )
            for f in entries:
                _folder_metadata(f)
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
