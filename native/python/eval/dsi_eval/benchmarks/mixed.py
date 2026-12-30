"""Reproducible mixed-load replay. Scripted controls never establish model capacity."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from random import Random
from typing import Any

from ..core.canonical import digest, loads, seal
from ..core.errors import fail
from ..protocol.values import is_count, is_number
from .costs import percentile
from .native import NativeBench

LOADS = (1, 2, 4, 8)
KINDS = ("lookup", "quantitative", "generation", "review")
PHASES = ("plateau", "burst", "recovery")


def schedule(seed: int) -> list[dict[str, Any]]:
    """One frozen arrival stream for every load and both initial conditions."""
    rng = Random(seed)  # noqa: S311 - public replay ordering
    jobs: list[dict[str, Any]] = []
    for phase, first_ms, count, spacing in (("plateau", 0, 12, 150), ("burst", 2000, 12, 4), ("recovery", 3200, 8, 420)):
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
                }
            )
    return jobs


def _check_rows(work: dict[str, Any], result: dict[str, Any]) -> list[dict[str, Any]]:
    rows = result.get("measurements")
    jobs = work["jobs"]
    if result.get("schedule_digest") != digest(jobs) or result.get("open_reservations") != 0 or not isinstance(rows, list) or len(rows) != len(jobs):
        fail("failed", "mixed_workload_binding")
    for job, row in zip(jobs, rows, strict=True):
        if (
            not isinstance(row, dict)
            or any(row.get(k) != job[k] for k in ("id", "kind", "phase", "arrival_ms", "submitter"))
            or row.get("status") not in ("completed", "failed", "cancelled", "rejected")
            or type(row.get("checked")) is not bool
        ):
            fail("failed", "mixed_workload_result")
        for name in ("wall_ms", "queue_ms", "service_ms", "cancel_to_return_ms", "first_token_ms"):
            v = row.get(name)
            if (v is not None and (not is_number(v) or v < 0)) or (v is None and name == "wall_ms"):
                fail("failed", "mixed_invalid_latency")
        if row.get("service_ms") is not None and row["service_ms"] > row["wall_ms"]:
            fail("failed", "mixed_latency_order")
        if row["checked"] and row["status"] != "completed":
            fail("failed", "mixed_uncompleted_success")
    terminal = Counter(row["status"] for row in rows)
    reservations, settlements = result.get("ledger_reservations"), result.get("ledger_settlements")
    if (
        not is_count(reservations, 0)
        or not is_count(settlements, 0)
        or reservations != settlements
        or not is_count(result.get("tokens_charged"), 0)
        or result.get("outcomes") != dict(terminal)
        or not is_number(result.get("work_ms"))
        or result["work_ms"] <= 0
    ):
        fail("failed", "mixed_unreconciled_totals")
    return rows


def _summary(rows: list[dict[str, Any]], wall_ms: float) -> dict[str, Any]:
    counts = Counter(row["status"] for row in rows)
    verified = [x for x in rows if x["checked"]]
    return {
        "submitted": len(rows),
        "completed": counts["completed"],
        "failed": counts["failed"],
        "cancelled": counts["cancelled"],
        "rejected": counts["rejected"],
        "outstanding": 0,
        "fixture_verified": len(verified),
        "fixture_verified_per_minute": round(len(verified) * 60_000 / wall_ms, 2),
        "classes": {kind: {"submitted": sum(r["kind"] == kind for r in rows), "fixture_verified": sum(r["kind"] == kind for r in verified)} for kind in KINDS},
        "phases": {phase: {"submitted": sum(r["phase"] == phase for r in rows), "fixture_verified": sum(r["phase"] == phase for r in verified)} for phase in PHASES},
        "timing": {
            field: {"samples": sum(r.get(field) is not None for r in rows), **{f"p{p}": percentile([r.get(field) for r in rows], p) for p in (50, 95, 99)}}
            for field in ("wall_ms", "queue_ms", "service_ms", "first_token_ms", "cancel_to_return_ms")
        },
    }


def measure(spec: dict[str, Any], process: dict[str, Any]) -> dict[str, Any]:
    loads, seed, repeats = spec.get("loads", list(LOADS)), spec.get("seed", 299), spec.get("repeats", 3)
    budget, per_slot = spec.get("memory_budget_bytes"), spec.get("reservation_per_slot_bytes", 96 * 1024**2)
    if (
        spec.get("synthetic") is not True
        or not isinstance(loads, list)
        or not loads
        or not all(is_count(x, 1) and x in LOADS for x in loads)
        or len(set(loads)) != len(loads)
        or not is_count(seed, 0)
        or not is_count(repeats, 3)
        or repeats > 12
        or not is_count(budget, 1)
        or not is_count(per_slot, 64 * 1024**2)
    ):
        fail("usage", "invalid_mixed_plan")
    jobs = schedule(seed)
    plan: dict[str, Any] = {"seed": seed, "repeats": repeats, "loads": sorted(loads), "memory_budget_bytes": budget, "reservation_per_slot_bytes": per_slot, "jobs": jobs}
    native = NativeBench(process)
    sweeps = []
    for load in plan["loads"]:
        if load * per_slot > budget:
            sweeps.append({"load": load, "state": "skipped", "reason": "memory_preflight"})
            continue
        runs = []
        for warm in (False, True):
            for i in range(repeats):
                work = {"synthetic": True, "jobs": jobs, "parallel": load, "context_tokens": 4096, "memory_budget_bytes": budget, "warm": warm, "repeat": i}
                reply = native.call("mixed", work)
                result = reply["result"]
                rows = _check_rows(work, result)
                runs.append(
                    {
                        "warm": warm,
                        "repeat": i,
                        "wall_ms": result["work_ms"],
                        **_summary(rows, result["work_ms"]),
                        "process_peak_bytes": reply["process_peak_bytes"],
                        "gpu_peak_bytes": None,
                        "tokens_charged": result["tokens_charged"],
                        "measurement_digest": reply["digest"],
                        "below_memory_cap": reply["process_peak_bytes"] is not None and reply["process_peak_bytes"] <= budget,
                        "host_fingerprint": result["host_fingerprint"],
                        "model_digest": result["model_digest"],
                    }
                )
        if len({(r["host_fingerprint"], r["model_digest"]) for r in runs}) != 1:
            fail("drift", "mixed_host_or_model_changed")
        rates = [r["fixture_verified_per_minute"] for r in runs]
        sweeps.append({"load": load, "state": "scripted", "runs": runs, "fixture_verified_per_minute": {"min": min(rates), "max": max(rates), "p50": percentile(rates, 50)}})
    identities = {(r["host_fingerprint"], r["model_digest"]) for sweep in sweeps for r in sweep.get("runs", [])}
    if len(identities) > 1:
        fail("drift", "mixed_host_or_model_changed")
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
