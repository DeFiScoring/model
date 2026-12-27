"""Connects `dsi-intelligence ask` to one local model through the gateway."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from math import ceil, floor, inf
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..approvals.worker import Sessions
from ..core.cancel import CancelToken
from ..core.canonical import digest
from ..core.errors import fail
from ..core.kit import is_digest
from ..inference.errors import failure
from ..inference.gateway import create_gateway, estimate_context
from ..inference.grants import OPERATION
from ..inference.ports import PORTS
from ..inference.providers.loopback import create_loopback_provider
from ..telemetry.ledger import open_ledger
from ..telemetry.meter import create_meter

_POLICY = MappingProxyType({
    "schema": "dsi.ask-policy.v1", "operation": OPERATION["operation"], "host": OPERATION["host"], "paths": 0, "classification": "public", "max_tokens": 32768,
})


class ReadOnlyBroker:
    """Allows exactly one thing: local inference over public text with no other host, file or write scope."""

    def authorize(self, p: Mapping[str, Any]) -> dict[str, Any]:
        budget = p["budget"]
        ok = (
            p["operation"] == _POLICY["operation"] and p["host"] == _POLICY["host"] and not p["paths"]
            and all(i["classification"] == "public" for i in p["inputs"]) and budget["max_files"] == 0 and budget["max_changed_lines"] == 0
            and budget["max_tokens"] <= _POLICY["max_tokens"]
        )
        return {
            "schema": "dsi.decision.v1", "id": f"decision.{uuid.uuid4()}", "kind": "permission", "subject": {"kind": "permission", "digest": digest(p)},
            "outcome": "allow" if ok else "deny", "reason": "read_only_local_inference" if ok else "outside_ask_policy",
            "decided_by": {"id": "tool.ask-policy", "role": "security-reviewer", "kind": "tool"}, "policy_digest": digest(_POLICY), "evidence_ids": [],
            "decided_at": p["requested_at"], "expires_at": p["expires_at"],
        }


read_only_broker = ReadOnlyBroker()


class Backend:
    """One local model behind the gateway. See create_backend()."""

    def __init__(
        self, config: Mapping[str, Any], *, switch_file: Any, state_dir: Any, provider: Any, timeout_ms: int, max_steps: int, sessions: Sessions | None,
    ) -> None:
        self.model_id: str = config["model_id"]
        self.model_digest: str = config["model_digest"]
        self.synthetic = getattr(provider, "synthetic", None) is True
        self._config, self._timeout_ms, self._run_id, self._attempt = config, timeout_ms, str(uuid.uuid4()), 0
        self._sessions = sessions
        self._ledger = open_ledger(file=Path(state_dir) / f"ask-{self._run_id}.jsonl" if state_dir else None)
        budget = {"max_tokens": _POLICY["max_tokens"], "max_wall_ms": timeout_ms * max_steps, "max_steps": max_steps}
        pools = {"inference": {"memory_bytes": config["memory_bytes"], "machine": "machine.local"}}
        meter = create_meter(ledger=self._ledger, pools=pools, task_budget=budget, run_budget=budget)
        capabilities = {"unqualified_ask": {"qualified": True, "evidence_ref": "operator_opt_in"}}
        self._gateway = create_gateway(
            upstream=PORTS, providers=[provider],
            models=[{
                "model_id": self.model_id, "provider": provider.id, "digest": self.model_digest, "synthetic": self.synthetic,
                "shared_bytes": config["shared_bytes"], "own_bytes_per_token": config["own_bytes_per_token"],
            }],
            registry=[{
                "model_id": self.model_id, "digest": self.model_digest, "licence_qualified": True, "revoked": False, "risk_ceiling": "low",
                "max_context_tokens": config["context_tokens"], "memory_mb": ceil(config["shared_bytes"] / 1e6), "capabilities": capabilities,
            }],
            hardware={"memory_mb_available": floor(config["memory_bytes"] / 1e6)}, limits={"max_concurrent": 1, "max_queued": 0},
            # Each question to the authority starts its program, so a running request asks once a second.
            **({"broker": read_only_broker} if sessions is None else {"broker": sessions, "grant_poll_ms": 1000}),
            meter=meter, authorize_model=lambda _provider, m: m == self.model_id, switch_file=switch_file,
        )

    @property
    def tool(self) -> dict[str, str]:
        """What the authority has to pin before it allows this backend."""
        return self._gateway.tool

    async def infer(
        self, *, messages: list[dict[str, Any]], schema: dict[str, Any], classification: str = "restricted", role: str = "repository-analyst",
        max_tokens: float = inf, max_ms: float = inf, max_output_tokens: float = inf, signal: CancelToken | None = None,
    ) -> dict[str, Any]:
        """max_tokens and max_ms: what is left of a shared budget. The prompt counts too, by an estimate that is meant to be too high."""
        config = self._config
        task = {"actor": {"id": "model.local", "role": role, "kind": "model"}, "purpose": "answer", "task_id": f"task.ask.{self._run_id}"}
        if self._sessions is not None and (task := self._sessions.task_of(role)) is None:
            self._sessions.refusals.append("session_missing_for_role")
            return {"ok": False, "error": failure("policy_denied", "session_missing_for_role")}
        most = min(max_output_tokens, config["max_output_tokens"], min(config["context_tokens"], max_tokens) - estimate_context(messages))
        if most < 64:
            return {"ok": False, "error": {"code": "context_exceeded"}}
        attempt, self._attempt = self._attempt, self._attempt + 1
        timeout_ms = max(1, floor(min(self._timeout_ms, max_ms)))
        return await self._gateway.submit(
            {
                **task, "attempt": attempt, "kind": "unqualified_ask", "risk": "low", "classification": classification,
            },
            {"messages": messages, "schema": schema, "max_output_tokens": int(most), "timeout_ms": timeout_ms, "temperature": 0}, signal=signal,
        )

    def close(self) -> None:
        self._gateway.close()
        self._ledger.close()


def create_backend(
    config: Mapping[str, Any], *, switch_file: str | Path | None = None, state_dir: str | Path | None = None, provider: Any = None, timeout_ms: int = 120_000,
    max_steps: int = 2, sessions: Sessions | None = None,
) -> Backend | None:
    """config: {allow_unqualified, dialect, endpoint, model_id, wire_id?, model_digest, context_tokens, max_output_tokens, shared_bytes,
    own_bytes_per_token, memory_bytes}

    sessions: the authority decides about each request, instead of the rule for public text. provider is for tests.
    Without allow_unqualified there is no backend, because no model is qualified.
    """
    if config.get("allow_unqualified") is not True:
        return None
    if not is_digest(config.get("model_digest")):
        fail("usage", "model_digest_required")
    if provider is None:
        model = {"id": config["model_id"], "context_tokens": config["context_tokens"], "max_output_tokens": config["max_output_tokens"]}
        if config.get("wire_id") is not None:
            model["wire_id"] = config["wire_id"]
        provider = create_loopback_provider(id="local", dialect=config["dialect"], endpoint=config["endpoint"], model=model)
    return Backend(config, switch_file=switch_file, state_dir=state_dir, provider=provider, timeout_ms=timeout_ms, max_steps=max_steps, sessions=sessions)
