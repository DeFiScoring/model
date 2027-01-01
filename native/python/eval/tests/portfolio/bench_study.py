"""Reproduce the public rehearsal and measure the evaluator at two fixed cohort sizes."""

import json
import resource
import statistics
import time

from dsi_eval.portfolio.capabilities import load
from dsi_eval.portfolio.study import study

from . import support as s
from .test_study import plan


def workload(capability, cases_per_side):
    register = load()
    arms = [*s.ARMS, s.arm("lookup", "retrieval"), s.arm("panel", "routed-specialists"), s.arm("adapter", "adapted-model")]
    frozen = plan(
        capability=capability,
        cases=s.cases(cases_per_side, cases_per_side, capability=capability),
        arms=arms,
        register=register,
        split="development",
    )
    runs = [s.run(frozen, arm["id"], lambda i, n=n: i % 5 <= n, evidence="test-double") for n, arm in enumerate(arms)]
    return frozen, runs, register


def main():
    register = load()
    reports = [study(*workload(c["id"], 16), now=s.NOW) for c in register["capabilities"] if c["judged_by"] == "observations"]
    samples = []
    for side in (16, 32):
        args = workload("protocol-intelligence", side)
        times = []
        for _ in range(5):
            start = time.perf_counter()
            result = study(*args, now=s.NOW)
            times.append((time.perf_counter() - start) * 1000)
        samples.append(
            {
                "cases": side * 2,
                "attempts": sum(r["attempts"]["eligible"] for r in result["arms"]),
                "median_ms": round(statistics.median(times), 3),
                "max_ms": round(max(times), 3),
                "report": result["digest"],
            }
        )
    print(
        json.dumps(
            {
                "evidence": "synthetic_rehearsal",
                "reports": [
                    {
                        "capability": r["capability"],
                        "plan": r["plan"],
                        "digest": r["digest"],
                        "baseline": r["baseline"]["candidate"],
                        "qualified": r["qualified"],
                        "paired_differences": [a["comparison"]["accepted_task"]["difference"] for a in r["arms"] if a["comparison"]],
                    }
                    for r in reports
                ],
                "load": samples,
                "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
