"""Measure preflight over one synthetic grant and reviewed fact per candidate."""

from __future__ import annotations

import json
import resource
import subprocess
import sys
import time

from datasets.dataset_support import facts
from knowledge.knowledge_support import AT, NONE, grant_for, key

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.datasets.preflight import preflight
from dsi_intelligence.knowledge.release.record import record_id


def worker(size):
    candidates = []
    grants = []
    reviewed = []
    for n in range(size):
        label = f"invented.{n}"
        source = key(label)
        content = sha256(label)
        candidate = {"citation": {"source_id": source}, "passage_digest": content, "access_class": "programme-internal"}
        candidates.append(candidate)
        grants.append(grant_for(source))
        reviewed.append(facts({"id": record_id(candidate), "digest": content}))
    before = time.perf_counter()
    result = preflight(candidates=candidates, grants=grants, facts=reviewed, exclusion=NONE, grant_purpose="engineering", audience="programme", at=AT)
    print(json.dumps({
        "rows": size, "ready": result["status"]["ready"], "seconds": round(time.perf_counter() - before, 3),
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
    }))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(int(sys.argv[1]))
    else:
        for size in (1_000, 10_000):
            print(subprocess.check_output([sys.executable, "-m", "tests.datasets.bench_preflight", str(size)], text=True).strip(), flush=True)
