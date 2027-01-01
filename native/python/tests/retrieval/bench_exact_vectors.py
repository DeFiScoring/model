"""Measure resident index and incremental scratch separately for exact vector selection."""

from __future__ import annotations

import asyncio
import json
import resource
import subprocess
import sys
import time
import tracemalloc
from random import Random
from statistics import median, quantiles

from dsi_intelligence.core.cancel import Cancelled, CancelToken
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.retrieval.rank import unit
from dsi_intelligence.retrieval.top_vectors import select_vectors
from dsi_intelligence.retrieval.vectors import rank_all

DIM = 384
DEPTH = 50
REPEATS = 21


async def worker(count):
    rng = Random(32)
    docs = [{"id": str(i), "digest": "a" * 64} for i in range(count)]
    index = {"entries": {d["id"]: {"digest": d["digest"], "vector": unit([rng.random() for _ in range(DIM)])} for d in docs}}
    q = unit([1] * DIM)
    resident = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    async def exact():
        return rank_all(index, docs, q)[:DEPTH]

    async def bounded():
        return (await select_vectors(index, docs, q, DEPTH)).hits

    oracle = await exact()
    arms = (("reference", exact), ("bounded", bounded))
    for _, run in arms:
        assert await run() == oracle
    times = {name: [] for name, _ in arms}
    for trial in range(REPEATS):
        for name, run in (arms if trial % 2 == 0 else reversed(arms)):
            before = time.perf_counter()
            ranked = await run()
            times[name].append((time.perf_counter() - before) * 1000)
            assert ranked == oracle
    for name, run in arms:
        tracemalloc.start()
        assert await run() == oracle
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        result = {
            "rows": count, "dimensions": DIM, "depth": DEPTH, "trials": REPEATS, "mode": name, "p50_ms": round(median(times[name]), 2),
            "p95_ms": round(quantiles(times[name], n=20, method="inclusive")[-1], 2), "scratch_kib": round(peak / 1024, 2),
            "index_process_rss_mib": round(resident, 2), "ranked_digest": digest(oracle),
        }
        if name == "bounded":
            token = CancelToken()
            dispatched = time.perf_counter()
            scanning = asyncio.create_task(select_vectors(index, docs, q, DEPTH, token))
            await asyncio.sleep(0)
            before = time.perf_counter()
            result["first_block_ms"] = round((before - dispatched) * 1000, 3)
            token.cancel()
            try:
                await scanning
            except Cancelled:
                result["cancel_ms"] = round((time.perf_counter() - before) * 1000, 3)
            else:
                raise AssertionError("an interrupted scan returned")
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        asyncio.run(worker(int(sys.argv[-1])))
    else:
        for size in map(int, sys.argv[1:] or ("1000", "10000", "25000")):
            subprocess.run([sys.executable, "-m", "tests.retrieval.bench_exact_vectors", "--worker", str(size)], check=True)
