"""Measure summary projection at the verified-view boundary. Store signatures are exercised by test_summary."""

from __future__ import annotations

import json
import resource
import subprocess
import sys
import time

from datasets.dataset_support import build, facts
from knowledge.knowledge_support import AT, NONE, T0, decision_for, grant_for, key

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.datasets.materials import from_view
from dsi_intelligence.datasets.summary import summarize
from dsi_intelligence.datasets.use import use_subject


class View:
    """Synthetic equivalent of a released view. The fixture carries no evaluation cases."""

    def __init__(self, passages):
        self.release = {"generation": 1, "manifest_sha256": digest("invented release")}
        self.notice = {"sequence": 3, "sha256": digest("invented notice")}
        self.passages = passages

    def view(self, **_):
        return {
            "release": {**self.release, "channel": "synthetic", "expires_at": "2026-03-01T00:00:00Z"},
            "notice": self.notice, "passages": self.passages, "excluded": [],
        }

    def status(self):
        return {"active": self.release, "high": self.release, "notice": self.notice}

    def notice_state(self):
        return {**self.notice, "expires_at": "2026-02-02T00:00:00Z"}

    def recheck(self, _, ids):
        return {"same_state": True, "live": sorted(ids)}


def worker(size):
    passages = []
    for n in range(size):
        label = f"synthetic.{n:05}"
        source = key(label)
        text = f"Invented reserve example {chr(0x4e00+n)}"
        passages.append({
            "id": label, "digest": sha256(text), "text": text,
            "citation": {"source_id": source, "object_digest": digest(label), "revision": "rev_1"},
            "grant": grant_for(source, purposes=["evaluation"]), "lineage": [source], "access_class": "programme-internal",
            "source_state": "reviewed", "decision_checked": True, "depends_on": [], "original_ids": [], "supersedes": [],
            "valid_from": "2026-01-01T00:00:00Z", "review_expires_at": "2026-03-01T00:00:00Z",
        })
    given, store = [facts(p) for p in passages], View(passages)
    view = store.view()
    manifest = build(from_view(view, given), purpose="evaluation", as_of=AT, at=AT, release=view["release"])["manifest"]
    decision = decision_for(use_subject(manifest))
    before = time.perf_counter()
    result = summarize(
        manifest, store=store, facts=given, exclusion=NONE, decision=decision, built_by="builder-1",
        purpose="evaluation", now=lambda: T0, simulated=True,
    )
    print(json.dumps({
        "rows": size, "validated": result["items"], "seconds": round(time.perf_counter() - before, 3),
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
        "bytes": len(canonical(result).encode()), "digest": result["evidence_digest"],
    }))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(int(sys.argv[1]))
    else:
        for size in (1_000, 10_000):
            print(subprocess.check_output([sys.executable, "-m", "tests.datasets.bench_summary", str(size)], text=True).strip(), flush=True)
