"""Measure build and recheck of deterministic synthetic historical cohorts."""

from __future__ import annotations

import json
import resource
import sys
import time

from datasets.dataset_support import AT, CUTS, build, grant
from datasets.test_historical import historical
from knowledge.knowledge_support import NONE

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.datasets.materials import from_observations
from dsi_intelligence.datasets.use import recheck_dataset


def measure(size: int) -> None:
    base = historical()
    rows = [
        historical(str(i), event="2026-01-05T00:00:00Z",
                   **({"known": "2026-04-04T00:00:00Z", "published_at": "2026-04-03T00:00:00Z"} if i % 2 else {}),
                   entity=f"synthetic-{i}", block={**base["block"], "number": str(i), "hash": "0x" + digest(i)})
        for i in range(size)
    ]
    start = time.perf_counter()
    materials = from_observations(rows, grants=[grant("feed")], role="oracle")
    manifest = build(materials, purpose="evaluation", split=CUTS)["manifest"]
    built = time.perf_counter()
    check = recheck_dataset(manifest, materials, at=AT, exclusion=NONE, withdrawn=[])
    finished = time.perf_counter()
    assert check["usable"] and len(manifest["items"]) == size
    print(json.dumps({
        "rows": size, "splits": manifest["counts"]["splits"], "manifest_digest": manifest["digest"],
        "build_seconds": round(built - start, 3), "recheck_seconds": round(finished - built, 3),
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
    }))


if __name__ == "__main__":
    measure(int(sys.argv[1]))
