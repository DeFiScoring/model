"""Per-call side channel between the gateway and a provider.

The runtime port returns only text, finish reason and two token counts, and it returns on cancellation before the provider
has stopped. A provider that runs through scoped() also reports, for its own call only: the typed failure, timings, inert
tool proposals, and a future that is done when the backend has really finished.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from ..core.cancel import CancelToken
from .errors import InferenceError


@dataclass(eq=False)
class Scope:
    schema: dict[str, Any] | None = None
    on_text: Callable[[str], object] | None = None
    before_dispatch: Callable[[CancelToken | None], Awaitable[str | None]] | None = None
    payload_digest: str | None = None
    error: InferenceError | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    work: asyncio.Future[None] | None = None
    dispatched: bool = False


_current: ContextVar[Scope | None] = ContextVar("dsi_inference_scope", default=None)


def new_scope(**fields: Any) -> Scope:
    return Scope(**fields)


def current_scope() -> Scope | None:
    return _current.get()


async def run_in_scope[T](scope: Scope, fn: Callable[[], Awaitable[T]]) -> T:
    """Tasks that fn starts belong to the same scope."""
    token = _current.set(scope)
    try:
        return await fn()
    finally:
        _current.reset(token)


def note(**fields: Any) -> None:
    scope = _current.get()
    if scope is not None:
        scope.evidence.update(fields)


def emit(text: str) -> None:
    """Passes a piece of text on while the answer is still being written. The gateway decides whether anyone may see it."""
    scope = _current.get()
    if scope is not None and scope.on_text is not None:
        scope.on_text(text)


class _Scoped:
    def __init__(self, provider: Any) -> None:
        self._provider = provider
        self.id, self.locality = provider.id, provider.locality
        self.endpoint = getattr(provider, "endpoint", None)

    async def capabilities(self, *, signal: CancelToken | None = None) -> dict[str, Any]:
        return await self._provider.capabilities(signal=signal)

    async def generate(self, call: dict[str, Any], *, signal: CancelToken | None = None) -> dict[str, Any]:
        scope = _current.get()
        if scope is None:
            return await self._provider.generate(call, signal=signal)
        scope.work = asyncio.get_running_loop().create_future()
        try:
            if scope.before_dispatch is not None:
                try:
                    reason = await scope.before_dispatch(signal)
                except InferenceError:
                    raise
                except Exception:
                    reason = "dispatch_check_failed"
                if reason:
                    raise InferenceError("policy_denied", reason)
            scope.dispatched = True
            return await self._provider.generate(call, signal=signal)
        except InferenceError as e:
            scope.error = e
            raise
        finally:
            scope.work.set_result(None)


def scoped(provider: Any) -> Any:
    return _Scoped(provider)
