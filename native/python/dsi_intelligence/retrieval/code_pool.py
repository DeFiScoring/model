"""Cuts the files of a code index into passages with byte-exact Git citations.

The index and the file reader are passed in, so this module does not depend on how the index was built.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property
from itertools import pairwise
from typing import Any

from ..core.canonical import digest, sha256, u16
from ..core.contracts import assert_contract
from ..core.errors import fail
from ..core.jsre import js
from ..core.kit import secret_kind, short_id, trim
from ..knowledge.release.exclusion import excluded

#: A comment block up to this size stays with the definition that follows it.
_LEAD_BYTES = 1200
_MARKDOWN = (".md", ".mdx", ".markdown")
_HEADING = re.compile(rb"^ {0,3}#{1,6}(?:[ \t]|\r?$)")
_FENCE = re.compile(rb"^ {0,3}(`{3,}|~{3,})(.*)$")
_COMMIT = js(r"^[0-9a-f]{40}$")
Symbol = Mapping[str, Any]


def _line_starts(data: bytes) -> list[int]:
    """Byte offsets at which lines start, with the end of the file as the last entry."""
    at, i = [0], data.find(b"\n")
    while i >= 0:
        if i + 1 < len(data):
            at.append(i + 1)
        i = data.find(b"\n", i + 1)
    at.append(len(data))
    return at


def _pieces(starts: Sequence[int], symbols: Sequence[Symbol], max_bytes: int, headings: Sequence[int] = ()) -> list[tuple[int, int]]:
    """Line ranges [first, end) that follow the outermost definitions.

    They are at most max_bytes long, except for one longer line.
    """
    lines = len(starts) - 1

    def line_of(byte: int) -> int:
        return max(0, bisect_right(starts, byte, 0, lines) - 1)

    cuts, end = {0, lines, *headings}, 0
    for s in sorted((s["span"] for s in symbols), key=lambda span: (span["start"], -span["end"])):
        if s["start"] < end:
            continue
        first, previous = line_of(s["start"]), line_of(end - 1) + 1 if end else 0
        # Comments above a definition explain it. A longer stretch of other code becomes its own passage.
        if starts[first] - starts[min(previous, first)] > _LEAD_BYTES:
            cuts.add(first)
        end = s["end"]
        cuts.add(line_of(end - 1) + 1)
    out, order = [], sorted(cuts)
    for a, b in pairwise(order):
        start = a
        for to in range(a + 1, b + 1):
            if to == b or starts[to + 1] - starts[start] > max_bytes:
                out.append((start, to))
                start = to
    return out


class CodePool:
    """The code port of create_retriever(), plus the files and passages that were left out."""

    def __init__(self, index: Mapping[str, Any], chunks: list[dict[str, Any]], skipped: list[dict[str, Any]]) -> None:
        self.revision: str = index["commit"]
        self.skipped = skipped
        self._index, self._chunks = index, chunks

    @cached_property
    def index_digest(self) -> str:
        """Computed when it is first read, because the digest of a large index takes longer than cutting a few files."""
        return digest(self._index)

    def chunks(self) -> list[dict[str, Any]]:
        return self._chunks


def _text_of(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if "\0" in text else text


def code_pool(
    *, index: Mapping[str, Any], read: Callable[[list[str]], Mapping[str, bytes]], max_bytes: int = 4000,
    include: Callable[[str, Mapping[str, Any]], bool] = lambda _path, _file: True,
    exclusion: Any = None,
) -> CodePool:
    """Cut a dsi.code-index.v1 document using read(paths) for the exact Git blobs.

    With an exclusion port, split Markdown passages at headings after checking
    the original passage against evaluation exclusions.
    """
    known = isinstance(index, Mapping) and index.get("schema") == "dsi.code-index.v1"
    if not known or not isinstance(index.get("commit"), str) or not _COMMIT.search(index["commit"]):
        fail("usage", "code_index_malformed")
    files = index["files"]
    paths = sorted((p for p in files if include(p, files[p])), key=u16)
    contents, chunks, skipped = read(paths), [], []
    symbols: dict[str, list[Symbol]] = {p: [] for p in paths}
    for s in index["symbols"]:
        if s["path"] in symbols:
            symbols[s["path"]].append(s)
    for path in paths:
        data, own = contents.get(path), symbols[path]
        if data is None:
            fail("drift", "code_blob_missing", path)
        if len(data) != files[path].get("bytes") or any(s["span"]["end"] > len(data) for s in own):
            fail("drift", "code_blob_changed", path)
        if _text_of(data) is None:
            skipped.append({"path": path, "reason": "not_text"})
            continue
        _cut(index, path, data, own, max_bytes, chunks, skipped, exclusion)
    return CodePool(index, chunks, skipped)


def _headings(data: bytes, starts: Sequence[int]) -> list[int]:
    """Section starts outside Markdown fenced blocks, in original Git line numbers."""
    at, fence = [], b""
    for line, (start, end) in enumerate(pairwise(starts)):
        body = data[start:end]
        if match := _FENCE.match(body):
            marker, rest = match.groups()
            if fence and marker.startswith(fence) and not rest.strip():
                fence = b""
            elif not fence and (marker.startswith(b"~") or b"`" not in rest):
                fence = marker
            continue
        if not fence and _HEADING.match(body):
            at.append(line)
    return at


def _passage(index: Mapping[str, Any], path: str, span: bytes, body: str, own: Sequence[Symbol], first: int, to: int, start: int, end: int) -> dict[str, Any]:
    names, h = [s["name"] for s in own if start <= s["span"]["start"] < end], sha256(span)
    citation = {
        "schema": "dsi.citation.v1", "kind": "git", "repo": index["repo"], "commit": index["commit"], "path": path,
        "blob": index["files"][path].get("blob"), "start_line": first + 1, "end_line": to, "start_byte": start, "end_byte": end, "span_sha256": h,
    }
    return {
        "id": short_id("code", {"path": path, "start": start, "h": h}), "title": " ".join([path, *names[:8]]), "symbols": list(dict.fromkeys(names)),
        "text": body, "digest": h, "citation": citation,
    }


def _protected_spans(
    index: Mapping[str, Any], path: str, data: bytes, own: Sequence[Symbol], starts: Sequence[int], pieces: Sequence[tuple[int, int]],
    exclusion: Any,
) -> list[tuple[int, int]]:
    """Carry exclusions from the original index ranges across a change in segmentation."""
    denied = []
    for first, to in pieces:
        start, end = starts[first], starts[to]
        span = data[start:end]
        body = span.decode("utf-8")
        parent = _passage(index, path, span, body, own, first, to, start, end)
        if secret_kind(body) or excluded(exclusion, parent):
            denied.append((first, to))
    return denied


def _cut(
    index: Mapping[str, Any], path: str, data: bytes, own: Sequence[Symbol], max_bytes: int, chunks: list[dict[str, Any]],
    skipped: list[dict[str, Any]], exclusion: Any,
) -> None:
    starts, checked = _line_starts(data), False
    headings = _headings(data, starts) if exclusion is not None and path.lower().endswith(_MARKDOWN) else []
    pieces = _pieces(starts, own, max_bytes)
    denied = []
    if headings:
        denied = _protected_spans(index, path, data, own, starts, pieces, exclusion)
        pieces = _pieces(starts, (), max_bytes, headings)
    ends = [to for _, to in denied]
    for first, to in pieces:
        # The changed ranges must not expose any of the lines of a previously excluded passage.
        next_denial = bisect_right(ends, first)
        if next_denial < len(denied) and denied[next_denial][0] < to:
            skipped.append({"path": path, "start_line": first + 1, "reason": "evaluation_material"})
            continue
        start, end = starts[first], starts[to]
        span = data[start:end]
        body = span.decode("utf-8")
        if not trim(body):
            continue
        if secret_kind(body):
            skipped.append({"path": path, "start_line": first + 1, "reason": "secret_like_value"})
            continue
        chunk = _passage(index, path, span, body, own, first, to, start, end)
        if not checked:
            assert_contract("citation", chunk["citation"])
            checked = True
        chunks.append(chunk)
