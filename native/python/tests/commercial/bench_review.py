"""Measure dated review reconstruction after its two synthetic observations are frozen."""

import json
import tracemalloc
from dataclasses import replace
from statistics import median
from time import perf_counter_ns

from test_review import run, views


def main():
    before, after = views()
    for size in (1, 100, 1000):
        first, second = (replace(v, accounts=tuple(replace(v.accounts[0], account=f"account-{n:04}") for n in range(size))) for v in (before, after))
        times = []
        for _ in range(7):
            start = perf_counter_ns()
            report = run(first, second)
            times.append(perf_counter_ns() - start)
            assert len(report["changes"]) == size
        tracemalloc.start()
        report = run(first, second)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert len(report["changes"]) == size
        print(
            json.dumps(
                {
                    "positions": size,
                    "samples": len(times),
                    "wall_p50_ms": round(median(times) / 1e6, 3),
                    "wall_max_ms": round(max(times) / 1e6, 3),
                    "python_peak_bytes": peak,
                }
            )
        )


if __name__ == "__main__":
    main()
