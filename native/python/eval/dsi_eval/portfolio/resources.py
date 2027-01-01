"""Compare observations only within a predeclared resource experiment."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import inf
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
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
PINS = ("runtime_sha256", "profile_sha256", "quantization_sha256", "machine_sha256", "measurement_policy_sha256")
MIN_RUNS = 20


def _nonnegative(value: Any) -> bool:
    return is_number(value) and 0 <= value < inf


def limit_problems(limits: Any) -> list[str]:
    if not isinstance(limits, Mapping):
        return ["limits"]
    extra = set(limits) - {*LIMITS, "context_tokens", "loads", "registration"}
    if extra or not all(k in limits and _nonnegative(limits[k]) for k in LIMITS):
        return ["limits"]
    if not all(is_count(limits[k], 0) for k in ("max_peak_bytes", "max_swap_bytes")):
        return ["limits"]
    loads, registered = limits.get("loads"), limits.get("registration")
    usable = isinstance(loads, list) and len(loads) >= 2 and all(is_count(x, 1) for x in loads) and len(set(loads)) == len(loads)
    if "registration" in limits and (
        not isinstance(registered, Mapping)
        or not exactly(registered, (*PINS, "latency_population"))
        or not all(is_digest(registered[k]) for k in PINS)
        or registered["latency_population"] not in ("paired", "independent")
    ):
        return ["limits"]
    return [] if usable and is_count(limits.get("context_tokens"), 1) else ["limits"]


def _identity_problems(t: Json, limits: Json, weights: str, host: str) -> list[str]:
    identity = t.get("identity")
    if not isinstance(identity, Mapping) or identity.get("weights_sha256") != weights or not is_digest(identity.get("runtime_sha256")):
        return ["other_artifact"]
    if not all(is_digest(identity.get(k)) for k in PINS):
        return ["missing_identity_linkage"]
    registered = limits.get("registration")
    missing = [] if registered is not None else ["missing_registration"]
    if registered is not None and any(identity[k] != registered[k] for k in PINS):
        missing.append("other_measurement_identity")
    if t.get("host") != host:
        missing.append("other_host")
    if not equal(t.get("context_tokens"), limits["context_tokens"]):
        missing.append("other_context")
    if not is_digest(t.get("measurement_id")):
        missing.append("missing_measurement_id")
    return missing


def _population(t: Json, registered: Json) -> list[str]:
    warm = t.get("warm")
    if not isinstance(warm, Mapping):
        return ["invalid:warm"]
    runs = warm.get("runs")
    if not is_count(runs, 0):
        return ["invalid:runs"]
    if runs < MIN_RUNS:
        return ["too_few_runs"]
    if any(not is_count(warm.get(k), MIN_RUNS) or warm[k] > runs for k in ("wall_samples", "ttft_samples", "decode_samples")):
        return ["invalid:sample_denominators"]
    if warm.get("latency_population") != registered["latency_population"]:
        return ["other_latency_population"]
    if warm["latency_population"] == "paired":
        if warm["ttft_samples"] != warm["wall_samples"]:
            return ["invalid:sample_denominators"]
        first, total = warm.get("ttft_ms_p95"), warm.get("wall_ms_p95")
        if is_number(first) and is_number(total) and first >= 0 and total >= 0 and float(first) > float(total):
            return ["invalid:latency_order"]
    return []


def _gpu(t: Json) -> list[str]:
    gpu = t.get("gpu")
    if gpu is None:
        return []
    if not exactly(gpu, ("samples", "peak_bytes", "utilization_basis_points")) or not is_count(gpu["samples"], 1):
        return ["invalid:gpu"]
    use, peak = gpu["utilization_basis_points"], gpu["peak_bytes"]
    return [] if ((use is None or is_count(use, 0) and use <= 10_000) and (peak is None or is_count(peak, 0))) else ["invalid:gpu"]


def _cpu(t: Json) -> list[str]:
    cpu = t.get("cpu")
    if cpu is None:
        return []
    if not exactly(cpu, ("wall_ms", "process_ms", "visible_cpus")):
        return ["invalid:cpu"]
    wall, used, visible = (cpu[k] for k in ("wall_ms", "process_ms", "visible_cpus"))
    if not is_number(wall) or wall <= 0 or not _nonnegative(used) or not is_count(visible, 1) or used > wall * visible:
        return ["invalid:cpu"]
    return []


def _trial_problems(t: Json, limits: Json, weights: str, host: str) -> tuple[list[str], list[str]]:
    """(credible limit breaches, reasons evidence is unusable)."""
    if not sealed(t) or t.get("kind") != "measured" or t.get("synthetic") is not False:
        return [], ["not_a_measurement"]
    if missing := _identity_problems(t, limits, weights, host):
        return [], missing
    outcome = t.get("outcome")
    if outcome in ("load_failed", "run_failed"):
        return [f"trial_{outcome}"], []
    if outcome != "completed":
        return [], ["uncompleted_trial"]
    missing = _population(t, limits["registration"]) + _gpu(t) + _cpu(t)
    against = []
    for name, path in LIMITS.items():
        value = get(t, *path)
        if value is None:
            missing.append(f"unknown:{name}")
        elif not (is_count(value, 0) if name.endswith("_bytes") else _nonnegative(value)):
            missing.append(f"invalid:{name}")
        elif value > limits[name] if name.startswith("max_") else value < limits[name]:
            against.append(f"outside:{name}")
    return against, missing


def resource_verdict(trials: Sequence[Any], limits: Any, *, weights: str, host: str) -> Json:
    """Check all declared loads. Legacy rows remain inspectable and cannot establish comparability."""
    if limit_problems(limits) or not is_digest(weights) or not isinstance(host, str) or not host:
        raise TypeError("limits")
    against: list[str] = []
    missing: list[str] = []
    comparable: dict[str, str] = {}
    gpu_coverage: dict[str, bool] = {}
    cpu_coverage: dict[str, bool] = {}
    cpu_capacities: set[int] = set()
    seen: set[str] = set()
    for trial in trials:
        if (
            get(trial, "schema") == "dsi.benchmark-observation.v1"
            and get(trial, "source") == "trial_receipt"
            and sealed(trial)
            and is_digest(get(trial, "result", "receipt_digest"))
        ):
            missing.append("native_trial_missing_registered_scope_and_context")
            continue
        load = get(trial, "requests")
        if not is_count(load, 1) or load not in limits["loads"]:
            missing.append("unexpected_load")
        measurement = get(trial, "measurement_id")
        if is_digest(measurement):
            if measurement in seen:
                missing.append("repeated_measurement_id")
            seen.add(measurement)
    for load in sorted(limits["loads"]):
        mine = [t for t in trials if equal(get(t, "requests"), load)]
        if len(mine) != 1:
            missing.append(f"load_{load}:{'unrun' if not mine else 'more_than_one_trial'}")
            continue
        bad, unknown = _trial_problems(mine[0], limits, weights, host)
        against += [f"load_{load}:{x}" for x in bad]
        missing += [f"load_{load}:{x}" for x in unknown]
        if not unknown:
            comparable[str(load)] = mine[0]["digest"]
            gpu_coverage[str(load)] = mine[0]["outcome"] == "completed" and get(mine[0], "gpu", "peak_bytes") is not None
            visible = get(mine[0], "cpu", "visible_cpus") if mine[0]["outcome"] == "completed" else None
            cpu_coverage[str(load)] = visible is not None
            if visible is not None:
                cpu_capacities.add(visible)
    if len(cpu_capacities) > 1:
        missing.append("mixed_cpu_capacity")
    verdict = "defer" if missing else "stop" if against else "go"
    return seal(
        {
            "schema": "dsi.portfolio-resources/2",
            "verdict": verdict,
            "against": against,
            "missing": sorted(set(missing)),
            "trials": sorted({t["digest"] for t in trials if sealed(t)}),
            "by_load": comparable,
            "gpu_peak_coverage": gpu_coverage,
            "cpu_coverage": cpu_coverage,
            "limits_digest": digest(limits),
            "identity": {"host": host, "weights_sha256": weights, "registration": limits.get("registration")},
        }
    )
