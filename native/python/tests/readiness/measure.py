"""Time and memory of aggregate readiness. Usage: PYTHONPATH=tests python tests/readiness/measure.py 100 1000."""

from __future__ import annotations

import json
import sys
import time
import tracemalloc

from readiness.readiness_support import AT, evaluation, raws, ready, seal

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.readiness.inputs import read
from dsi_intelligence.readiness.report import report


def measure(runs: int, rounds: int = 7) -> dict[str, float | str]:
    example = ready()
    history = [evaluation(use={**evaluation()["use"], "attempts": i + 1000}) for i in range(runs - 2)]
    stop = seal({**example["evaluation"], "verdict": "stop", "measured_at": "2026-12-24T00:00:00Z"})
    data = raws([*example.values(), *history, stop, stop])
    took = []
    for _ in range(rounds):
        start = time.perf_counter()
        r = report(read(data), at=AT)
        took.append((time.perf_counter() - start) * 1000)
    [row] = r["specialists"]
    assert row["runs"]["evaluations"] == runs and r["inputs"]["repeated"] == 1
    assert row["evaluation"]["verdict"] == "stop" and not row["approved"]
    missing = raws([example["scope"], example["status"], example["trial"]])
    assert report(read(missing), at=AT)["specialists"][0]["state"] == "trial_complete"
    tracemalloc.start()
    report(read(data), at=AT)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    took.sort()
    return {"receipts": runs, "rounds": rounds, "p50_ms": round(took[rounds // 2], 1), "max_ms": round(took[-1], 1), "peak_mib": round(peak / 2**20, 1),
            "input_digest": digest([digest(b.decode()) for b in data])}


if __name__ == "__main__":
    sizes = [int(arg) for arg in sys.argv[1:]] or [100, 1000]
    print(json.dumps([measure(n) for n in sizes]))
