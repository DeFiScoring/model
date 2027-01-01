"""Seeded research checks. Run with `python tests/specialists/quant_lab/bench_prediction_comparison.py`."""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from statistics import median, quantiles
from time import perf_counter
from tracemalloc import get_traced_memory, start, stop

from dsi_intelligence.specialists.quant_lab.comparison import Loss, by_observation, entity_clusters, observation, paired_gain
from dsi_intelligence.specialists.quant_lab.features import Example
from dsi_intelligence.specialists.quant_lab.metrics import interval

WORLDS = 120


def _decisions(entities: int, dates: int, *, linked: bool):
    result = {}
    for entity in range(entities):
        who = f"entity-{entity}"
        lineage = (f"feed-{entity // 2}",) if linked else ()
        for at in range(dates):
            e = Example(who, at, f"{who}/{at}", {}, "observed", at + 1, (), at, lineage=lineage)
            result[observation(0, e, 3)] = e
    return result


def simulate(kind: str, *, signal: float, linked: bool):
    expected = _decisions(16, 12, linked=linked)
    clusters = entity_clusters(expected)
    rng = random.Random(f"prediction-308/{kind}")
    summaries = {name: {"covered": 0, "positive": 0, "rejected_zero": 0, "widths": []} for name in ("row_groups", "linked_entities")}
    for world in range(WORLDS):
        effects = {cluster: rng.gauss(0, 0.35) for cluster in sorted(set(clusters.values()))}
        effect_scale = 1 if kind != "independent_rows" else 0
        delta = [signal + effect_scale * effects[clusters[k.entity]] + rng.gauss(0, 0.2) for k in expected]
        control = {k: Loss(k, max(0, x), False) for k, x in zip(expected, delta, strict=True)}
        candidate = {k: Loss(k, max(0, -x), False) for k, x in zip(expected, delta, strict=True)}
        results = {
            "row_groups": interval([(e.group, x) for e, x in zip(expected.values(), delta, strict=True)], seed=f"old/{world}"),
            "linked_entities": paired_gain(control, candidate, clusters, seed=f"new/{world}"),
        }
        for method, result in results.items():
            low, high = result["low"], result["high"]
            summary = summaries[method]
            summary["covered"] += low <= signal <= high
            summary["positive"] += low > 0
            summary["rejected_zero"] += low > 0 or high < 0
            summary["widths"].append(high - low)
    return {"experiment": kind, "worlds": WORLDS, "true_gain": signal, "methods": {
        name: {**{k: v for k, v in summary.items() if k != "widths"}, "median_width": round(median(summary["widths"]), 6)}
        for name, summary in summaries.items()}}


def _measure(operation: Callable):
    durations = []
    for _ in range(20):
        begin = perf_counter()
        operation()
        durations.append((perf_counter() - begin) * 1000)
    start()
    operation()
    peak = get_traced_memory()[1]
    stop()
    return {"p50_ms": round(median(durations), 3), "p95_ms": round(quantiles(durations, n=20, method="inclusive")[18], 3), "peak_bytes": peak}


def performance(entities: int):
    expected = _decisions(entities, 59, linked=False)
    control = [Loss(k, 0.5 + (i % 7) / 100, False) for i, k in enumerate(expected)]
    candidate = [Loss(k, 0.5 + (i % 5) / 100, False) for i, k in enumerate(expected)]

    def previous():
        return interval([(e.group, b.value - a.value) for e, b, a in zip(expected.values(), control, candidate, strict=True)], seed="benchmark")

    def paired():
        return paired_gain(by_observation(control, expected), by_observation(candidate, expected), entity_clusters(expected), seed="benchmark")

    return {"rows": len(expected), "entities": entities, "row_groups": _measure(previous), "linked_entities": _measure(paired)}


if __name__ == "__main__":
    for name, signal, linked in (("independent_rows", 0, False), ("shared_sources", 0, True), ("planted_gain", 0.4, True)):
        print(json.dumps(simulate(name, signal=signal, linked=linked)), flush=True)
    for count in (8, 80):
        print(json.dumps(performance(count)), flush=True)
