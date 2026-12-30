"""Settings that should fit this machine, from what a model file says about itself. An estimate: only a trial measures.

    memory of the server = weights + slots x context x cache for each token + an allowance for buffers
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

from ..core.errors import fail
from ..inference.trials import machine
from .files import cache_bytes_per_token, gguf_facts, gguf_files_complete, open_inside

Json = dict[str, Any]
#: For compute buffers and the program. An assumption that no file contains.
ALLOWANCE = 512 * 1024 * 1024
_SLOTS, _STEP, _SHARE = (1, 2, 4, 8), 256, 0.8


def _row(parallel: int, *, weights: int, cache: int, allowance: int, budget: int, longest: int) -> Json:
    room = budget - weights - allowance
    context = longest if cache == 0 and room >= 0 else min(longest, max(room, 0) // (cache * parallel)) if cache else 0
    context -= context % _STEP
    return {"parallel": parallel, "context_tokens": context, "memory_bytes": weights + allowance + cache * parallel * context} if context else {
        "parallel": parallel, "context_tokens": None, "memory_bytes": None}


def plan(
    folder: str, files: Sequence[str], *, parallel: int = 1, budget_bytes: int | None = None, max_context: int | None = None, allowance_bytes: int = ALLOWANCE,
    free_bytes: int | None = None,
) -> Json:
    """budget_bytes: what the server may use, by default 80% of the memory that is free now. Unknown facts give no plan and no guess."""
    free = machine.free_memory() if free_bytes is None else free_bytes
    budget = budget_bytes if budget_bytes is not None else None if free is None else int(free * _SHARE)
    weights, first = 0, sorted(files)[0]
    for f in sorted(set(files)):
        with open_inside(folder, f) as h:
            weights += os.fstat(h.fileno()).st_size
    with open_inside(folder, first) as h:
        cache = cache_bytes_per_token(h)
    with open_inside(folder, first) as h:
        facts = gguf_facts(h)
    longest = facts["max_context_tokens"]
    if max_context is not None and longest is not None:
        longest = min(longest, max_context)
    missing = [n for n, v in (("cache_size", cache), ("context", longest), ("free_memory", budget)) if v is None]
    if not gguf_files_complete(files, facts["split_count"]):
        missing.append("weight_shards")
    rows = [] if missing else [
        _row(p, weights=weights, cache=cache or 0, allowance=allowance_bytes, budget=budget or 0, longest=longest or 0) for p in sorted({*_SLOTS, parallel})
    ]
    best = next((r for r in rows if r["parallel"] == parallel and r["context_tokens"]), None)
    return {
        "schema": "dsi.model-plan.v1", "machine": {**machine.describe(), "free_bytes": free}, "budget_bytes": budget, "weights_bytes": weights,
        "architecture": facts["architecture"],
        "cache_bytes_per_token": cache, "allowance_bytes": allowance_bytes, "max_context_tokens": longest, "options": rows,
        "result": "unknown" if missing else "fits" if best else "does_not_fit", "missing": missing,
        "serving": None if best is None else {**best, "memory_basis": "estimated"},
        "note": "An estimate for llama.cpp on main memory. Measure it with a trial. A separate graphics card was not looked at.",
    }


def checked(parallel: int, budget: int | None, context: int | None) -> None:
    if not 1 <= parallel <= 64 or (budget is not None and budget < 1) or (context is not None and context < _STEP):
        fail("usage", "invalid_arguments", f"--parallel 1 to 64, --max-context from {_STEP}")
