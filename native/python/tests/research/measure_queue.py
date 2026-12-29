"""Measure fresh research batches at 100, 200 or 1,000 synthetic gaps, one process per size."""

from __future__ import annotations

import argparse
import math
import resource
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1]))

from research.measure import timed
from research.research_support import AT, queue
from research.test_queue_concurrency import gaps

from dsi_intelligence.core import journal
from dsi_intelligence.core.canonical import digest, pretty


def measure(size: int, runs: int) -> dict:
    batch = gaps("bench", size)
    elapsed, read_counts, row_counts, sync_counts = [], [], [], []
    outputs = set()
    for _ in range(runs):
        reads = rows = syncs = 0
        read, fsync = journal.read_journal, journal.os.fsync

        def loaded(*args):
            nonlocal reads, rows
            result = read(*args)
            reads += 1
            rows += len(result[0])
            return result

        def synced(fd):
            nonlocal syncs
            syncs += 1
            return fsync(fd)

        with tempfile.TemporaryDirectory() as folder:
            q = queue(Path(folder)).q
            with patch.object(journal, "read_journal", loaded), patch.object(journal.os, "fsync", synced):
                ms, counts = timed(lambda: q.submit(batch, at=AT))
            assert counts == {"added": size, "updated": 0, "unchanged": 0, "covered": 0, "excluded": 0}
            outputs.add(digest(q.list(at=AT)))
            elapsed.append(round(ms, 2))
            read_counts.append(reads)
            row_counts.append(rows)
            sync_counts.append(syncs)
    assert len(outputs) == 1
    return {
        "gaps": size, "runs": runs, "p95_ms": sorted(elapsed)[math.ceil(0.95 * runs) - 1], "elapsed_ms": elapsed,
        "journal_reads": read_counts, "rows_decoded": row_counts, "fsyncs": sync_counts,
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "input": digest(batch), "output": outputs.pop(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("size", type=int, choices=(100, 200, 1_000))
    parser.add_argument("--runs", type=int, default=5, choices=range(1, 21))
    options = parser.parse_args()
    print(pretty(measure(options.size, options.runs)), end="")
