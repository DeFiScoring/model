"""Public synthetic benchmarks. Run with PYTHONPATH=. python tests/specialists/quant_lab/bench_observation_validity.py."""

from __future__ import annotations

import argparse
import json
import random
from copy import deepcopy
from statistics import median, quantiles
from time import perf_counter
from tracemalloc import get_traced_memory, start, stop

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets.facts import observation_id
from dsi_intelligence.specialists.quant_lab.features import build, number_of
from dsi_intelligence.specialists.quant_lab.metrics import best_threshold
from dsi_intelligence.specialists.quant_lab.synthetic import dataset


def measure(run, *, repeats=7):
    times = []
    for _ in range(repeats):
        before = perf_counter()
        run()
        times.append(perf_counter() - before)
    start()
    run()
    _, peak = get_traced_memory()
    stop()
    return {"repeats": repeats, "median_ms": round(1000 * median(times), 2), "p95_ms": round(1000 * quantiles(times, n=20, method="inclusive")[-1], 2),
            "peak_mib": round(peak / 2**20, 3)}


def markets(networks, horizon, *, replicas=1, repeats=7):
    data = dataset("liquidity-stress")
    manifest = deepcopy(data["manifest"])
    manifest["label"]["horizon_seconds"] = horizon * 86400
    rows = []
    for replica in range(replicas):
        ids = {}
        for original in data["rows"]:
            market = int(original["entity"].split("-")[-1])
            network = f"synthetic-{replica * networks + market % networks}"
            row = {**original, "scope": {**original["scope"], "network": network}, "correction_of": ids.get(original["correction_of"])}
            identity = observation_id(row)
            ids[original["id"]] = identity
            rows.append({**row, "id": identity})

    def replay():
        return build(manifest, rows, data["times"], until=data["until"])

    observed, audit = replay()
    return {"networks": networks * replicas, "horizon_days": horizon, "input_rows": len(rows),
            "scored": len(observed), "missing": audit["label_missing"], "pending": audit["label_not_known_yet"],
            **measure(replay, repeats=repeats)}


def rejected(text):
    try:
        number_of(text)
    except DsiError as error:
        if error.code == "value_not_a_number":
            return
        raise
    raise AssertionError("Oversized decimal was accepted")


def _parse_workload(long):
    for _ in range(10_000):
        rejected(long)


def sweep(n, bins):
    rng = random.Random(217)
    scores = [rng.randrange(bins) / bins for _ in range(n)] if bins else [i / n for i in range(n)]
    rng.shuffle(scores)
    outcomes = [rng.random() < 0.05 for _ in scores]
    return {"observations": n, "score_bins": bins or n, **measure(lambda: best_threshold(scores, outcomes, {"miss": 5, "false_alarm": 1}))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", action="store_true", help="Replay full observation histories at increasing sizes")
    if parser.parse_args().scale:
        for copies in (1, 8, 64):
            print(json.dumps(markets(1, 3, replicas=copies, repeats=5)), flush=True)
    else:
        print(json.dumps({
            "features": [markets(n, h) for n, h in ((1, 3), (2, 3), (8, 3), (8, 14), (8, 42))],
            "alarm": [sweep(n, bins) for n in (10_000, 100_000) for bins in (None, 40)],
            "oversized_decimal_10000_calls": measure(lambda: _parse_workload("9" * 100_000)),
        }, indent=2))
