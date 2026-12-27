"""One entry point: bytes in, inert text out. No input or output.

Every parsed document has one normalized text. A segment is a range of that text, counted in UTF-16 units, so a citation can be
resolved and hashed again. Spreadsheet rows also carry their native tab and range.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ...core.canonical import sha256
from ...core.errors import DsiError, refuse
from ...core.kit import injection_suspect, normalize_text, secret_in_part, secret_kind
from ..jstext import decode_utf8, narrow, parse_json, trim, units, valid_json, wide
from ..zip import read_zip
from .csv import is_formula_like, parse_csv
from .ooxml import Limits, col_name, parse_docx, parse_xlsx

PARSER_VERSION = "dsi-parse/5"
LIMITS: dict[str, int] = {"max_text_chars": 20_000_000, "max_segments": 200_000, "chunk_chars": 2400}
_TEXT_EXT = frozenset(["md", "markdown", "txt", "json", "jsonl", "yaml", "yml", "toml", "js", "mjs", "cjs", "ts", "tsx", "jsx", "sql", "py", "sol", "vy",
                       "rs", "go", "css", "html", "sh"])
_CONTAINERS = ("docx", "xlsx", "csv", "pdf", "zip")
_EXT = re.compile(r"\.([A-Za-z0-9]{1,10})\Z")
_NESTED_DEPTH, _NESTED_ARCHIVES, _NESTED_BYTES = 3, 1000, 256 * 1024 * 1024
Doc = dict[str, Any]


def ext_of(name: str) -> str:
    m = _EXT.search(name)
    return m[1].lower() if m else ""


def media_of(name: str) -> str | None:
    e = ext_of(name)
    return e if e in _CONTAINERS else "text" if e in _TEXT_EXT else None


class _SecretScan:
    """A credential in the bytes, in a part of an Office file, or in an archive inside the archive.

    The original is stored too, so a credential in a part that is not imported still refuses the file. All nested archives of
    one file share one budget.
    """

    def __init__(self, limits: Limits) -> None:
        self._limits, self._archives, self._bytes = limits, _NESTED_ARCHIVES, _NESTED_BYTES

    def found(self, data: bytes, depth: int = 0) -> bool:
        if secret_in_part(data.decode("latin-1")):
            return True
        if data[:4] not in (b"PK\x03\x04", b"PK\x05\x06"):
            return False
        self._archives -= 1
        if depth == _NESTED_DEPTH or self._archives < 0:
            refuse("archive_nested_over_limits")
        try:
            return any(self._found_in(m.bytes(), depth + 1) for m in read_zip(data, self._limits))
        except DsiError as e:
            # A nested archive that cannot be read is skipped like any other container.
            if e.code == "archive_malformed":
                return False
            raise

    def _found_in(self, data: bytes, depth: int) -> bool:
        self._bytes -= len(data)
        if self._bytes < 0:
            refuse("archive_nested_over_limits")
        return self.found(data, depth)

    def check(self, data: bytes) -> None:
        if self.found(data):
            refuse("secret_like_value")


def _decode(data: bytes) -> str:
    try:
        text = decode_utf8(data)
    except UnicodeDecodeError:
        refuse("text_not_utf8")
    if "\0" in text:
        refuse("text_binary")
    return text


def _split(text: str, seg: Doc) -> list[Doc]:
    """A range too long for one chunk becomes consecutive ranges, cut at a line or word where possible. text is wide."""
    size, out, start = LIMITS["chunk_chars"], [], seg["start"]
    while seg["end"] - start > size * 1.5:
        w = text[start : start + size]
        at = max(w.rfind("\n"), w.rfind(" "))
        n = at + 1 if at > size / 2 else size
        # Never between the two halves of one character.
        if "\ud800" <= w[n - 1] <= "\udbff":
            n -= 1
        out.append({**seg, "start": start, "end": start + n})
        start += n
    out.append({**seg, "start": start})
    return out if len(out) == 1 else [{**s, "part": i, "parts": len(out)} for i, s in enumerate(out, 1)]


def _flow(parts: list[tuple[str, bool]]) -> Doc:
    """Joins (text, is heading) units with newlines and groups them into chunk-sized ranges. A heading starts a new range."""
    chunk = LIMITS["chunk_chars"]
    text = "\n".join(t for t, _ in parts)
    w, segments = wide(text), []
    at = start = end = 0
    for t, heading in parts:
        size, length = end - start, units(t)
        if size and (size + length > chunk or (size > 200 and heading) or (size > chunk * 0.6 and not trim(t))):
            if trim(w[start:end]):
                segments.append({"start": start, "end": end})
            start = at
        end = at + length
        at = end + 1
    if trim(w[start:end]):
        segments.append({"start": start, "end": end})
    return {"text": text, "segments": segments}


_HEADING = re.compile("#{1,6} ")


def _lines(raw: str) -> Doc:
    return _flow([(line, _HEADING.match(line) is not None) for line in normalize_text(raw.removeprefix("\ufeff")).split("\n")])


_STRING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"')


def _json_text(raw: str, ext: str) -> Doc:
    """A JSON file has to be valid. Its strings are checked as a program would read them, so an escape cannot hide a credential
    or an order."""
    text = raw.removeprefix("\ufeff")
    documents = [x for x in text.split("\n") if trim(x)] if ext == "jsonl" else [text]
    if not all(map(valid_json, documents)):
        refuse("json_malformed")
    # Read from the text and not from the parsed value, because a parser drops the first of two equal keys.
    strings = [parse_json(x) for x in _STRING.findall(text) if "\\" in x] if "\\" in text else []
    if any(secret_kind(s) for s in strings):
        refuse("secret_like_value")
    return {**_lines(raw), "suspect": any(injection_suspect(s) for s in strings)}


def _text_doc(raw: str, name: str) -> Doc:
    ext = ext_of(name)
    return _json_text(raw, ext) if ext in ("json", "jsonl") else _lines(raw)


def _row_text(names: Mapping[int, str], cells: list[Doc]) -> str:
    """A row as `header: value` lines. A formula is recorded beside the displayed value."""
    return "\n".join(
        f"{names[c['c']]}: {normalize_text(c['v'])}" + (f" [formula {normalize_text(c['f'])}]" if c["f"] is not None else "")
        for c in cells if c["v"] != "" or c["f"] is not None
    )


class _Names(dict[int, str]):
    """Column number -> its header, or its letters when the header is empty."""

    def __missing__(self, c: int) -> str:
        self[c] = col_name(c)
        return self[c]


def _tables(tabs: list[Doc]) -> tuple[Doc, int]:
    """The document of all tabs, and the number of cells that were left out because a reader does not see them."""
    parts: list[str] = []
    segments: list[Doc] = []
    size = hidden_cells = 0
    for tab in tabs:
        rows = tab["rows"]
        # A hidden first row still names the columns.
        heads = ((c["c"], trim(normalize_text(c["v"]))) for c in rows[0]["cells"]) if rows else ()
        names = _Names((c, h) for c, h in heads if h)
        titled = {"tab": tab["title"]} if "title" in tab else {}
        for i, row in enumerate(rows):
            cells = [] if row.get("hidden") else [c for c in row["cells"] if not c.get("hidden")]
            hidden_cells += len(row["cells"]) - len(cells)
            text = _row_text(names, cells) if cells and i else ""
            if not trim(text):
                continue
            start = size + 1 if parts else 0
            size = start + units(text)
            parts.append(text)
            formula = any(c["f"] is not None or is_formula_like(c["v"]) for c in cells)
            segments.append({
                "start": start, "end": size, "range": {**titled, "range": f"A{row['r']}:{col_name(cells[-1]['c'])}{row['r']}"},
                "row": {names[c["c"]]: c["v"] for c in cells}, **({"formula": True} if formula else {}),
            })
    return {"text": "\n".join(parts), "segments": segments}, hidden_cells


def _archive(data: bytes, limits: Limits, documents: list[Doc]) -> Doc:
    """Adds one document for each text member. Nested containers are searched for credentials and then skipped."""
    notes: Doc = {"members": 0, "skipped": {}}
    scan = _SecretScan(limits)

    def skip(reason: str) -> None:
        notes["skipped"][reason] = notes["skipped"].get(reason, 0) + 1

    for m in read_zip(data, limits):
        content = m.bytes()  # a corrupt member refuses the archive
        scan.check(content)
        media = media_of(m.name)
        if any(f"/{tree}/" in f"/{m.name}" for tree in ("node_modules", ".git")):
            skip("generated_tree")
        elif media != "text":
            skip("nested_container" if media else "unsupported_type")
        else:
            try:
                documents.append({"member": m.name, "sha256": sha256(content), **_text_doc(_decode(content), m.name)})
                notes["members"] += 1
            except DsiError as e:
                if e.code == "secret_like_value":
                    raise
                skip(e.code)
    return notes


def parse_member(*, name: str, bytes: bytes, limits: Limits = None) -> Doc:
    """-> {media, documents, notes, tabs?} with documents: [{member, sha256, text, segments: [{start, end, range?, row?, part?, parts?}]}].

    An archive gives one document for each member. Everything else gives one, with member None. A PDF is never parsed here: it is
    refused unless an isolated parser is configured (see the importer).
    """
    media = media_of(name)
    if not media:
        refuse("unsupported_type")
    if media == "pdf":
        refuse("isolated_parser_required")
    if (media in ("docx", "xlsx", "zip")) != (len(bytes) > 3 and bytes[:2] == b"PK"):
        refuse("type_mismatch", "content does not match the extension")
    documents: list[Doc] = []
    tabs: list[Doc] | None = None
    notes: Doc = {}
    whole = {"member": None, "sha256": sha256(bytes)}
    if media == "text":
        documents.append({**whole, **_text_doc(_decode(bytes), name)})
    elif media == "csv":
        # The row number is the position in the file. Empty rows count.
        rows = [
            {"r": i, "cells": [{"c": j, "v": v, "f": None} for j, v in enumerate(r, 1)]}
            for i, r in enumerate(parse_csv(_decode(bytes)), 1) if any(trim(v) for v in r)
        ]
        tabs = [{"title": "csv", "hidden": False, "rows": rows}]
        documents.append({**whole, **_tables(tabs)[0]})
    elif media == "docx":
        d = parse_docx(bytes, limits)
        notes = {k: d[k] for k in ("dropped_runs", "external_links", "unread_notes")}
        documents.append({**whole, **_flow([(normalize_text(b["text"]), b["heading"]) for b in d["blocks"]])})
    elif media == "xlsx":
        book = parse_xlsx(bytes, limits)
        tabs = book["tabs"]
        if len({t.get("title") for t in tabs}) != len(tabs):
            refuse("duplicate_tab_title")
        doc, hidden_cells = _tables(tabs)
        notes = {"external_links": book["external_links"], "hidden_cells": hidden_cells}
        documents.append({**whole, **doc})
    else:
        notes = _archive(bytes, limits, documents)
    kept = [d for d in map(_finish, documents) if d["segments"]]
    if sum(len(d["segments"]) for d in kept) > LIMITS["max_segments"] or sum(units(d["text"]) for d in kept) > LIMITS["max_text_chars"]:
        refuse("text_over_limits")
    if not kept:
        refuse("no_extractable_text")
    return {"media": media, "documents": kept, "notes": notes, **({"tabs": tabs} if tabs is not None else {})}


def _finish(doc: Doc) -> Doc:
    """Splits long ranges and flags text that reads like an order to a model."""
    suspect, text = doc.pop("suspect", False), wide(doc["text"])
    doc["segments"] = [part for s in doc["segments"] for part in _split(text, s)]
    for s in doc["segments"]:
        if suspect or injection_suspect(narrow(text[s["start"] : s["end"]])):
            s["injection_suspect"] = True
    return doc
