"""Chooses one local route for a task and explains the choice.

Order: deterministic tools first, then the qualified local model with the lowest measured cost. When nothing qualifies the
answer is to abstain. This file never considers a hosted route.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.cancel import CancelToken
from ..core.canonical import digest, u16
from ..core.errors import fail
from ..core.kit import is_digest, is_int
from ..core.times import utc_ms

POLICY_FILE = Path(__file__).with_name("policy.v1.json")
_RISKS = ("low", "medium", "high")
_CLASSES = ("public", "internal", "confidential", "restricted")


def load_policy() -> dict[str, Any]:
    """The proposed policy of this package. No model is qualified, so every model route abstains."""
    return json.loads(POLICY_FILE.read_text("utf-8"))


def _up_to(order: Sequence[str], value: object, ceiling: object) -> bool:
    return value in order and ceiling in order and order.index(value) <= order.index(ceiling)


def _at_most(a: Any, b: Any) -> bool:
    """False when one of them is not a number, so an unknown value never passes."""
    numbers = all(type(x) in (int, float) for x in (a, b))
    return numbers and a <= b


def check_policy(p: Any) -> dict[str, Any]:
    if not isinstance(p, dict) or p.get("schema") != "dsi.routing-policy.v1" or not is_int(p.get("version"), 1) or not isinstance(p.get("routes"), list):
        fail("usage", "bad_policy")
    if len({r.get("id") for r in p["routes"]}) != len(p["routes"]):
        fail("usage", "duplicate_route")
    for r in p["routes"]:
        known = r.get("executor") in ("tool", "model") and r.get("risk_ceiling") in _RISKS and r.get("max_classification") in _CLASSES
        if not known or not r.get("kinds"):
            fail("usage", "bad_route")
    return p


class Router:
    """Use create_router()."""

    def __init__(
        self, policy: dict[str, Any], registry: Sequence[dict[str, Any]], tools: Sequence[str], min_policy_version: int, min_qualification: Mapping[str, int],
    ) -> None:
        check_policy(policy)
        if policy["version"] < min_policy_version:
            fail("drift", "policy_downgrade")
        self.policy_digest = digest(policy)
        self._policy, self._registry, self._tools, self._min_qualification = policy, registry, tools, min_qualification

    def choose(self, task: dict[str, Any], *, at: str, budget_bytes: int | None = None) -> dict[str, Any]:
        """task: {kind, risk, classification, context_tokens, model_id?, author_family?, needs?, max_latency_ms?, exclude?}

        needs and max_latency_ms are checked against measured values. An unmeasured one refuses the route.
        The ladder excludes already attempted artifact digests with exclude_model_digests.
        at: contract time. budget_bytes: memory that one machine has free for a model.
        """
        now = utc_ms(at)
        if now is None:
            fail("usage", "bad_time")
        considered: list[dict[str, Any]] = []
        usable: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
        for r in self._policy["routes"]:
            if task.get("kind") not in r["kinds"] or r["id"] in task.get("exclude", ()):
                continue
            gate, model = self._gate(r, task, now, budget_bytes)
            if gate is None and model is not None and model["digest"] in task.get("exclude_model_digests", ()):
                gate = "already_attempted"
            considered.append({"route": r["id"], "eligible": gate is None, "gate": gate})
            if gate is None:
                usable.append((r, model))
        base = {
            "schema": "dsi.route-decision.v1", "policy_version": self._policy["version"], "policy_digest": self.policy_digest, "task_kind": task.get("kind"),
            "considered": considered,
        }

        def abstain(reason: str) -> dict[str, Any]:
            return {**base, "decision": "abstain", "reason": reason, "route": None, "model_id": None, "model_digest": None}

        if "model_id" in task:
            # A caller may ask for a model by its exact ID only. "latest" and other names are not resolved.
            if not any(m["model_id"] == task["model_id"] for m in self._registry):
                return abstain("unapproved_alias")
            named = next((u for u in usable if u[1] is not None and u[1]["model_id"] == task["model_id"]), None)
            if named is None:
                return abstain("requested_model_not_qualified")
            return {**base, "decision": "route", "reason": "requested_model_is_qualified", **_pick(*named)}
        if not usable:
            return abstain("no_qualified_route" if considered else "unknown_task_kind")
        best = min(usable, key=_cost)
        return {**base, "decision": "route", "reason": "deterministic_tool" if best[1] is None else "lowest_cost_qualified", **_pick(*best)}

    def _gate(self, r: dict[str, Any], task: dict[str, Any], now: int, budget_bytes: Any) -> tuple[str | None, dict[str, Any] | None]:
        """The first gate that stops this route, or None with the model that it would use."""
        if not _up_to(_CLASSES, task.get("classification"), r["max_classification"]):
            return "rights", None
        if not _up_to(_RISKS, task.get("risk"), r["risk_ceiling"]):
            return "risk", None
        if r["executor"] == "tool":
            return (None if r.get("tool") in self._tools else "tool_not_installed"), None
        author = task.get("author_family")
        if task["kind"] == "independent_review" and (not author or r.get("family") == author):
            return "same_family_as_author", None
        candidate = r.get("candidate")
        m = next((m for m in self._registry if candidate is not None and m.get("candidate") == candidate), None)
        return ("not_registered", None) if m is None else (self._model_gate(m, task, now, budget_bytes), m)

    def _model_gate(self, m: dict[str, Any], task: dict[str, Any], now: int, budget_bytes: Any) -> str | None:
        q = (m.get("qualified") or {}).get(task["kind"]) or {}
        expires = utc_ms(q.get("expires_at"))
        if task.get("author_model_id") == m["model_id"]:
            return "same_model_as_author"
        if m.get("revoked") is not False:
            return "revoked"
        if not is_digest(m.get("digest")):
            return "digest_unknown"
        if not _at_most(self._min_qualification.get(m["model_id"], 0), m.get("qualification_version")):
            return "qualification_downgrade"
        if not q.get("evidence_ref"):
            return "not_qualified_for_task"
        if expires is None or now >= expires:
            return "qualification_expired"
        if not _at_most(task.get("context_tokens"), m.get("max_context_tokens")):
            return "context"
        if not is_int(m.get("required_bytes")) or type(budget_bytes) not in (int, float) or math.isnan(budget_bytes):
            return "memory_unknown"
        if m["required_bytes"] > budget_bytes:
            return "memory"
        if any(f not in (m.get("features") or ()) for f in task.get("needs") or ()):
            return "capability"
        if "max_latency_ms" not in task:
            return None
        p95 = (m.get("latency_ms_p95") or {}).get(task["kind"])
        if type(p95) not in (int, float) or not math.isfinite(p95):
            return "latency_unknown"
        return None if _at_most(p95, task["max_latency_ms"]) else "latency"


def _cost(option: tuple[dict[str, Any], dict[str, Any] | None]) -> tuple[float, int, bytes]:
    """A tool costs nothing. A model without a measured cost comes after one that has it, then the smaller one wins."""
    r, m = option
    if m is None:
        return -1, 0, u16(r["id"])
    cost = m.get("cost_per_accepted_micros")
    return math.inf if cost is None else cost, m.get("required_bytes") or 0, u16(r["id"])


def _pick(r: dict[str, Any], m: dict[str, Any] | None) -> dict[str, Any]:
    m = m or {}
    return {"route": r["id"], "executor": r["executor"], "family": r.get("family"), "model_id": m.get("model_id"), "model_digest": m.get("digest")}


def create_router(
    *, policy: dict[str, Any], registry: Sequence[dict[str, Any]], tools: Sequence[str] = (), min_policy_version: int = 1,
    min_qualification: Mapping[str, int] | None = None,
) -> Router:
    """registry: [{candidate, model_id, digest, qualification_version, revoked, qualified: {kind: {evidence_ref, expires_at}},
    max_context_tokens, required_bytes, cost_per_accepted_micros or None, features?: [name], latency_ms_p95?: {kind: ms}}]

    tools: names of deterministic tools that are installed. min_policy_version and min_qualification {model_id: version} are
    the newest ones already used. Older ones are refused.
    """
    return Router(policy, registry, tools, min_policy_version, min_qualification or {})


async def dispatch(
    *, router: Router, gateway: Any, task: dict[str, Any], request: dict[str, Any], at: str, budget_bytes: int | None = None, signal: CancelToken | None = None
) -> dict[str, Any]:
    """Runs a model route on the gateway with that exact model. An abstention or a tool route starts nothing here."""
    decision = router.choose(task, at=at, budget_bytes=budget_bytes)
    if decision["decision"] != "route" or decision["executor"] != "model":
        return {"decision": decision, "result": None}
    exact = {**task, "model_id": decision["model_id"], "model_digest": decision["model_digest"]}
    return {"decision": decision, "result": await gateway.submit(exact, request, signal=signal)}


class RouteCache:
    """Results are reused only for the same policy, route, model bytes, revision and payload."""

    def __init__(self) -> None:
        self._rows: dict[str, Any] = {}

    @staticmethod
    def _key(k: dict[str, Any]) -> str:
        d = k["decision"]
        return digest({
            "policy": d["policy_digest"], "route": d["route"], "model": d["model_digest"], "revision": k["revision"], "payload_digest": k["payload_digest"],
        })

    def get(self, k: dict[str, Any]) -> Any:
        """k: {decision, revision, payload_digest}"""
        return self._rows.get(self._key(k))

    def put(self, k: dict[str, Any], v: Any) -> None:
        self._rows[self._key(k)] = v

    def size(self) -> int:
        return len(self._rows)


def create_route_cache() -> RouteCache:
    return RouteCache()
