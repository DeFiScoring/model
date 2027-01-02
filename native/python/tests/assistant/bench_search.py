"""Matched offline search comparison on the exposed synthetic development set."""

from __future__ import annotations

import argparse
import asyncio
import json
import resource
import subprocess
import sys
import tracemalloc
from collections import Counter

from retrieval.retrieval_support import ConceptEmbedder, Reranker

from dsi_intelligence.assistant.search import SearchPorts
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import fail
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import DEV, REVISION, pools_of
from dsi_intelligence.retrieval.bench.scoring import evaluate
from dsi_intelligence.retrieval.pack import pack_context
from dsi_intelligence.retrieval.rank import words
from dsi_intelligence.retrieval.retriever import create_retriever
from dsi_intelligence.retrieval.vectors import build_vectors

MODES = ("exact", "lexical", "exact+lexical", "hashed", "embedding", "reranking", "combined")
DEPTH, CONTEXT, CALLS, RSS_CAP = 5, 600, 8, 384


class Requests:
    """The same per-query allowance for every synthetic comparison."""

    def __init__(self):
        self.by_arm = Counter()
        self.degraded = Counter()
        self.asked = 0

    def take(self, kind):
        if self.asked >= CALLS:
            fail("refused", "synthetic_request_budget")
        self.asked += 1
        self.by_arm[kind] += 1

    def score(self, query, texts):
        self.take("rerank")
        q = set(words(query))
        return [len(q & set(words(text))) / max(1, len(set(words(text)))) for text in texts]


class Embeddings(ConceptEmbedder):
    def __init__(self, measure):
        super().__init__()
        self.measure = measure

    async def embed(self, texts, *, signal=None):
        self.measure.take("embed")
        return await super().embed(texts, signal=signal)


class Measured:
    def __init__(self, retriever, meter):
        self.retriever, self.meter = retriever, meter
        self.packing = None
        self.ordered = []
        self.supported_sources = set()

    async def search(self, **query):
        self.meter.asked = 0
        out = await self.retriever.search(**query)
        self.meter.degraded.update(out.get("degraded", ()))
        if self.packing is not None:
            self.ordered.append([out["status"], out["passages"]])
            for passage in out["passages"]:
                if passage["supported"]:
                    source = passage["source"]
                    self.supported_sources.add((source["repo"], source["path"]) if source["kind"] == "git" else (source["source_id"],))
            pack = pack_context(query=query["query"], result=out, budget_tokens=CONTEXT)
            self.packing["refused"] += not pack["ok"]
            if pack["ok"]:
                self.packing["estimated_tokens"] += pack["tokens"]
                self.packing["included_citations"] += len(pack["citations"])
        return out

    def resolve(self, citation, **given):
        return self.retriever.resolve(citation, **given)


def workload(scale):
    docs, code = len(DEV["documents"]), len(DEV["code"])
    return {
        **DEV,
        "documents": [*DEV["documents"], *(
            {"id": f"doc.inventory-{i}", "text": f"The stationery cabinet contains assorted envelopes in tray {i}."}
            for i in range(docs * (scale - 1))
        )],
        "code": [*DEV["code"], *(
            {"id": f"code.inventory-{i}", "text": f"envelope_tray = {i}\n", "path": f"synthetic/inventory_{i}.py", "start_line": 1}
            for i in range(code * (scale - 1))
        )],
    }


async def bench(mode, scale):
    cap = RSS_CAP * 1024**2
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    cases = workload(scale)
    pools = pools_of(cases, exclusion_list(version="benchmark"))
    operations = Requests()
    embedder = Embeddings(operations) if mode in ("embedding", "combined") else None
    reranker = Reranker(operations.score) if mode in ("reranking", "combined") else None
    vectors = None
    if embedder is not None:
        view = pools["documents"]["store"].view(use="embedding")
        vectors = await build_vectors(embedder=embedder, view=view, exclusion=pools["exclusion"])
        operations.by_arm.clear()
    port = SearchPorts(embedder=embedder, reranker=reranker, vectors=vectors)
    cfg = {**port.settings(), "cache_size": 0, "independent_support": True}
    if mode in ("exact", "lexical"):
        cfg["arms"] = [mode]
    elif mode == "hashed":
        cfg["arms"].append("hashed")
    retriever = Measured(create_retriever(**pools, **port.options(), config=cfg), operations)
    parameters = dict(queries=cases["queries"], revision=REVISION, as_of="2026-06-01T00:00:00Z", k=DEPTH, budget_tokens=CONTEXT, metrics=True)
    result = await evaluate(retriever, **parameters)
    dispatched, degraded = dict(operations.by_arm), dict(operations.degraded)
    tracemalloc.start()
    await evaluate(retriever, **parameters)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    retriever.packing = Counter()
    await evaluate(retriever, **parameters)
    replay = Measured(create_retriever(**pools, **port.options(), config=cfg), operations)
    replay.packing = Counter()
    await evaluate(replay, **parameters)
    order_digest = digest(retriever.ordered)
    fields = ("queries", "query_digest", "answerable", "unanswerable", "recall", "answered_recall", "budget_recall", "mrr", "precision",
              "correct_abstentions", "wrong_abstentions", "citations", "invalid_citations", "disputes", "disputes_marked", "latency_ms",
              "recall_at_k", "mrr_at_k", "ndcg_at_k", "citation_recall", "abstention_precision", "abstention_recall")
    print(json.dumps({
        "mode": mode, "synthetic": True, **{k: result[k] for k in fields},
        "index_scale": scale, "documents": len(cases["documents"]), "code_chunks": len(cases["code"]),
        "corpus_digest": digest(cases), "result_digest": digest(result["rows"]), "ordered_passages_sha256": order_digest,
        "stable_order": digest(replay.ordered) == order_digest, "distinct_supported_sources": len(retriever.supported_sources),
        "false_answers": result["unanswerable"] - result["correct_abstentions"],
        "k": DEPTH, "context_tokens": CONTEXT, "calls_per_query": CALLS, "address_space_cap_mib": RSS_CAP,
        "requests": dispatched, "degraded": degraded, "packing": dict(retriever.packing), "additional_peak_kib": round(peak / 1024, 2),
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
    }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=MODES)
    parser.add_argument("--scale", type=int, default=1, choices=(1, 2))
    args = parser.parse_args()
    if args.mode is not None:
        asyncio.run(bench(args.mode, args.scale))
    else:
        for mode in MODES:
            subprocess.run([sys.executable, "-m", "tests.assistant.bench_search", mode, "--scale", str(args.scale)], check=True)
