"""Reproduce the accounting benchmark with a fixed retry and review for each task."""

import json
import sys
import time
from statistics import median

from dsi_eval.benchmarks.costs import cost_report
from dsi_eval.core.canonical import digest


def run(tasks: int):
    events, writers = [], {}
    rates = {
        "currency": "USD",
        "amortization_micros_per_hour": 200,
        "energy_micros_per_kwh": 1000,
        "services_micros": 0,
        "review_micros_per_hour": 0,
    }
    for i in range(tasks):
        task = f"synthetic.{i}"
        writers[task] = ["writer"]
        for attempt, outcome in enumerate(("failed", "completed")):
            events.append({"kind": "settle", "task_id": task, "attempt": attempt, "outcome": outcome, "wall_ms": 1_800_000, "energy_wh": 1})
        events.append({"kind": "review", "task_id": task, "attempt": 1, "actor": "reviewer", "decision": "accepted", "review_minutes": 0})

    cpu, wall = [], []
    for _ in range(7):
        start, process = time.perf_counter_ns(), time.process_time_ns()
        report = cost_report(events, rates, writers)
        cpu.append((time.process_time_ns() - process) / 1e6)
        wall.append((time.perf_counter_ns() - start) / 1e6)
    assert (report["accepted"], report["failed_attempts"], report["per_accepted_micros"]) == (tasks, tasks, 202)
    return {
        "tasks": tasks,
        "attempts": 2 * tasks,
        "rounds": len(cpu),
        "wall_p50_ms": round(median(wall), 2),
        "cpu_p50_ms": round(median(cpu), 2),
        "per_accepted_micros": report["per_accepted_micros"],
        "report_digest": digest(report),
    }


if __name__ == "__main__":
    print(json.dumps([run(int(n)) for n in sys.argv[1:] or ("1000", "2000")]))
