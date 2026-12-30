"""The gateway's side of the capability broker.

A broker answers authorize(permission) in one of two ways:
- a Decision v1 alone, for a fixed policy such as the one behind `dsi-intelligence ask`; or
- {record, grant}, where record is the Decision v1. Then redeem(), check() and settle() are required: redeem just before
  the work, check while it runs, settle once afterwards, also after a failure.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from ..core.contracts import decision_allows
from ..core.times import iso, utc_ms
from .errors import failure
from .ports import start, value_of

#: Names from the capability policy. A decision covers the exact request, so no adapter can translate them.
OPERATION = {"operation": "model_infer", "tool": "model-gateway", "host": "local-model"}
_UNUSED = {"calls": 0, "bytes": 0, "tokens": 0, "wall_ms": 0}
#: A broker is a local policy check. One that takes longer is treated as broken, so it cannot hold a slot.
_BROKER_MS = 5000
_REASON = re.compile(r"[a-z][a-z0-9_]{0,79}")


async def _answer(ask: Callable[[], Any], limit_ms: float) -> Any:
    x = ask()
    if not asyncio.iscoroutine(x) and not hasattr(x, "__await__"):
        return x
    work = start(value_of(x))
    try:
        await asyncio.wait({work}, timeout=limit_ms / 1000)
        if not work.done():
            raise TimeoutError("broker")
        return work.result()
    finally:
        work.cancel()


def _reason(code: object) -> str:
    return code if isinstance(code, str) and _REASON.fullmatch(code) else "broker_denied"


def _get(x: Any, key: str) -> Any:
    return x.get(key) if isinstance(x, dict) else None


def session_broker(broker: Any, session: Any) -> Any:
    """Joins a session of the capability broker to the port above. The host opens the session and keeps its token."""

    def request(permission: dict[str, Any]) -> dict[str, Any]:
        return {"permission": permission, "session": session, "lease": None, "approval": None}

    return SimpleNamespace(
        authorize=lambda p: broker.authorize(request(p)), redeem=lambda id, p: broker.redeem(id, request(p)),
        check=lambda id: broker.check(id), settle=lambda id, actual: broker.settle(id, actual),
    )


class Grant:
    """One allowed request. After a plain decision there is no grant to redeem, so its steps do nothing."""

    def __init__(
        self, broker: Any, permission: dict[str, Any], id: str | None, poll_ms: float, limit_ms: float, clock: Callable[[], float], expires_at: int,
    ) -> None:
        self._broker, self._permission, self._id = broker, permission, id
        self._poll_ms, self._limit_ms = poll_ms, limit_ms
        self._clock, self._expires_at = clock, expires_at
        self._settled = False

    async def settle(self, actual: dict[str, Any] | None = None) -> bool:
        """False when the broker did not record the use. The full reservation then stays charged, so nothing is given back."""
        if self._id is None or self._settled:
            return True
        self._settled = True
        try:
            return _get(await _answer(lambda: self._broker.settle(self._id, actual or dict(_UNUSED)), self._limit_ms), "decision") == "allow"
        except Exception:
            return False

    async def start(self) -> dict[str, Any] | None:
        """Redeems the grant. Returns a failure, or None when the work may begin."""
        if self._id is None:
            return None
        try:
            x = await _answer(lambda: self._broker.redeem(self._id, self._permission), self._limit_ms)
        except Exception:
            return failure("policy_denied", "broker_error")
        return None if _get(x, "decision") == "allow" else failure("policy_denied", _reason(_get(x, "code")))

    async def check(self) -> dict[str, Any] | None:
        """Check the redeemed grant immediately before dispatch or while it is in use."""
        try:
            if self.expired():
                return failure("policy_denied", "decision_expired")
            if self._id is None:
                return None
            answer = await _answer(lambda: self._broker.check(self._id), self._limit_ms)
            if _get(answer, "ok") is True:
                return failure("policy_denied", "decision_expired") if self.expired() else None
        except Exception:
            return failure("policy_denied", "broker_error")
        code = _get(answer, "code")
        return failure("policy_denied", _reason("broker_error" if code is None else code))

    def expired(self) -> bool:
        return not self._clock() < self._expires_at

    def watch(self, on_lost: Callable[[dict[str, Any]], object]) -> Callable[[], None]:
        """Calls on_lost once when the broker withdraws the grant or stops answering. Returns a function that ends the watch."""
        if self._id is None:
            return lambda: None

        async def poll() -> None:
            while True:
                await asyncio.sleep(self._poll_ms / 1000)
                if refused := await self.check():
                    on_lost(refused)
                    return

        task = start(poll())
        return lambda: task.cancel() and None


async def request_grant(
    broker: Any, permission: dict[str, Any], *, clock: Callable[[], float], poll_ms: float = 250, limit_ms: float = _BROKER_MS
) -> tuple[dict[str, Any] | None, Grant | None]:
    """Asks for one permission. Returns (error, None) or (None, grant)."""

    def deny(why: str) -> tuple[dict[str, Any], None]:
        return failure("policy_denied", why), None

    try:
        r = await _answer(lambda: broker.authorize(permission), limit_ms)
    except Exception:
        return deny("broker_error")
    enveloped = isinstance(r, dict) and "record" in r
    if enveloped and r.get("decision") != "allow":
        return deny(_reason(r.get("code")))
    id = _get(r.get("grant"), "grant_id") if enveloped else None
    if enveloped and not isinstance(id, str):
        return deny("grant_missing")
    record = r["record"] if enveloped else r
    allowed, why = decision_allows(record, kind="permission", subject_kind="permission", subject=permission, at=iso(clock()))
    grant = Grant(broker, permission, id, poll_ms, limit_ms, clock, (utc_ms(record["expires_at"]) or 0) if allowed else 0)
    if not allowed:
        await grant.settle()
        return deny(why)
    return None, grant
