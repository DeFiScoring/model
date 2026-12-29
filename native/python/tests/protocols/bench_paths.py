"""Compare verified graph traversal with a BM25 shortlist on frozen synthetic cases."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from protocols.test_dependency_paths import EDGES, THEN, UPGRADE, Network

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.protocols.dependency_paths import explain_shared
from dsi_intelligence.retrieval.rank import build_index

CASES = (
    ("Which upstream service provider and bridge do pool-a and pool-b share?", THEN, None, ("bridge", "provider-a")),
    ("Do pool-a and pool-b share any price feed providers following the supplier change?", UPGRADE, None, ("bridge",)),
    ("Which provider or bridge do pool-a and pool-b share using only fresh observations?", THEN, 1, ()),
)
REPEATS = 5
SOURCE_BUDGET = 8


def compare(network, workers):
    nodes = {e["id"]: e for e in network.graph["entities"]}
    indexed = sorted(
        ((source["source_id"], edge) for edge in network.graph["relations"] for source in edge["sources"]),
        key=lambda item: item[0],
    )
    docs = [{**network.lookups[id], "title": f"{r['subject']} {nodes[r['subject']]['label']} "
             f"{r['predicate'].replace('_', ' ')} {r['object']} {nodes[r['object']]['label']}"} for id, r in indexed]
    index = build_index(docs)
    def run(query, at, age, arm):
        start = perf_counter_ns()
        resolver = network.resolver
        if arm == "bm25_shortlist":
            ids = {indexed[hit["i"]][0] for hit in index.lexical(query)[:SOURCE_BUDGET]}
            resolver = network.open(eligible=ids)
        # Both arms still see the same graph cutoffs, corrections and conflicts.
        response = explain_shared(network.graph, ("pool-a", "pool-b"), at=at, known_at=at, resolver=resolver,
                                  max_age_seconds=age, max_sources=len(EDGES), max_steps=64)
        answer = frozenset(row["dependency"]["id"] for row in response.get("shared", ()))
        return answer, (perf_counter_ns() - start) / 1_000_000

    arms = {}
    for arm in ("graph", "bm25_shortlist"):
        hits = unsupported = missed = abstentions = 0
        samples = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for query, at, age, expected in CASES:
                seen = set()
                for _ in range(REPEATS):
                    batch = [pool.submit(run, query, at, age, arm) for _ in range(workers)]
                    for task in batch:
                        answer, elapsed = task.result()
                        samples.append(elapsed)
                        seen.add(answer)
                assert len(seen) == 1
                (actual,) = seen
                hits += len(actual & set(expected))
                unsupported += len(actual - set(expected))
                missed += len(set(expected) - actual)
                abstentions += not actual
        arms[arm] = {
            "hits": hits, "unsupported": unsupported, "missed": missed, "abstentions": abstentions,
            "precision": hits / (hits + unsupported) if hits + unsupported else None,
            "recall": hits / (hits + missed), "median_ms": round(median(samples), 3),
            "p95_ms": round(quantiles(samples, n=20, method="inclusive")[-1], 3),
        }
    return {"fixture_digest": digest([CASES, EDGES]), "cases": len(CASES), "repetitions": REPEATS, "workers": workers, "results": arms}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        print(json.dumps(compare(Network(Path(work) / "channel"), args.workers), sort_keys=True))
