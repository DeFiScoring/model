"""Does a measured trial (`benchmarks.trials`) stay inside the limits that were fixed for the machine? Unknown is never inside."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import is_digest, seal, sealed
from ..protocol.values import equal, exactly, get, is_count, is_number

Json = dict[str, Any]
LIMITS: Mapping[str, tuple[str, ...]] = {
    "max_ttft_ms_p95": ("warm", "ttft_ms_p95"),
    "max_wall_ms_p95": ("warm", "wall_ms_p95"),
    "max_load_ms": ("load_ms",),
    "max_peak_bytes": ("peak_bytes",),
    "max_swap_bytes": ("swap_bytes",),
    "min_decode_tokens_per_s_p50": ("warm", "decode_tokens_per_s_p50"),
}
MIN_RUNS = 20


def limit_problems(limits: Any) -> list[str]:
    if not exactly(limits, (*LIMITS, "context_tokens", "loads")):
        return ["limits"]
    numbers = all(is_number(limits[k]) and limits[k] >= 0 for k in LIMITS)
    loads = limits["loads"]
    usable = isinstance(loads, list) and len(loads) >= 2 and all(is_count(x, 1) for x in loads) and len(set(loads)) == len(loads)
    return [] if numbers and is_count(limits["context_tokens"], 1) and usable else ["limits"]


def _trial_problems(t: Any, limits: Json, weights: str, host: str) -> tuple[list[str], list[str]]:
    """(against, missing) of one trial."""
    if not sealed(t) or t.get("kind") != "measured" or t.get("synthetic") is not False:
        return [], ["not_a_measurement"]
    if t.get("outcome") != "completed":
        return [f"trial_{t.get('outcome')}"], []
    missing = [] if get(t, "identity", "weights_sha256") == weights and is_digest(get(t, "identity", "runtime_sha256")) else ["other_artifact"]
    if t.get("host") != host:
        missing.append("other_host")
    if not equal(t.get("context_tokens"), limits["context_tokens"]):
        missing.append("other_context")
    runs = get(t, "warm", "runs")
    if not is_count(runs, MIN_RUNS):
        missing.append("too_few_runs")
    against = []
    for name, path in LIMITS.items():
        value = get(t, *path)
        if not is_number(value):
            missing.append(f"unknown:{name}")
        elif value > limits[name] if name.startswith("max_") else value < limits[name]:
            against.append(f"outside:{name}")
    return against, missing


def resource_verdict(trials: Sequence[Any], limits: Any, *, weights: str, host: str) -> Json:
    """One trial for each registered load. Without all of them nothing is known about the machine under work."""
    if limit_problems(limits) or not is_digest(weights):
        raise TypeError("limits")
    against: list[str] = []
    missing: list[str] = []
    for load in limits["loads"]:
        mine = [t for t in trials if equal(get(t, "requests"), load)]
        if len(mine) != 1:
            missing.append(f"load_{load}:{'unrun' if not mine else 'more_than_one_trial'}")
            continue
        bad, unknown = _trial_problems(mine[0], limits, weights, host)
        against += [f"load_{load}:{x}" for x in bad]
        missing += [f"load_{load}:{x}" for x in unknown]
    digests = [t["digest"] for t in trials if sealed(t)]
    verdict = "stop" if against and not any("other_" in m or "not_a_measurement" in m for m in missing) else "defer" if missing or against else "go"
    return seal({"schema": "dsi.portfolio-resources/1", "verdict": verdict, "against": against, "missing": missing, "trials": digests})
