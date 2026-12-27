"""Deterministic in-process backend. It runs no model: respond(call) decides the text.

A pass against it says nothing about local readiness, and its output is never called model quality.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

from ...core.cancel import CancelToken
from ...core.canonical import utf8
from ..errors import InferenceError
from ..ports import RUNTIME_CONTRACT, aborted, value_of
from ..scope import emit, note

_FEATURES = ("chat", "json-output", "seed-determinism", "stop-sequences")


def count_tokens(s: str) -> int:
    """Four bytes a token. It is a rule for tests and no tokenizer."""
    return -(-len(utf8(s)) // 4)


class ScriptedProvider:
    """Use create_scripted_provider()."""

    locality = "in-process"
    synthetic = True

    def __init__(
        self, id: str, contract: str, model: dict[str, Any], respond: Callable[[dict[str, Any]], Any], latency_ms: float, features: Sequence[str],
    ) -> None:
        self.id = id
        self.calls: list[dict[str, Any]] = []
        self._contract, self._model, self._respond, self._latency_ms, self._features = contract, model, respond, latency_ms, list(features)

    async def capabilities(self, *, signal: CancelToken | None = None) -> dict[str, Any]:
        m = self._model
        return {"contract": self._contract, "models": [{**{k: m[k] for k in ("id", "context_tokens", "max_output_tokens")}, "features": self._features}]}

    async def _wait(self, signal: CancelToken | None) -> None:
        if signal is None:
            await asyncio.sleep(self._latency_ms / 1000)
            return
        try:
            await asyncio.wait_for(aborted(signal), self._latency_ms / 1000)
        except TimeoutError:
            return
        raise InferenceError("cancelled")

    async def generate(self, call: dict[str, Any], *, signal: CancelToken | None = None) -> dict[str, Any]:
        self.calls.append(call)
        if self._latency_ms:
            await self._wait(signal)
        r = await value_of(self._respond(call))
        text = r if isinstance(r, str) else r["text"]
        wanted = count_tokens(text)
        out = min(wanted, call["max_output_tokens"])
        cut = wanted > out
        if cut:
            text = utf8(text)[: out * 4].decode("utf-8", "replace")
        usage = {"prompt_tokens": sum(count_tokens(m["content"]) for m in call["messages"]), "output_tokens": out}
        finish_reason = "length" if cut else "stop"
        if text:
            emit(text)
        note(synthetic=True, tool_proposals=[], finish_reason=finish_reason, tokens_in=usage["prompt_tokens"], tokens_out=out)
        return {"text": text, "finish_reason": finish_reason, "usage": usage}


def create_scripted_provider(
    *, id: str = "scripted", contract: str = RUNTIME_CONTRACT, model: dict[str, Any], respond: Callable[[dict[str, Any]], Any] | None = None,
    latency_ms: float | None = 0, features: Sequence[str] = _FEATURES,
) -> ScriptedProvider:
    """respond(call) returns the text, or {text}, at once or later. calls holds every call that was made."""
    return ScriptedProvider(id, contract, model, respond or (lambda _: "ok"), latency_ms or 0, features)
