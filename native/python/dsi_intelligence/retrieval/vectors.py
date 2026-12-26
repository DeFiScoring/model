"""Vector index for a learned embedder. It is bound to one model, dimension, text form and release.

The caller keeps it in private storage. Vectors never go into Git or to a hosted service.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Any

from ..core.cancel import Cancelled, CancelToken, guarded
from ..core.canonical import digest, sha256
from ..core.errors import fail
from .rank import dot, unit

VECTOR_TEXT = "dsi-vector-text/1"
_SCOPE_OF_VIEW = object()


def _text_of(p: Mapping[str, Any]) -> str:
    return f"{'' if p.get('title') is None else p['title']}\n{p['text']}"


def pin_of(embedder: Any) -> dict[str, Any]:
    return {"name": embedder.name, "version": embedder.version, "model_digest": embedder.model_digest, "dim": embedder.dim}


def finite_number(x: object) -> bool:
    try:
        return isinstance(x, int | float) and not isinstance(x, bool) and isfinite(x)
    except OverflowError:
        # A whole number that no float can hold.
        return False


def _check(vectors: Any, count: int, dim: int) -> list[list[float]]:
    ok = isinstance(vectors, list | tuple) and len(vectors) == count
    if not ok or not all(hasattr(v, "__len__") and len(v) == dim and all(map(finite_number, v)) for v in vectors):
        fail("drift", "embedding_malformed")
    return [unit([float(x) for x in v]) for v in vectors]


def stop_if_cancelled(signal: CancelToken | None) -> None:
    if signal is not None and signal.cancelled:
        raise Cancelled(signal.reason)


async def build_vectors(
    *, embedder: Any, view: Mapping[str, Any] | None = None, chunks: Sequence[Mapping[str, Any]] = (), scope: Any = _SCOPE_OF_VIEW, batch: int = 16,
    signal: CancelToken | None = None, previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Embeds what may be embedded.

    view: store.view(use="embedding"). A right to quote is not a right to embed, so a view for another use is refused.
    chunks: code chunks, with a scope such as {revision}.
    previous: an earlier index. A vector is reused only for the same model and the same text. What the view no longer allows
    is not taken over, so a revoked passage or a withdrawn right also ends its vector.
    """
    if view is not None:
        allowed = view.get("use") == "embedding" and not chunks
    else:
        allowed = all((c.get("citation") or {}).get("kind") == "git" for c in chunks)
    if not allowed:
        fail("refused", "embedding_right_missing")
    if scope is _SCOPE_OF_VIEW:
        scope = view["release"] if view is not None else None
    pin = pin_of(embedder)
    same_model = previous is not None and previous["text"] == VECTOR_TEXT and digest(previous["model"]) == digest(pin)
    old = previous["entries"] if same_model and previous is not None else {}
    entries: dict[str, dict[str, Any]] = {}
    todo = []
    for p in view["passages"] if view is not None else chunks:
        text = _text_of(p)
        entry, text_digest = old.get(p["id"]), sha256(text)
        if entry is not None and entry["digest"] == p["digest"] and entry["text"] == text_digest:
            entries[p["id"]] = entry
        else:
            todo.append((p["id"], p["digest"], text, text_digest))
    reused = len(entries)
    for i in range(0, len(todo), batch):
        stop_if_cancelled(signal)
        part = todo[i : i + batch]
        vectors = _check(await guarded(embedder.embed([text for _, _, text, _ in part], signal=signal), signal), len(part), embedder.dim)
        for (passage, passage_digest, _, text_digest), vector in zip(part, vectors, strict=True):
            entries[passage] = {"digest": passage_digest, "text": text_digest, "vector": vector}
    return {"schema": "dsi.vector-index.v1", "model": pin, "text": VECTOR_TEXT, "scope": scope, "reused": reused, "entries": entries}


def vector_problem(index: Mapping[str, Any] | None, embedder: Any, scope: Any) -> str | None:
    """Why an index cannot be used now, or None."""
    if not index:
        return "vectors_missing"
    if index["text"] != VECTOR_TEXT or digest(index["model"]) != digest(pin_of(embedder)):
        return "vectors_other_model"
    return None if digest(index["scope"]) == digest(scope) else "vectors_stale"


async def vector_rank(
    *, index: Mapping[str, Any], embedder: Any, query: str, docs: Sequence[Mapping[str, Any]], query_prefix: str = "", signal: CancelToken | None = None,
) -> list[dict[str, Any]]:
    """query_prefix is the instruction some models want in front of a query."""
    [q] = _check(await guarded(embedder.embed([query_prefix + query], signal=signal), signal), 1, embedder.dim)
    hits = []
    for i, d in enumerate(docs):
        entry = index["entries"].get(d["id"])
        if entry is not None and entry["digest"] == d["digest"] and (score := dot(q, entry["vector"])) > 0:
            hits.append({"i": i, "score": score})
    return sorted(hits, key=lambda x: (-x["score"], x["i"]))
