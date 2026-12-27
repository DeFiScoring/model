"""Hosted escalation, closed by default.

A person has to approve one exact transfer: destination, model, sanitized payload, purpose, terms, expiry, and token and
cash caps. Even then nothing leaves this machine, because no real transport exists here and send() refuses one. Tests use a
stub that is marked as a stub.
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..core.canonical import digest, sha256
from ..core.contracts import decision_allows
from ..core.errors import fail
from ..core.jsre import js
from ..core.kit import is_digest, is_int
from ..core.times import utc_ms
from ..inference.ports import deadline_in, ended, start, value_of
from ..telemetry.economics import finite

_BLOCKED = [
    ("private_key", js(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("credential", js(r"\b(?:gh[opsur]_\w{20,}|github_pat_\w{20,}|sk-[\w-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[abp]-[\w-]{10,})")),
    ("credential", js(r"""\b(?:api[_-]?key|secret|token|password|authorization)\b["']?\s*[:=]\s*["']?[^\s"']{8,}""", "i")),
    ("email", js(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("wallet_or_key", js(r"\b0x[0-9a-fA-F]{40,}\b")),
    ("private_path", js(r"(?:\/(?:home|Users|root)\/|[A-Z]:\\Users\\)")),
    ("private_link", js(r"(?:drive|docs)\.google\.com\/")),
    ("private_address", js(r"\b(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b")),
]
#: Lengths in these patterns count UTF-16 units, so a character outside the first plane is two.
_WIDE = re.compile("[\U00010000-\U0010ffff]")
_DESTINATION = re.compile(r"(?=.{4,253}\Z)[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_MODEL = re.compile(r"[\w.:/-]{1,128}", re.ASCII)
_ALIAS = re.compile(r"(?:^|[-:/])latest\Z")
_PURPOSE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_CURRENCY = re.compile(r"[A-Z]{3}")


def payload_problems(text: str) -> list[str]:
    """Finds, never edits: a payload with any of these is refused, and a person has to rewrite it."""
    text = _WIDE.sub(r"\g<0>\g<0>", text)
    return sorted({name for name, pattern in _BLOCKED if pattern.search(text)})


def _is(pattern: re.Pattern[str], v: object) -> bool:
    return isinstance(v, str) and pattern.fullmatch(v) is not None


def consent_subject(
    *, destination: Any = None, model_id: Any = None, payload: Any = None, purpose: Any = None, terms_digest: Any = None, token_cap: Any = None,
    cash_cap_micros: Any = None, currency: Any = None, expires_at: Any = None, policy_digest: Any = None,
    **_other: Any,
) -> dict[str, Any]:
    """The exact object a person approves. Changing any field changes its digest."""
    if not _is(_DESTINATION, destination):
        fail("usage", "bad_destination")
    if not _is(_MODEL, model_id) or _ALIAS.search(model_id):
        fail("usage", "exact_model_required")
    if not isinstance(payload, str) or not payload:
        fail("usage", "bad_payload")
    if not is_digest(terms_digest) or not is_digest(policy_digest) or not _is(_PURPOSE, purpose):
        fail("usage", "incomplete_terms")
    if not is_int(token_cap, 1) or not is_int(cash_cap_micros, 1) or not _is(_CURRENCY, currency):
        fail("usage", "caps_required")
    if utc_ms(expires_at) is None:
        fail("usage", "expiry_required")
    return {
        "schema": "dsi.hosted-consent.v1", "destination": destination, "model_id": model_id, "payload_sha256": sha256(payload), "purpose": purpose,
        "terms_digest": terms_digest, "token_cap": token_cap, "cash_cap_micros": cash_cap_micros, "currency": currency, "expires_at": expires_at,
        "policy_digest": policy_digest,
    }


def _no(code: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "sent": False}


class Hosted:
    """Use create_hosted()."""

    def __init__(self, enabled: Any, transport: Any, policy_digest: str) -> None:
        self._enabled, self._transport, self._policy_digest = enabled, transport, policy_digest
        self._spent: set[str] = set()

    def _refusal(self, request: dict[str, Any], decision: Any, classification: Any, price: Any, at: Any) -> tuple[str, dict[str, Any]]:
        """("", subject) when every lock is open."""
        if self._enabled is not True:
            return "hosted_disabled", {}
        if classification != "public":
            return "source_is_not_public", {}
        payload = request.get("payload")
        if isinstance(payload, str) and (bad := payload_problems(payload)):
            return f"payload_{bad[0]}", {}
        if request.get("policy_digest") != self._policy_digest:
            return "policy_changed", {}
        subject, now = consent_subject(**request), utc_ms(at)
        if now is None or now >= utc_ms(subject["expires_at"]):
            return "consent_expired", {}
        ok, reason = decision_allows(decision, kind="human-approval", subject_kind="permission", subject=subject, at=at)
        if not ok:
            return reason, {}
        if digest(subject) in self._spent:
            return "consent_already_used", {}
        if not finite(price):
            return "price_unknown", {}
        if math.ceil(subject["token_cap"] * price / 1000) > subject["cash_cap_micros"]:
            return "cash_cap_too_low", {}
        if getattr(self._transport, "stub", None) is not True:
            return "real_transfer_not_authorized", {}
        return "", subject

    async def send(
        self, request: dict[str, Any], *, decision: Any = None, classification: str | None = None, price_micros_per_1k_tokens: float | None = None,
        at: str | None = None, timeout_ms: float = 30_000,
    ) -> dict[str, Any]:
        refusal, subject = self._refusal(request, decision, classification, price_micros_per_1k_tokens, at)
        if refusal:
            return _no(refusal)
        # Marked as used before sending: after a timeout nobody knows whether it arrived.
        self._spent.add(digest(subject))
        r, code = await self._transfer(subject, request["payload"], timeout_ms)
        if code:
            return {"ok": False, "code": code, "sent": True, "cost_micros": None}
        bill = {"sent": True, "tokens": r.get("tokens"), "cost_micros": r.get("cost_micros")}
        if r.get("model_id") != subject["model_id"]:
            return {"ok": False, "code": "another_model_answered", **bill}
        if not is_int(bill["tokens"]) or not is_int(bill["cost_micros"]):
            return {"ok": False, "code": "usage_missing", **bill}
        if bill["tokens"] > subject["token_cap"] or bill["cost_micros"] > subject["cash_cap_micros"]:
            return {"ok": False, "code": "cap_exceeded", **bill}
        return {"ok": True, "code": None, **bill, "text": r.get("text"), "stub": True}

    async def _transfer(self, subject: dict[str, Any], payload: str, timeout_ms: float) -> tuple[dict[str, Any], str | None]:
        """Calls the stub. A call that takes too long is stopped and not repeated."""
        deadline = deadline_in(timeout_ms)

        async def call() -> Any:
            return await value_of(self._transport.send(
                destination=subject["destination"], model_id=subject["model_id"], payload=payload, max_tokens=subject["token_cap"], signal=deadline.signal,
            ))

        work = start(call())
        try:
            await ended(work, deadline.signal)
            if deadline.signal.cancelled:
                return {}, "provider_timeout"
            if work.cancelled() or work.exception() is not None or not isinstance(work.result(), dict):
                return {}, "provider_unavailable"
            return work.result(), None
        finally:
            deadline.clear()
            work.cancel()


def create_hosted(*, enabled: bool = False, transport: Any = None, policy_digest: str) -> Hosted:
    """enabled and transport are both off by default.

    transport: {stub: True, send(destination=, model_id=, payload=, max_tokens=, signal=) -> {model_id, tokens, cost_micros, text}}
    """
    return Hosted(enabled, transport, policy_digest)
