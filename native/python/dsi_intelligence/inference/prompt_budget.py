"""Budget the exact wire prompt with a locally supplied renderer and tokenizer."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..core.canonical import sha256
from ..core.kit import is_digest, is_int
from .errors import InferenceError


@dataclass(frozen=True, slots=True)
class PromptCounter:
    tokenizer_sha256: str
    template_sha256: str
    count: Callable[[Mapping[str, Any]], int]


@dataclass(frozen=True, slots=True)
class PromptPlan:
    prompt_tokens: int
    output_tokens: int
    payload_digest: str
    payload_bytes: int

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.output_tokens


def measure(counter: PromptCounter | None, binding: Mapping[str, Any], provider: Any, call: dict[str, Any], schema: Any) -> PromptPlan:
    """The trusted counter renders the prepared provider payload, including any schema and template options."""
    if counter is None or not callable(getattr(provider, "prompt_payload", None)):
        raise InferenceError("context_exceeded", "prompt_counter_required")
    pins = (counter.tokenizer_sha256, counter.template_sha256)
    if not all(map(is_digest, pins)) or pins != (binding.get("tokenizer_sha256"), binding.get("template_sha256")):
        raise InferenceError("backend_identity_mismatch", "prompt_counter_identity_changed")
    try:
        payload = provider.prompt_payload(call, schema=schema)
        wire = provider.serialize_prompt(payload)
        fingerprint = sha256(wire)
        n = counter.count(payload)
        if provider.serialize_prompt(payload) != wire or not is_int(n, 1):
            raise ValueError("bad count")
    except Exception:
        raise InferenceError("context_exceeded", "prompt_count_unavailable") from None
    plan = PromptPlan(n, call["max_output_tokens"], fingerprint, len(wire))
    if not is_int(plan.total, 1):
        raise InferenceError("context_exceeded", "prompt_count_unavailable")
    return plan
