"""Reproducible mixed-load replay. Scripted controls never establish model capacity."""

from __future__ import annotations

from collections import Counter
from math import inf
from pathlib import Path
from random import Random
from typing import Any

from ..core.canonical import digest, loads, seal
from ..core.errors import fail
from ..protocol.values import equal, is_count, is_number
from .costs import percentile
from .native import NativeBench, mixed_registration, same_mixed_identity

LOADS = (1, 2, 4, 8)
KINDS = ("lookup", "quantitative", "generation", "review")
PHASES = ("plateau", "burst", "recovery")
ATTEMPTS = {"lookup": 0, "quantitative": 0, "generation": 1, "review": 2}


def schedule(seed: int, *, plateau_periods: int = 1, fault_probe: bool = False) -> list[dict[str, Any]]:
    """One frozen arrival stream for every load and both initial conditions."""
    rng = Random(seed)  # noqa: S311 - public replay ordering
    jobs: list[dict[str, Any]] = []
    extra = (plateau_periods - 1) * 1800
    windows = (("plateau", 0, 12 * plateau_periods, 150), ("burst", extra + 2000, 12, 4), ("recovery", extra + 3200, 8, 420))
    for phase, first_ms, count, spacing in windows:
        mix = [KINDS[i % len(KINDS)] for i in range(count)]
        rng.shuffle(mix)
        for n, kind in enumerate(mix):
            jobs.append(
                {
                    "id": len(jobs),
                    "phase": phase,
                    "kind": kind,
                    "arrival_ms": first_ms + n * spacing,
                    "deadline_ms": 850 if phase != "burst" else 450,
                    "context_bytes": 2300 if kind == "review" else 360,
                    "submitter": "noisy" if phase == "burst" and n % 3 != 0 else "ordinary",
                    "cancel_after_ms": 40 if phase == "plateau" and n == mix.index("review") else None,
                    **({"fault": True} if fault_probe and phase == "recovery" and n == 0 else {}),
                }
            )
    return jobs


def _check_rows(work: dict[str, Any], result: dict[str, Any]) -> list[dict[str, Any]]:
    rows = result.get("measurements")
    jobs = work["jobs"]
    open_count, elapsed = result.get("open_reservations"), result.get("work_ms")
    if (
        result.get("schedule_digest") != digest(jobs)
        or not is_count(open_count, 0)
        or open_count != 0
        or not isinstance(rows, list)
        or len(rows) != len(jobs)
        or not is_number(elapsed)
        or not 0 < elapsed < inf
    ):
        fail("failed", "mixed_workload_binding")
    for job, row in zip(jobs, rows, strict=True):
        if (
            not isinstance(row, dict)
            or any(not equal(row.get(k), job[k]) for k in ("id", "kind", "phase", "arrival_ms", "submitter"))
            or row.get("status") not in ("completed", "failed", "cancelled", "rejected")
            or type(row.get("checked")) is not bool
            or not is_count(row.get("attempts"), 0)
            or row["attempts"] > ATTEMPTS[job["kind"]]
            or not is_count(row.get("tokens_charged"), 0)
            or (row["attempts"] == 0 and row["tokens_charged"] != 0)
        ):
            fail("failed", "mixed_workload_result")
        for name in ("wall_ms", "admission_delay_ms", "queue_ms", "service_ms", "cancel_to_return_ms", "first_token_ms"):
            v = row.get(name)
            if (v is not None and (not is_number(v) or not 0 <= v < inf)) or (v is None and name in ("wall_ms", "admission_delay_ms")):
                fail("failed", "mixed_invalid_latency")
        wall, ingress = row["wall_ms"], row["admission_delay_ms"]
        queued, service, ttft, cancel = (row.get(k) for k in ("queue_ms", "service_ms", "first_token_ms", "cancel_to_return_ms"))
        epsilon = 0.01  # Float conversion of monotonic milliseconds.
        if (
            ingress > wall
            or job["arrival_ms"] + wall > elapsed + epsilon
            or (row["status"] == "completed" and wall > job["deadline_ms"] + epsilon)
            or (queued is None) != (service is None)
            or (service is None and (row["status"] in ("completed", "failed") or row["attempts"] != 0))
            or (queued is not None and abs(ingress + queued + service - wall) > epsilon)
            or (ttft is not None and (service is None or ttft > service + epsilon))
            or (cancel is not None and (row["status"] != "cancelled" or service is None or cancel > service + epsilon))
        ):
            fail("failed", "mixed_latency_order")
        if row["checked"] != (row["status"] == "completed"):
            fail("failed", "mixed_uncompleted_success")
    terminal = Counter(row["status"] for row in rows)
    reservations, settlements, outcomes = (result.get(k) for k in ("ledger_reservations", "ledger_settlements", "outcomes"))
    if (
        not is_count(reservations, 0)
        or not is_count(settlements, 0)
        or reservations != settlements
        or settlements != sum(r["attempts"] for r in rows)
        or not is_count(result.get("tokens_charged"), 0)
        or result["tokens_charged"] != sum(r["tokens_charged"] for r in rows)
        or not isinstance(outcomes, dict)
        or not all(is_count(x, 0) for x in outcomes.values())
        or outcomes != dict(terminal)
    ):
        fail("failed", "mixed_unreconciled_totals")
    return rows


def _summary(rows: list[dict[str, Any]], wall_ms: float, plateau_ms: int) -> dict[str, Any]:
    counts = Counter(row["status"] for row in rows)
    verified = [x for x in rows if x["checked"]]
    on_plateau = sum(r["phase"] == "plateau" and r["arrival_ms"] + r["wall_ms"] <= plateau_ms for r in verified)
    return {
        "submitted": len(rows),
        "completed": counts["completed"],
        "failed": counts["failed"],
        "cancelled": counts["cancelled"],
        "rejected": counts["rejected"],
        "outstanding": 0,
        "fixture_verified": len(verified),
        "fixture_verified_per_minute": round(len(verified) * 60_000 / wall_ms, 2),
        "fixture_verified_per_second": round(len(verified) * 1000 / wall_ms, 3),
        "plateau": {
            "window_ms": plateau_ms,
            "submitted": sum(r["phase"] == "plateau" for r in rows),
            "verified_inside_window": on_plateau,
            "fixture_verified_per_second": round(on_plateau * 1000 / plateau_ms, 3),
        },
        "classes": {
            kind: {
                "submitted": sum(r["kind"] == kind for r in rows),
                "fixture_verified": sum(r["kind"] == kind for r in verified),
                "outcomes": dict(Counter(r["status"] for r in rows if r["kind"] == kind)),
                "queue_p95_ms": percentile([r["queue_ms"] for r in rows if r["kind"] == kind], 95),
                "wall_p50_ms": percentile([r["wall_ms"] for r in rows if r["kind"] == kind], 50),
                "wall_p95_ms": percentile([r["wall_ms"] for r in rows if r["kind"] == kind], 95),
            }
            for kind in KINDS
        },
        "phases": {phase: {"submitted": sum(r["phase"] == phase for r in rows), "fixture_verified": sum(r["phase"] == phase for r in verified)} for phase in PHASES},
        "submitters": {
            who: {"submitted": sum(r["submitter"] == who for r in rows), "fixture_verified": sum(r["submitter"] == who for r in verified)} for who in ("ordinary", "noisy")
        },
        "timing": {
            field: {"samples": sum(r.get(field) is not None for r in rows), **{f"p{p}": percentile([r.get(field) for r in rows], p) for p in (50, 95, 99)}}
            for field in ("wall_ms", "admission_delay_ms", "queue_ms", "service_ms", "first_token_ms", "cancel_to_return_ms")
        },
    }


def measure(spec: dict[str, Any], process: dict[str, Any]) -> dict[str, Any]:
    loads, seed, repeats = spec.get("loads", list(LOADS)), spec.get("seed", 299), spec.get("repeats", 3)
    budget, per_slot = spec.get("memory_budget_bytes"), spec.get("reservation_per_slot_bytes", 96 * 1024**2)
    periods, faults = spec.get("plateau_periods", 1), spec.get("fault_probe", False)
    context, lookup = spec.get("context_tokens", 4096), spec.get("lookup_mode", "uncached")
    if (
        spec.get("synthetic") is not True
        or not isinstance(loads, list)
        or not loads
        or not all(is_count(x, 1) and x in LOADS for x in loads)
        or len(set(loads)) != len(loads)
        or not is_count(seed, 0)
        or not is_count(repeats, 3)
        or repeats > 12
        or not is_count(budget, 64 * 1024**2)
        or budget > 64 * 1024**3
        or not is_count(per_slot, 64 * 1024**2)
        or not is_count(periods, 1)
        or periods > 8
        or type(faults) is not bool
        or not is_count(context, 2048)
        or context > 4096
        or lookup not in ("cached", "uncached")
    ):
        fail("usage", "invalid_mixed_plan")
    identity = mixed_registration(process)
    native = NativeBench(process)
    if identity["memory_ceiling_bytes"] is not None and budget > identity["memory_ceiling_bytes"]:
        fail("refused", "mixed_memory_budget_exceeds_host")
    jobs = schedule(seed, plateau_periods=periods, fault_probe=faults)
    plateau_ms = 1800 * periods
    plan: dict[str, Any] = {
        "seed": seed,
        "repeats": repeats,
        "loads": sorted(loads),
        "memory_budget_bytes": budget,
        "reservation_per_slot_bytes": per_slot,
        "context_tokens": context,
        "lookup_mode": lookup,
        "plateau_ms": plateau_ms,
        "identity": identity,
        "runtime": {k: process[k] for k in ("executable_sha256", "runtime_sha256", "worker_sha256")},
        "jobs": jobs,
    }
    sweeps = []
    for load in plan["loads"]:
        if load * per_slot > budget:
            sweeps.append({"load": load, "state": "skipped", "reason": "memory_preflight"})
            continue
        runs = []
        for warm in (False, True):
            for i in range(repeats):
                work = {
                    "synthetic": True,
                    "jobs": jobs,
                    "parallel": load,
                    "context_tokens": context,
                    "memory_budget_bytes": budget,
                    "warm": warm,
                    "repeat": i,
                    "lookup_mode": lookup,
                }
                reply = native.call("mixed", work)
                result = reply["result"]
                if not same_mixed_identity(result.get("mixed_identity"), identity) or any(reply[k] != process[k] for k in ("runtime_sha256", "worker_sha256")):
                    fail("drift", "mixed_host_or_model_changed")
                rows = _check_rows(work, result)
                retrieved, queries = result.get("lookup_requests"), result.get("lookup_queries")
                if (
                    not is_count(retrieved, 0)
                    or not is_count(queries, 0)
                    or not queries <= retrieved <= len(rows)
                    or (lookup == "uncached" and queries != retrieved)
                    or (lookup == "cached" and queries > 1)
                ):
                    fail("failed", "mixed_lookup_counts")
                runs.append(
                    {
                        "warm": warm,
                        "repeat": i,
                        "wall_ms": result["work_ms"],
                        "worker_ms": reply["worker_ms"],
                        "external_ms": reply["external_ms"],
                        "warmup_ms": result["warmup_ms"],
                        "work_cpu_ms": result["work_cpu_ms"],
                        "process_cpu_ms": reply["process_cpu_ms"],
                        "visible_cpus": reply["visible_cpus"],
                        "lookup_requests": retrieved,
                        "lookup_queries": queries,
                        "worker_core_equivalents": round(result["work_cpu_ms"] / result["work_ms"], 3),
                        **_summary(rows, result["work_ms"], plateau_ms),
                        "process_peak_bytes": reply["process_peak_bytes"],
                        "gpu_peak_bytes": None,
                        "energy_joules": None,
                        "tokens_charged": result["tokens_charged"],
                        "metered_attempts": result["ledger_settlements"],
                        "measurement_digest": reply["digest"],
                        "below_memory_cap": reply["process_peak_bytes"] is not None and reply["process_peak_bytes"] <= budget,
                        "host_fingerprint": result["mixed_identity"]["host_fingerprint"],
                        "model_digest": result["mixed_identity"]["model_digest"],
                        "runtime_sha256": reply["runtime_sha256"],
                        "worker_sha256": reply["worker_sha256"],
                    }
                )
        rates = [r["fixture_verified_per_minute"] for r in runs]
        plateau_rates = [r["plateau"]["fixture_verified_per_second"] for r in runs]
        sweeps.append(
            {
                "load": load,
                "state": "scripted",
                "runs": runs,
                "fixture_verified_per_minute": {"min": min(rates), "max": max(rates), "p50": percentile(rates, 50)},
                "plateau_verified_per_second": {"min": min(plateau_rates), "max": max(plateau_rates), "p50": percentile(plateau_rates, 50)},
            }
        )
    return seal(
        {
            "schema": "dsi.mixed-workload-report.v1",
            "source": "scripted",
            "plan_digest": digest(plan),
            "schedule_digest": digest(jobs),
            "plan": plan,
            "sweeps": sweeps,
            "observed_operating_range": None,
            "operating_range_reason": "no_independently_accepted_model_work",
            "cost_per_accepted_micros": None,
        }
    )


def run(spec: dict[str, Any], path: str) -> dict[str, Any]:
    try:
        process = loads(Path(path).read_bytes())
    except (OSError, ValueError):
        fail("usage", "bad_benchmark_process_file")
    if not isinstance(process, dict):
        fail("usage", "bad_benchmark_process_spec")
    return measure(spec, process)
