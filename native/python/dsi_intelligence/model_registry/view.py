"""Gives the router what the registry knows. routing/router.py stays the only place that chooses a route.

A route names weights by their candidate ID. The registry adds which exact profile that means for this kind of task, and the
digest of the catalogue behind the choice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.errors import fail
from ..inference.providers.loopback import DIALECTS
from ..routing.router import create_router
from .documents import CLASSES, RISKS, Json
from .registry import Model, Registry


def _entry(m: Model, kind: str, statement: Json | None, refusals: Sequence[str]) -> Json:
    s = statement or {}
    measured = s.get("measured", {})
    return {
        "candidate": m.weights["id"], "model_id": m.id,
        # An identity that nobody checked on this machine is no identity.
        "digest": None if any(":" in r for r in refusals) else m.digest,
        "qualification_version": s.get("version", 0), "revoked": any("withdrawn" in r or "revoked" in r for r in refusals),
        "qualified": {kind: {"evidence_ref": f"model-qualification:{s['version']}", "expires_at": s["expires_at"]}} if statement else {},
        "max_context_tokens": s.get("max_context_tokens"), "required_bytes": m.profile["serving"]["memory_bytes"],
        "cost_per_accepted_micros": measured.get("cost_per_accepted_micros"), "features": list(DIALECTS[m.runtime["dialect"]]["features"]),
        "latency_ms_p95": {kind: measured["latency_ms_p95"]} if measured.get("latency_ms_p95") is not None else {},
    }


def routing_entries(registry: Registry, task: Mapping[str, Any], at: str) -> tuple[list[Json], Json]:
    """(entries for create_router(), {profile: reasons}). One entry for each candidate: the profile that is qualified for this task."""
    kind, best, whys = task.get("kind"), {}, {}
    for m in registry.models():
        if kind not in m.profile["tasks"]:
            continue
        if m.kind != "chat":
            whys[m.id] = ["not_a_chat_model"]
            continue
        statement, refusals = registry.qualification(m, str(kind), at)
        if statement is not None and not _covers(statement["scope"], task):
            statement, refusals = None, ["qualification_scope"]
        whys[m.id] = refusals
        old = best.get(m.weights["id"])
        if old is not None and old[1] is not None and statement is not None:
            # Two answers to one question. A person has to withdraw one of them.
            fail("refused", "ambiguous_qualification")
        if old is None or statement is not None:
            best[m.weights["id"]] = (m, statement, refusals)
    return [_entry(m, str(kind), s, r) for m, s, r in best.values()], whys


def _covers(scope: Mapping[str, str], task: Mapping[str, Any]) -> bool:
    given = ((CLASSES, task.get("classification"), scope["max_classification"]), (RISKS, task.get("risk"), scope["risk_ceiling"]))
    return all(v in order and order.index(v) <= order.index(most) for order, v, most in given)


def choose(
    registry: Registry, task: dict[str, Any], *, policy: Json, at: str, tools: Sequence[str] = (), budget_bytes: int | None = None,
    min_policy_version: int = 1, min_qualification: Mapping[str, int] | None = None,
) -> Json:
    """The decision of the router, with `registry_digest`, the reasons of the registry, and the parts of the chosen model."""
    entries, whys = routing_entries(registry, task, at)
    router = create_router(policy=policy, registry=entries, tools=tools, min_policy_version=min_policy_version, min_qualification=min_qualification)
    d = router.choose(task, at=at, budget_bytes=budget_bytes)
    chosen = registry.find(d["model_digest"]).identity() if d["decision"] == "route" and d["executor"] == "model" else None
    return {**d, "registry_digest": registry.digest, "registry_refusals": {k: v for k, v in whys.items() if v}, "identity": chosen}
