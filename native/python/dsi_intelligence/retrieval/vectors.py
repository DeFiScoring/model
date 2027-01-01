"""Vector index for a learned embedder. It is bound to one model, dimension, text form and release.

The caller keeps it in private storage. Vectors never go into Git or to a hosted service.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from hashlib import sha256 as sha256_bytes
from math import isfinite
from struct import pack
from types import MappingProxyType
from typing import Any

from ..core.cancel import Cancelled, CancelToken, guarded
from ..core.canonical import canonical, digest, sha256, u16, utf8
from ..core.errors import fail
from ..core.kit import has_exactly, is_digest, is_int
from ..knowledge.release.exclusion import excluded, exclusion_list
from .identity import passage_identity, release_scope, vector_rights, view_rights
from .rank import dot, unit

VECTOR_TEXT = "dsi-vector-text/1"
VECTOR_SCHEMA = "dsi.vector-index.v2"
_HEADER = ("schema", "model", "text", "scope", "passage", "rights")
_BAD = MappingProxyType({"problem": "vectors_unverified"})
_SCOPE_OF_VIEW = object()
_SYNTHETIC_EXCLUSIONS = exclusion_list(version="vector-default")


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


def _generation(index: Mapping[str, Any]) -> str:
    """Hash a projection with bounded temporary storage, using IEEE doubles in little-endian order."""
    seal = sha256_bytes(utf8(canonical([index[k] for k in _HEADER])))
    for id in sorted(index["entries"], key=u16):
        row = index["entries"][id]
        seal.update(utf8(canonical([id, row["digest"], row["text"]])))
        vector = row["vector"]
        seal.update(pack(f"<{len(vector)}d", *(x + 0.0 for x in vector)))
    return seal.hexdigest()


def verified_index(index: Mapping[str, Any]) -> Mapping[str, Any]:
    """Take a private immutable snapshot of the verified rows. Neither input mutation nor v1 indexes can reach ranking."""
    if not has_exactly(index, [*_HEADER, "reused", "entries", "generation"]) or index["schema"] != VECTOR_SCHEMA:
        return _BAD
    model, entries = index["model"], index["entries"]
    if not isinstance(model, Mapping) or not is_int(model.get("dim"), 1) or not isinstance(entries, Mapping):
        return _BAD
    for id, row in entries.items():
        if not isinstance(id, str) or not has_exactly(row, ["digest", "text", "vector"]):
            return _BAD
        if not all(is_digest(row[k]) for k in ("digest", "text")):
            return _BAD
        vector = row["vector"]
        if not isinstance(vector, list | tuple) or len(vector) != model["dim"] or not all(finite_number(x) and abs(x) <= 1 for x in vector):
            return _BAD
    try:
        # Keep header values independent of the caller's dicts as well as the vectors.
        from ..core.canonical import loads

        header = loads(canonical({k: index[k] for k in _HEADER}))
        snapshot = {
            **header, "entries": MappingProxyType({id: MappingProxyType({**row, "vector": tuple(row["vector"])}) for id, row in entries.items()}),
        }
        if _generation(snapshot) != index["generation"]:
            return _BAD
    except (TypeError, ValueError, RecursionError):
        return _BAD
    return MappingProxyType({**snapshot, "generation": index["generation"]})


async def build_vectors(
    *, embedder: Any, view: Mapping[str, Any] | None = None, chunks: Sequence[Mapping[str, Any]] = (), scope: Any = _SCOPE_OF_VIEW, batch: int = 16,
    signal: CancelToken | None = None, previous: Mapping[str, Any] | None = None, exclusion: Any = None,
) -> dict[str, Any]:
    """Embeds what may be embedded.

    view: store.view(use="embedding"). A right to quote is not a right to embed, so a view for another use is refused.
    chunks: code chunks, with a scope such as {revision}.
    previous: an earlier index. A vector is reused only for the same model and the same text. What the view no longer allows
    is not taken over, so a revoked passage or a withdrawn right also ends its vector.
    exclusion: the current evaluation-exclusion port. Signed views require it. The default filters explicit holdout markers
    and reserved paths for unscoped synthetic callers.
    """
    if view is not None:
        allowed = view.get("use") == "embedding" and not chunks
    else:
        allowed = all((c.get("citation") or {}).get("kind") == "git" for c in chunks)
    if not allowed:
        fail("refused", "embedding_right_missing")
    if not is_int(batch, 1):
        fail("usage", "invalid_embedding_batch")
    policy_digest = getattr(exclusion, "digest", None)
    if (exclusion is not None and (not is_digest(policy_digest) or not callable(getattr(exclusion, "is_excluded", None)))) or (
        exclusion is None and view_rights(view) is not None
    ):
        fail("refused", "embedding_exclusion_required")
    policy = _SYNTHETIC_EXCLUSIONS if exclusion is None else exclusion
    if scope is _SCOPE_OF_VIEW:
        scope = release_scope(view["release"]) if view is not None else None
    pin, identity, rights = pin_of(embedder), passage_identity(embedder), vector_rights(view, policy_digest)
    prior = verified_index(previous) if previous is not None else _BAD
    # Reuse only from a compatible space and permissions. Reselect every member from the new embedding view.
    same_rights = digest(prior.get("rights")) == digest(rights)
    same_model = prior.get("text") == VECTOR_TEXT and digest(prior.get("passage")) == digest(identity)
    old = prior["entries"] if same_model and same_rights else {}
    entries: dict[str, dict[str, Any]] = {}
    reused = 0
    pending: list[tuple[str, str, str, str]] = []
    for p in view["passages"] if view is not None else chunks:
        stop_if_cancelled(signal)
        if excluded(policy, p):
            continue
        text = _text_of(p)
        entry, text_digest = old.get(p["id"]), sha256(text)
        if entry is not None and entry["digest"] == p["digest"] and entry["text"] == text_digest:
            entries[p["id"]] = {**entry, "vector": list(entry["vector"])}
            reused += 1
        else:
            pending.append((p["id"], p["digest"], text, text_digest))
            if len(pending) == batch:
                await _embed_batch(embedder, pending, entries, signal)
                pending.clear()
    if pending:
        await _embed_batch(embedder, pending, entries, signal)
    stop_if_cancelled(signal)
    index = {
        "schema": VECTOR_SCHEMA, "model": pin, "text": VECTOR_TEXT, "scope": scope, "passage": identity, "rights": rights,
        "reused": reused, "entries": entries,
    }
    return {**index, "generation": _generation(index)}


async def _embed_batch(
    embedder: Any, batch: Sequence[tuple[str, str, str, str]], entries: dict[str, dict[str, Any]], signal: CancelToken | None,
) -> None:
    found = await guarded(embedder.embed([text for _, _, text, _ in batch], signal=signal), signal)
    for (passage, passage_digest, _, text_digest), vector in zip(batch, _check(found, len(batch), embedder.dim), strict=True):
        entries[passage] = {"digest": passage_digest, "text": text_digest, "vector": vector}


def vector_problem(index: Mapping[str, Any] | None, embedder: Any, scope: Any, *, rights: Any = None) -> str | None:
    """Why an index cannot be used now, or None."""
    if not index:
        return "vectors_missing"
    if index.get("schema") != VECTOR_SCHEMA:
        return "vectors_unverified"
    if index["text"] != VECTOR_TEXT or digest(index["passage"]) != digest(passage_identity(embedder)):
        return "vectors_other_model"
    if digest(index["scope"]) != digest(release_scope(scope)):
        return "vectors_stale"
    return None if digest(index["rights"]) == digest(rights) else "vectors_rights_changed"


async def query_vector(embedder: Any, query: str, prefix: str, signal: CancelToken | None) -> list[float]:
    [q] = _check(await guarded(embedder.embed([prefix + query], signal=signal), signal), 1, embedder.dim)
    stop_if_cancelled(signal)
    return q


def scored_vector(entries: Mapping[str, Any], doc: Mapping[str, Any], query: Sequence[float]) -> float:
    entry = entries.get(doc["id"])
    if (
        entry is None or entry["digest"] != doc["digest"]
        or ("text" in entry and entry["text"] != sha256(_text_of(doc)))
    ):
        return 0
    return max(0, dot(query, entry["vector"]))


def rank_all(
    index: Mapping[str, Any], docs: Sequence[Mapping[str, Any]], q: Sequence[float], signal: CancelToken | None = None,
    *, allows: Callable[[Mapping[str, Any]], bool] | None = None,
) -> list[dict[str, Any]]:
    """Reference path. Do not rely on its unbounded output for the default search."""
    hits = []
    for i, d in enumerate(docs):
        stop_if_cancelled(signal)
        if (allows is None or allows(d)) and (score := scored_vector(index["entries"], d, q)) > 0:
            hits.append({"i": i, "score": score})
    return sorted(hits, key=lambda x: (-x["score"], x["i"]))


async def vector_rank(
    *, index: Mapping[str, Any], embedder: Any, query: str, docs: Sequence[Mapping[str, Any]], query_prefix: str = "", signal: CancelToken | None = None,
) -> list[dict[str, Any]]:
    """The full exact ranker for benchmarks and comparison."""
    q = await query_vector(embedder, query, query_prefix, signal)
    return rank_all(index, docs, q, signal)
