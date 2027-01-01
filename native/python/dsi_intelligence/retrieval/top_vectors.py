"""Bounded exact selection. The full vector ranker remains the reference route."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from heapq import heappush, heapreplace
from typing import Any

from ..core.cancel import CancelToken
from .identity import query_identity
from .vectors import query_vector, scored_vector, stop_if_cancelled

Record = dict[str, Any]


class QueryEmbeddings:
    """One search's authorized query embeddings. A different search never sees this cache."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], list[float]] = {}

    async def get(self, embedder: Any, query: str, signal: CancelToken | None) -> list[float]:
        stop_if_cancelled(signal)
        key = query_identity(embedder), query
        if key not in self._seen:
            self._seen[key] = await query_vector(
                embedder, query, getattr(embedder, "query_prefix", "") or "", signal,
            )
        return self._seen[key]


@dataclass(frozen=True)
class VectorSelection:
    index: Mapping[str, Any]
    docs: Sequence[Mapping[str, Any]]
    query: Sequence[float]
    hits: list[Record]
    top: dict[int, float]
    allows: Callable[[Mapping[str, Any]], bool] | None = None

    def similarity(self, row: int) -> float:
        """A lexical or entity candidate outside vector top-k can still have an exact positive score."""
        if self.allows is not None and not self.allows(self.docs[row]):
            return 0
        score = self.top.get(row)
        return scored_vector(self.index["entries"], self.docs[row], self.query) if score is None else score


async def select_vectors(
    index: Mapping[str, Any], docs: Sequence[Mapping[str, Any]], query: Sequence[float], depth: int,
    signal: CancelToken | None = None, *, allows: Callable[[Mapping[str, Any]], bool] | None = None,
) -> VectorSelection:
    """One heap of at most depth rows, with precisely the full ranker's tie order."""
    heap: list[tuple[float, int]] = []
    entries = index["entries"]
    # Bound dot products per cooperative block even for large embeddings.
    rows = min(128, max(1, 32768 // len(query)))
    for start in range(0, len(docs), rows):
        stop_if_cancelled(signal)
        for i in range(start, min(start + rows, len(docs))):
            if allows is not None and not allows(docs[i]):
                continue
            score = scored_vector(entries, docs[i], query)
            if score <= 0:
                continue
            hit = score, -i
            if len(heap) < depth:
                heappush(heap, hit)
            elif hit > heap[0]:
                heapreplace(heap, hit)
        await asyncio.sleep(0)
    stop_if_cancelled(signal)
    hits = [{"i": -i, "score": score} for score, i in sorted(heap, reverse=True)]
    return VectorSelection(index, docs, query, hits, {h["i"]: h["score"] for h in hits}, allows)
