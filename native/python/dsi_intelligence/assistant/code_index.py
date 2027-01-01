"""Reads the stored code index of one revision, and answers the questions that the assistant asks it.

This module never builds or changes an index. The index has its own owner, and only its file format is shared:
DIR/<owner>__<repository>/<commit>.json, where the first line is the SHA-256 of the rest.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Iterable, Mapping
from functools import lru_cache
from math import floor
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..core.canonical import canonical, sha256, u16
from ..core.errors import fail
from ..core.git import list_tree
from ..core.jsre import js
from ..core.kit import EVALUATION_DIGEST, evaluation_contents, evaluation_path

#: The JavaScript extractor reference. Cached results need a path and content check against Git.
EXTRACTOR: Mapping[str, Any] = MappingProxyType({
    "name": "dsi-index", "version": "1", "js": MappingProxyType({"name": "dsi-tree-sitter", "version": "1+0.3.1"}),
    "digest": "f8a1b32d87c6c5355412730feeeed21cdffd153fbd3c53f3dc1b0eed1ebac55c",
})
#: The Go extractor (native/go/internal/index). Its version is raised when its facts change. Its digest covers the source
#: text, so it also changes when no fact does, and only the Go program compares it.
NATIVE = ("dsi-index", "5")
_REPO, _DOTS, _COMMIT = js(r"^[\w.-]+\/[\w.-]+$"), js(r"(?:^|\/)\.{1,2}(?:\/|$)"), js(r"^[0-9a-f]{40}$")
Index = Mapping[str, Any]


def _file_of(dir: str | Path, repo: str, commit: str) -> Path:
    if not _REPO.search(repo) or _DOTS.search(repo) or not _COMMIT.search(commit):
        fail("usage", "bad_index_key")
    return Path(dir) / repo.replace("/", "__") / f"{commit}.json"


def _known(extractor: Any) -> bool:
    """Other rules give other answers, so an index of any other extractor never answers a question."""
    if not isinstance(extractor, dict):
        return False
    # An index that was made under other rules for evaluation material can hold files that must not be shown.
    return (extractor.get("name"), extractor.get("version")) == NATIVE and extractor.get("evaluation") == EVALUATION_DIGEST


@lru_cache(maxsize=32)
def held_blobs(clone: str | Path, commit: str) -> frozenset[str]:
    """Nonempty Git objects reserved for evaluation at this exact revision."""
    return evaluation_contents((e.path, e.oid, e.bytes) for e in list_tree(clone, commit) if e.type == "blob" and e.valid_path)


def _respects_exclusions(index: Index, clone: str | Path, commit: str) -> bool:
    files = index.get("files")
    if not isinstance(files, dict):
        return False
    tree = {e.path: e for e in list_tree(clone, commit) if e.type == "blob" and e.valid_path}
    held = evaluation_contents((p, e.oid, e.bytes) for p, e in tree.items())
    return all(
        p in tree and not evaluation_path(p) and isinstance(file, dict) and file.get("blob") == tree[p].oid and tree[p].oid not in held
        for p, file in files.items()
    )


def load_index(dir: str | Path, repo: str, commit: str, *, clone: str | Path | None = None) -> dict[str, Any]:
    """Read an index only after checking its extractor and every path and blob against the pinned clone."""
    try:
        raw = _file_of(dir, repo, commit).read_bytes()
    except FileNotFoundError:
        fail("unavailable", "index_missing", "build it first")
    head, _, body = raw.partition(b"\n")
    if sha256(body).encode() != head:
        fail("drift", "index_corrupt")
    # The bytes are the ones that were written, so the plain reader is safe here, and it is several times faster.
    built = json.loads(body)
    index = built.get("index") if isinstance(built, dict) else None
    if not isinstance(index, dict):
        fail("drift", "index_corrupt")
    # A sound index under the name of another commit would answer for the wrong code.
    if (index.get("repo"), index.get("commit")) != (repo, commit):
        fail("drift", "index_corrupt")
    extractor = index.get("extractor")
    legacy = isinstance(extractor, dict) and extractor.get("digest") == EXTRACTOR["digest"]
    usable = (legacy or _known(extractor)) and clone is not None and _respects_exclusions(index, clone, commit)
    if not usable:
        fail("drift", "index_not_reusable", "the extractor or evaluation policy changed, run a full build")
    return built


def key_of(n: Mapping[str, Any]) -> str:
    return f"{n['path']}#{n.get('symbol') or ''}" if n.get("path") else canonical(n)


def _rounded(x: float) -> float:
    """Four decimals, with a tie upwards."""
    y = x * 1e4
    down = floor(y)
    return (down + 1 if y - down >= 0.5 else down) / 1e4


def _backwards(index: Index) -> dict[str, list[tuple[Any, Any]]]:
    """For each node the edges to what a change of it can reach."""
    back: dict[str, list[tuple[Any, Any]]] = {}
    for e in index["edges"]:
        if e["type"] == "tested-by":
            back.setdefault(key_of(e["from"]), []).append((e, e["to"]))
            continue
        back.setdefault(key_of(e["to"]), []).append((e, e["from"]))
        # The code that serves a route or creates a table affects whoever uses it.
        if e["type"] in ("implements-route", "migrates"):
            back.setdefault(key_of(e["from"]), []).append((e, e["to"]))
    return back


def impact(index: Index, start: Iterable[str], *, min_confidence: float = 0.3) -> list[dict[str, Any]]:
    """What a change to these files ("path") or symbols ("path#symbol") can reach: [{node, confidence, depth, via}].

    A symbol follows only edges to that symbol, and a file also those to its symbols. Confidence is the product along the
    best path. There is no limit of depth, so nothing is cut without a word.
    """
    back, symbols_of = _backwards(index), {}
    for s in index["symbols"]:
        symbols_of.setdefault(s["path"], {})[s["name"]] = None
    best: dict[str, dict[str, Any]] = {}
    queue: deque[str] = deque()

    def visit(node: Any, confidence: float, depth: int, via: dict[str, Any] | None) -> None:
        k = key_of(node)
        if confidence < min_confidence or (k in best and best[k]["confidence"] >= confidence):
            return
        best[k] = {"node": node, "confidence": confidence, "depth": depth, "via": via}
        queue.append(k)

    for t in start:
        path, _, symbol = t.partition("#")
        symbol = symbol.partition("#")[0]
        if path not in index["files"]:
            fail("usage", "path_not_indexed", path)
        if symbol and symbol not in symbols_of.get(path, ()):
            fail("usage", "symbol_not_indexed", t)
        visit({"path": path, "symbol": symbol or None}, 1, 0, None)
        if not symbol:
            for name in symbols_of.get(path, ()):
                visit({"path": path, "symbol": name}, 1, 0, None)
    while queue:
        k = queue.popleft()
        now = best[k]
        for e, node in back.get(k, ()):
            visit(node, _rounded(now["confidence"] * e["confidence"]), now["depth"] + 1, {"type": e["type"], "basis": e["basis"], "from": k})
    return sorted((b for b in best.values() if b["depth"] > 0), key=lambda b: (-b["confidence"], u16(key_of(b["node"]))))
