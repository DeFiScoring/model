"""Exact bounded ranking, including similarities from outside the learned arm."""

from __future__ import annotations

import asyncio
from random import Random
from types import SimpleNamespace

import pytest
from retrieval.retrieval_support import NONE, REVISION, Code, ask, doc, pool, run

from dsi_intelligence.core.cancel import Cancelled, CancelToken
from dsi_intelligence.retrieval.bench.corpus import chunk_of
from dsi_intelligence.retrieval.retriever import create_retriever
from dsi_intelligence.retrieval.top_vectors import QueryEmbeddings, select_vectors
from dsi_intelligence.retrieval.vectors import build_vectors, query_vector, vector_rank


def embedder(out):
    async def embed(texts, *, signal=None):
        out.extend(texts)
        return [[1, 0] for _ in texts]
    return SimpleNamespace(name="fixture", version="1", model_digest="a" * 64, dim=2, query_prefix="query: ", embed=embed)


def test_top_depth_and_retained_similarity_match_full_reference():
    r = Random(296)
    p = embedder([])
    docs = [{"id": str(i), "digest": "a" * 64} for i in range(513)]
    entries = {d["id"]: {"digest": d["digest"], "vector": [r.choice((-1, 0, .1, .6, 1)), 0]} for d in docs}
    entries.pop("12")
    entries["14"]["digest"] = "b" * 64
    index = {"entries": entries}
    full = run(vector_rank(index=index, embedder=p, docs=docs, query="q"))
    q = run(query_vector(p, "q", p.query_prefix, None))
    found = run(select_vectors(index, docs, q, 20))
    assert found.hits == full[:20]
    assert len(found.top) == 20
    expected = {hit["i"]: hit["score"] for hit in full}
    assert [found.similarity(i) for i in range(len(docs))] == [expected.get(i, 0) for i in range(len(docs))]
    assert not run(select_vectors(index, docs, [-1, 0], 20)).similarity(14)
    assert run(select_vectors(index, docs, [0, -1], 20)).hits == []
    only_negative = {"entries": {d["id"]: {"digest": d["digest"], "vector": [-1, 0]} for d in docs}}
    assert run(select_vectors(only_negative, docs, [1, 0], 20)).hits == []


def test_cancellation_gets_a_turn_during_a_large_scan():
    async def go():
        docs = [{"id": str(i), "digest": "a" * 64} for i in range(10_000)]
        index = {"entries": {d["id"]: {"digest": d["digest"], "vector": [1, 0]} for d in docs}}
        stop = CancelToken()
        scanning = asyncio.create_task(select_vectors(index, docs, [1, 0], 20, stop))
        await asyncio.sleep(0)
        stop.cancel()
        with pytest.raises(Cancelled):
            await scanning

    run(go())


def test_each_eligible_query_is_embedded_once_across_both_pools():
    seen = []
    port = embedder(seen)
    docs = pool([doc("policy", "The reserve policy has a limit.")])
    c = chunk_of({"id": "code.factor", "path": "src/example.mjs", "start_line": 1, "text": "The reserve policy has a limit."})
    code = Code([c], revision=REVISION)
    indexes = {
        "documents": run(build_vectors(embedder=port, view=docs["store"].view(use="embedding"))),
        "code": run(build_vectors(embedder=port, chunks=[c], scope={"revision": REVISION})),
    }
    options = dict(documents=docs, code=code, exclusion=NONE, embedder=port, vectors=indexes)
    questions = [
        ("reserve policy", ["query: reserve policy"]),
        ("What is the reserve policy, and who reviews the limit?", ["query: What is the reserve policy", "query: who reviews the limit?"]),
    ]
    for query, dispatched in questions:
        expected = []
        for mode in (False, True):
            r = create_retriever(**options, config={"arms": ["lexical", "learned"], "vector_reference": mode})
            seen.clear()
            expected.append(ask(r, query))
            assert seen == dispatched
        assert expected[0] == expected[1]

    async def other_request():
        first, second = QueryEmbeddings(), QueryEmbeddings()
        await first.get(port, "reserve policy", None)
        await second.get(port, "reserve policy", None)
        port.query_prefix = "changed: "
        await first.get(port, "reserve policy", None)

    seen.clear()
    run(other_request())
    assert seen == ["query: reserve policy", "query: reserve policy", "changed: reserve policy"]
