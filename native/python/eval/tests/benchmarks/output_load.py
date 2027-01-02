"""Measure controller allocations for a synthetic, byte-identical worker output."""

from __future__ import annotations

import sys
import tracemalloc

from dsi_eval.benchmarks.measure import Work, measure
from dsi_eval.core.canonical import pretty, seal

OUTPUT_BYTES = 4 * 1024**2
OUTPUT_SHA256 = "2b07811057df887086f06a67edc6ebf911de8b6741156e7a2eb1416a4b8b1b2e"


def output_work() -> Work:
    code = "import sys\nblock = bytes(range(256)) * 256\nfor _ in range(64):\n    sys.stdout.buffer.write(block)"
    return Work("public-stdout", (sys.executable, "-I", "-S", "-c", code), kind="stub")


def run() -> dict:
    levels = []
    for load in (1, 2, 4):
        tracemalloc.start()
        try:
            report = measure(output_work(), runs=6, timeout_s=30, loads=(load,))
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        row = report["rows"][0]
        if row["completed"] != row["planned"] or row["output_digest"] != OUTPUT_SHA256:
            raise ValueError("unexpected_worker_output")
        levels.append({"measurement": report, "controller_traced_peak_bytes": peak})
    return seal({"synthetic": True, "stdout_bytes_per_run": OUTPUT_BYTES, "levels": levels})


if __name__ == "__main__":
    print(pretty(run()))
