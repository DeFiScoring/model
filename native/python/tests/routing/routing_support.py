"""Synthetic models, tasks and hosted requests. No model here is a real, qualified one."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from samples import sample

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.routing.hosted import consent_subject
from dsi_intelligence.routing.router import create_router, load_policy

AT, LATER, D = "2026-06-01T00:00:00Z", "2027-01-01T00:00:00Z", "1" * 64
Q27, Q35, DEV = "qwen3.8-27b-q4", "qwen3.6-35b-a3b-q4km", "devstral-small-2-24b-q4km"
POLICY = load_policy()


def model(candidate: str, kinds: list[str], **o: Any) -> dict[str, Any]:
    return {
        "candidate": candidate, "model_id": candidate, "digest": D, "qualification_version": 2, "revoked": False,
        "qualified": {k: {"evidence_ref": "synthetic", "expires_at": LATER} for k in kinds}, "max_context_tokens": 32768, "required_bytes": 100,
        "cost_per_accepted_micros": None, **o,
    }


def job(**o: Any) -> dict[str, Any]:
    return {"kind": "code", "risk": "low", "classification": "internal", "context_tokens": 1000, **o}


def choose(registry: list[Any], task: dict[str, Any] | None = None, *, at: str = AT, budget_bytes: Any = 1000, policy: Any = POLICY, **router: Any) -> dict[str, Any]:
    return create_router(policy=policy, registry=registry, **router).choose(task or job(), at=at, budget_bytes=budget_bytes)


def transfer(**o: Any) -> dict[str, Any]:
    return {
        "destination": "api.example.com", "model_id": "example/model-2026-01-01", "payload": "Explain this synthetic function.", "purpose": "second_opinion",
        "terms_digest": D, "token_cap": 1000, "cash_cap_micros": 5000, "currency": "USD", "expires_at": "2026-06-02T00:00:00Z", "policy_digest": D, **o,
    }


def approval(r: dict[str, Any], **o: Any) -> dict[str, Any]:
    subject = {"kind": "permission", "digest": digest(consent_subject(**r))}
    return sample("decision", **{"subject": subject, "decided_at": "2026-05-31T00:00:00Z", "expires_at": "2026-06-03T00:00:00Z", **o})


def stub(reply: Any = None) -> Any:
    """A hosted provider that sends nothing anywhere. reply: fields to change, an exception to raise, or "hang"."""
    calls: list[Any] = []

    async def send(**x: Any) -> dict[str, Any]:
        calls.append(x)
        if isinstance(reply, Exception):
            raise reply
        if reply == "hang":
            await asyncio.Event().wait()
        return {"model_id": x["model_id"], "tokens": 10, "cost_micros": 5, "text": "ok", **(reply or {})}

    return SimpleNamespace(stub=True, calls=calls, send=send)
