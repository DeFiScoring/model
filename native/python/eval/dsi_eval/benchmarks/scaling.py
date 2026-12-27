"""The scaling report: what the assumed scenario says about each host. Nothing in it is a measurement."""

from __future__ import annotations

import math
import platform
import time
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import loads
from ..core.errors import ROOT
from ..core.exact import from_double, round_to
from .budget import RUNTIME_OVERHEAD, footprint
from .economics import break_even_hours, decide, sensitivity
from .host import cpu_model
from .replay import decode_ceiling, make_mix, sweep
from .sheets import load_candidates, load_hosts
from .stress import simulate

Row = Mapping[str, Any]


def load_scenario() -> Any:
    return loads((ROOT / "benchmarks" / "scaling" / "scenario.v1.json").read_bytes())


def machine_for(host: Row, candidates: Sequence[Row], scenario: Row) -> dict[str, Any] | None:
    """The host as a machine for the replay, or None when its memory is unknown.

    A model with an unknown size or cache is left out, so the replay refuses its tasks as `unknown_model`.
    """
    if host["memory_bytes"]["v"] is None:
        return None
    plan, models = scenario["machine"], {}
    for c in candidates:
        if c["feasibility_only"]:
            continue
        need = footprint(c, {"context_tokens": plan["context_tokens"], "requests": 1})
        if need["ok"] and need["kv_bytes"] is not None:
            models[c["id"]] = {"weights_bytes": need["weights_bytes"], "own_bytes": need["kv_bytes"] + need["overhead_bytes"]}
    return {
        "memory_bytes": math.floor(host["memory_bytes"]["v"] * host["usable_fraction"]["v"]),
        "storage_bytes_per_s": plan["storage_bytes_per_s"],
        "workers": plan["workers"],
        "max_queue": plan["max_queue"],
        "models": models,
    }


def _replay(tasks: Sequence[Row], machine: Row, scenario: Row) -> dict[str, Any]:
    result = sweep(tasks=tasks, machine=machine, levels=scenario["levels"], max_wait_p95_ms=scenario["max_wait_p95_ms"])
    rows = result.pop("rows")
    levels = [{"load": r["load"], "swaps": r["swaps"], "inference_wait_ms_p95": r["queues"]["inference"]["wait_ms_p95"], "saturated": r["saturated"]} for r in rows]
    return {**result, "levels": levels}


def _break_even(inputs: Row) -> dict[str, Any]:
    found = break_even_hours(inputs)
    return {**found, "hours": None if found["hours"] is None else float(found["hours"])}


def _host_row(host: Row, candidates: Sequence[Row], tasks: Sequence[Row], scenario: Row) -> dict[str, Any]:
    machine, price = machine_for(host, candidates, scenario), host["price_usd"]["v"]
    ceilings = {c["id"]: decode_ceiling(c, host) for c in candidates if not c["feasibility_only"]}
    owned = host["kind"] == "unified" and price is not None
    return {
        "host": host["id"],
        "kind": host["kind"],
        "memory": host["memory_bytes"]["state"],
        "price": host["price_usd"]["state"],
        "decode_ceiling_tokens_per_s": {k: None if v is None else round_to(from_double(v)) for k, v in ceilings.items()},
        "replay": None if machine is None else _replay(tasks, machine, scenario),
        "break_even": sensitivity(lambda x: _break_even({**x, "price": price}), scenario["cost"], scenario["cost_ranges"]) if owned else None,
    }


def report(scenario: Any = None, candidates: Sequence[Row] | None = None, hosts: Sequence[Row] | None = None) -> dict[str, Any]:
    scenario = load_scenario() if scenario is None else scenario
    candidates = load_candidates()["candidates"] if candidates is None else candidates
    hosts = load_hosts()["hosts"] if hosts is None else hosts
    tasks = make_mix(scenario["mix"])
    # Nothing has been measured, so the decision gets no evidence.
    return {
        "schema": "dsi.scaling-report.v1",
        "evidence": "assumed",
        "overhead": RUNTIME_OVERHEAD,
        "tasks": len(tasks),
        "hosts": [_host_row(h, candidates, tasks, scenario) for h in hosts],
        "decision": decide({"all_measured": False}),
    }


def throughput(params: Row, seed: str) -> dict[str, Any]:
    """Times the simulation on this machine. The result describes this machine only.

    A path that touches the barrier stops early, so `path_steps` is the planned number and not the number done.
    """
    started = time.perf_counter()
    result = simulate(kind="touch", params=params, seed=seed, tolerance=0.005, max_paths=1 << 15)
    wall_ms = (time.perf_counter() - started) * 1000
    # Each block runs once and is used again, so the longest run holds them all. A finished run also has its check.
    path_steps = result["paths"] * (1 if result["reason"] == "path_limit" else 2) * result["steps"]
    return {
        "state": "measured",
        "cpu": cpu_model(),
        "threads": 1,
        "python": platform.python_version(),
        "path_steps": path_steps,
        "path_steps_are": "planned",
        "wall_ms": wall_ms,
        "path_steps_per_s": round_to(from_double(path_steps * 1000 / wall_ms)),
    }
