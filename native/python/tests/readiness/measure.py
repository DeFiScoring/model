"""Time and memory of one report over a history of runs. Usage: python tests/readiness/measure.py [RUNS]. All input is invented."""

from __future__ import annotations

import json
import sys
import time
import tracemalloc

from readiness.readiness_support import AT, corpus, evaluation, model, raws, scope, status, trial

from dsi_intelligence.readiness.inputs import read
from dsi_intelligence.readiness.report import report


def measure(runs: int, rounds: int = 20) -> dict[str, float]:
    history = [trial(cold_load_ms=i) if i % 2 else evaluation(use={**evaluation()["use"], "attempts": i}) for i in range(runs)]
    data = raws([scope(), status(model()), corpus(), *history])
    took = []
    for _ in range(rounds):
        start = time.perf_counter()
        r = report(read(data), at=AT)
        took.append((time.perf_counter() - start) * 1000)
    assert sum(r["specialists"][0]["runs"][k] for k in ("trials", "evaluations")) == runs
    tracemalloc.start()
    report(read(data), at=AT)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    took.sort()
    return {"runs": runs, "rounds": rounds, "p50_ms": round(took[rounds // 2], 1), "p95_ms": round(took[int(rounds * 0.95)], 1), "peak_mib": round(peak / 2**20, 1)}


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    print(json.dumps([measure(n), measure(2 * n)]))
