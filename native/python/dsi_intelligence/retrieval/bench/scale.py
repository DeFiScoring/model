"""Indexing time, memory and query time for a growing synthetic corpus, from nothing and after a small change."""

from __future__ import annotations

import tracemalloc
from collections.abc import Callable
from math import floor
from time import perf_counter
from typing import Any

from ...core.canonical import digest, sha256
from ...knowledge.release.exclusion import exclusion_list
from ..numbers import fixed
from ..rank import PoolIndex, build_index
from ..retriever import create_retriever
from .corpus import document_of, memory_store

_VOCABULARY, _WORDS, _AS_OF = 4000, 120, "2026-06-01T00:00:00Z"


def _word(seed: str) -> str:
    """Words follow a skewed distribution, as in real text. The digest makes the corpus the same in every run."""
    h = int(sha256(seed)[:8], 16) / 2**32
    return f"term{floor(h**3 * _VOCABULARY)}"


def synthetic_document(i: int, version: int = 1) -> dict[str, Any]:
    text = " ".join(_word(f"{i}.{version if j < 10 else 1}.{j}") for j in range(_WORDS))
    return document_of({"id": f"doc.scale-{i}", "topic": "scale", "title": f"Note {i}", "text": text})


def _timed(f: Callable[[], PoolIndex], runs: int) -> tuple[PoolIndex, float]:
    ms = []
    for _ in range(runs):
        started = perf_counter()
        index = f()
        ms.append((perf_counter() - started) * 1000)
    return index, fixed(sorted(ms)[runs // 2], 1)


def _index_mib(docs: list[dict[str, Any]]) -> float:
    """Memory that one index holds. Tracing makes the work slow, so this is a run of its own and not the one that is timed."""
    tracemalloc.start()
    try:
        index = build_index(docs)
        size = tracemalloc.get_traced_memory()[0]
        del index
    finally:
        tracemalloc.stop()
    return fixed(size / 2**20, 1)


async def measure_scale(*, passages: int, changed: float = 0.01, runs: int = 5, queries: int = 20) -> dict[str, Any]:
    before, n = [synthetic_document(i) for i in range(passages)], max(1, floor(passages * changed + 0.5))
    after = [synthetic_document(i, 2) if i < n else d for i, d in enumerate(before)]
    first = build_index(before)
    _, full = _timed(lambda: build_index(after), runs)
    again, incremental = _timed(lambda: build_index(after, previous=first), runs)
    r = create_retriever(
        documents={"store": memory_store(after), "purpose": "engineering", "audience": "programme"}, exclusion=exclusion_list(version="scale"),
        config={"cache_size": 0},
    )
    await r.search(query="term1", as_of=_AS_OF)
    ms = []
    for i in range(queries):
        query = f"{_word(f'q{i}')} {_word(f'r{i}')} {_word(f's{i}')}"
        started = perf_counter()
        await r.search(query=query, as_of=_AS_OF)
        ms.append((perf_counter() - started) * 1000)
    ms.sort()
    # Known-item search: four words from one passage. A larger corpus holds more passages with some of the same words.
    found, answers, items = 0, [], min(100, passages)
    for i in range(items):
        number = i * passages // items
        x = await r.search(query=" ".join(_word(f"{number}.1.{20 + j}") for j in range(4)), as_of=_AS_OF, k=5)
        answers.append([p["id"] for p in x["passages"]])
        found += f"doc.scale-{number}" in answers[-1]
    return {
        "passages": passages, "changed": n, "reused": again.reused, "index_ms": {"full": full, "incremental": incremental}, "found_at_5": found / items,
        "input": digest([d["digest"] for d in after]), "output": digest(answers), "index_mib": _index_mib(before),
        "query_ms": {"p50": fixed(ms[len(ms) // 2], 1), "p95": fixed(ms[min(len(ms) - 1, int(0.95 * len(ms)))], 1)},
    }
