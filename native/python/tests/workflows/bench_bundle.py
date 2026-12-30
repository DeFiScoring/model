"""Measure bundle I/O, retained payloads, Python peak and RSS in fresh Linux processes.

From native/python, run python -m tests.workflows.bench_bundle.
"""

from __future__ import annotations

import json
import os
import resource
import sys
import tempfile
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import quantiles
from subprocess import check_output

from dsi_intelligence.workflows import bundle

MODES = {
    "status": {"report.json"},
    "publisher": {"report.json", "evidence.json", "calculation.ndjson"},
    "replay": {"report.json", "record.json", "request.json", "cohort.json"},
    "full": None,
}
MIB = 1024 * 1024


def worker(folder: str, name: str, mode: str, readers: int) -> None:
    lock, original = threading.Lock(), os.read
    read_bytes = 0

    def counted(fd: int, n: int) -> bytes:
        nonlocal read_bytes
        block = original(fd, n)
        with lock:
            read_bytes += len(block)
        return block

    os.read = counted
    times, retained = [], 0
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    tracemalloc.start()
    try:
        for _ in range(3):
            start = threading.Barrier(readers)

            def read() -> tuple[float, dict[str, bytes]]:
                start.wait()
                before = time.perf_counter()
                names = MODES[mode]
                files = bundle.read(Path(folder), name) if names is None else bundle.read_selected(Path(folder), name, names).files
                return (time.perf_counter() - before) * 1000, files

            with ThreadPoolExecutor(max_workers=readers) as pool:
                results = list(pool.map(lambda _: read(), range(readers)))
            retained = max(retained, sum(len(v) for _, files in results for v in files.values()))
            times.extend(ms for ms, _ in results)
            del results
        _, peak = tracemalloc.get_traced_memory()
    finally:
        os.read = original
        tracemalloc.stop()
    print(json.dumps({
        "readers": readers, "mode": mode, "read_bytes_per_reader": read_bytes // len(times), "retained_bytes": retained,
        "peak_payload_mib": round(peak / MIB, 2), "peak_rss_delta_mib": round((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - rss) / 1024, 2),
        "p95_ms": round(quantiles(times, n=20, method="inclusive")[-1], 2),
    }))


def main() -> None:
    modes = sys.argv[1:] or list(MODES)
    for mib in (1, 16, 64):
        with tempfile.TemporaryDirectory() as folder:
            files = {name: b"{}\n" for name in bundle.NAMES if name != "specialist.json"}
            files["cohort.json"] = files["calculation.ndjson"] = b"x" * (mib * MIB)
            name = bundle.save(Path(folder), files)
            del files
            for readers in (1, 4):
                for mode in modes:
                    output = check_output([sys.executable, "-m", "tests.workflows.bench_bundle", "--worker", folder, name, mode, str(readers)], text=True)
                    print(json.dumps({"input_mib": mib, **json.loads(output)}), flush=True)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker(*sys.argv[2:5], int(sys.argv[5]))
    else:
        main()
