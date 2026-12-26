"""The memory budget of one candidate on one machine. An unknown part never becomes a fit."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from ..core.errors import fail
from .sheets import FIXED_CACHE, Sheet, check_candidate, positive, sized_from_active, whole

# A planning assumption for runtime buffers and graph memory, until a trial measures it.
RUNTIME_OVERHEAD = {"fixed_bytes": 1_000_000_000, "share_of_weights": 0.05, "state": "estimated", "how": "assumption"}
_FIXED_BYTES, _SHARE = 1_000_000_000, 0.05


def _cache_bytes(candidate: Sheet, context_tokens: int, requests: int) -> Any:
    """None when a part is unknown. A sheet without the fixed part says that the model has none."""
    per_token = candidate["kv_bytes_per_token"]["v"]
    fixed = candidate[FIXED_CACHE]["v"] if FIXED_CACHE in candidate else 0
    if not positive(per_token) or fixed is None:
        return None
    return (per_token * context_tokens + fixed) * requests


def footprint(candidate: Sheet, workload: Mapping[str, Any]) -> dict[str, Any]:
    """Memory of one loaded model: all weights, one cache for each request at full context, and overhead."""
    context_tokens: Any = workload.get("context_tokens")
    requests: Any = workload.get("requests")
    if not (whole(context_tokens) and whole(requests) and context_tokens >= 1 and requests >= 1):
        fail("usage", "bad_workload")
    if check_candidate(candidate):
        return {"ok": False, "reason": "sized_from_active_parameters" if sized_from_active(candidate) else "invalid_candidate"}
    weights = candidate["weights_bytes"]["v"]
    if weights is None:
        return {"ok": False, "reason": "weights_unknown"}
    # Without the total nobody can see whether the size was worked out from the active parameters only.
    if candidate["parameters"]["total"]["v"] is None:
        return {"ok": False, "reason": "total_parameters_unknown"}
    cache = _cache_bytes(candidate, int(context_tokens), int(requests))
    overhead = math.ceil(_FIXED_BYTES + weights * _SHARE)
    known = weights + overhead + (cache or 0)
    return {
        "ok": True,
        "weights_bytes": weights,
        "kv_bytes": cache,
        "overhead_bytes": overhead,
        "total_bytes": None if cache is None else known,
        "at_least_bytes": known,
        "state": "estimated",
    }


def fit(candidate: Sheet, host: Any, workload: Mapping[str, Any]) -> dict[str, Any]:
    """`fits` is True, False or None for unknown. Memory of separate machines never adds up, so a list is refused."""
    if isinstance(host, list | tuple):
        return {"fits": False, "reason": "independent_machines_cannot_pool"}
    need = footprint(candidate, workload)
    if not need["ok"]:
        return {"fits": False, "reason": need["reason"]}
    memory, share = host["memory_bytes"]["v"], host["usable_fraction"]["v"]
    if not (positive(memory) and positive(share)):
        return {"fits": None, "reason": "host_memory_unknown", "footprint": need}
    budget = math.floor(memory * share)

    def result(fits: bool | None, reason: str, **more: Any) -> dict[str, Any]:
        return {"fits": fits, "reason": reason, "budget_bytes": budget, **more, "footprint": need}

    if need["at_least_bytes"] > budget:
        return result(False, "over_budget", headroom_bytes=budget - need["at_least_bytes"])
    if need["total_bytes"] is None:
        return result(None, "kv_unknown")
    limit = candidate["max_context_tokens"]["v"]
    if limit is None:
        return result(None, "context_limit_unknown")
    if workload["context_tokens"] > limit:
        return result(False, "context_over_model_limit")
    return result(True, "fits", headroom_bytes=budget - need["total_bytes"])
