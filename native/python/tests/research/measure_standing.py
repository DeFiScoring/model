"""Measure fresh advice lookups over synthetic authority operations, without caching positive standing between reads."""

from __future__ import annotations

import argparse
import math
import resource
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from approvals.approval_support import CONTEXT, Rust, StandIn, decision_in, now_ms
from memory.memory_support import NONE
from research.measure import experience, timed

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.core.canonical import digest, pretty
from dsi_intelligence.core.journal import Journal
from dsi_intelligence.core.times import iso
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.access import open_access
from dsi_intelligence.memory.admission import experience_subject
from dsi_intelligence.memory.store import open_memory


def measure(count: int, runs: int, installed: bool) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        world = (Rust if installed else StandIn)(root)
        at = iso(now_ms())
        values, events = [experience(i) for i in range(count)], []
        for value in values:
            request = request_of("experience_admit", "memory", CONTEXT, experience_subject(value, []), ["model-writer"])
            envelope = world.approve(request)
            ticket = world.service.begin(request, envelope)["ticket"]
            world.service.confirm(ticket)
            assert world.service.finish(ticket, "done") == "done"
            events.append({
                "type": "admit", "authenticated": True, "at": at, "experience": value, "receipt_digests": [],
                "decision_digest": digest(decision_in(envelope)), "revocation_sequence": 0,
                "authority": {"attempt": ticket["attempt"], "request": request},
            })

        assert len(Journal(dir=root / "verified", watermark=root / "marks" / "verified.json").append_batch(lambda _: events)) == count
        calls = 0

        def standing(reference):
            nonlocal calls
            calls += 1
            return world.service.reference_standing(reference)

        access = open_access(open_memory(
            attempts=root / "attempts", verified=root / "verified", watermarks=root / "marks", standing=standing,
            impact=create_impact_map(), revocations=lambda: {"sequence": 0, "withdrawn": []}, exclusion=NONE,
        ))
        times, counts, outputs = [], [], set()
        for _ in range(runs):
            calls = 0
            elapsed, result = timed(lambda: access.advice(repo=values[0]["repo"], as_of=at))
            assert len(result["advice"]) == calls == count
            times.append(round(elapsed, 2))
            counts.append(calls)
            outputs.add(digest([hit["id"] for hit in result["advice"]]))
        assert len(outputs) == 1
        return {
            "backend": "installed" if installed else "stand-in", "decisions": count, "runs": runs, "standing_checks": counts,
            "authority_reads_per_lookup": 2 * count, "elapsed_ms": times, "p95_ms": sorted(times)[math.ceil(0.95 * runs) - 1],
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "input": digest(values), "output": outputs.pop(),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decisions", type=int, choices=(100, 1_000))
    parser.add_argument("--runs", type=int, default=5, choices=range(1, 21))
    parser.add_argument("--installed", action="store_true")
    options = parser.parse_args()
    print(pretty(measure(options.decisions, options.runs, options.installed)), end="")
