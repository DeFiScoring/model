"""Hosted inference stays off. Nothing in a request, a setting or the environment can turn it on."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from inference.inference_support import in_loop
from routing.routing_support import AT, D, approval, stub, transfer
from samples import sample

import dsi_intelligence
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.routing.hosted import consent_subject, create_hosted, payload_problems


async def send(r: dict[str, Any], *, transport: Any = "stub", host: Any = None, enabled: Any = True, policy_digest: str = D, **o: Any) -> tuple[dict[str, Any], int]:
    transport = stub() if transport == "stub" else transport
    host = host or create_hosted(enabled=enabled, transport=transport, policy_digest=policy_digest)
    out = await host.send(r, **{
        "decision": approval(r) if "decision" not in o else None, "classification": "public", "price_micros_per_1k_tokens": 1000, "at": AT, "timeout_ms": 30, **o,
    })
    return out, len(getattr(transport, "calls", []))


async def code_after(r: dict[str, Any], **o: Any) -> str:
    return (await send(r, **o))[0]["code"]


@in_loop
async def test_a_hosted_transfer_is_off_by_default_and_real_transports_are_refused_even_with_approval() -> None:
    r = transfer()
    off = await create_hosted(policy_digest=D).send(r, decision=approval(r), classification="public", price_micros_per_1k_tokens=1, at=AT)
    assert off == {"ok": False, "code": "hosted_disabled", "sent": False}
    called: list[Any] = []
    real = SimpleNamespace(send=lambda **x: called.append(x))
    assert await code_after(r, transport=real) == "real_transfer_not_authorized"
    assert await code_after(r, transport=None) == "real_transfer_not_authorized"
    assert called == []


@in_loop
async def test_nothing_turns_a_real_transfer_on(monkeypatch: pytest.MonkeyPatch) -> None:
    r, called = transfer(), []

    def real(**marks: Any) -> Any:
        return SimpleNamespace(send=lambda **x: called.append(x), **marks)

    for name in ("DSI_HOSTED", "DSI_HOSTED_ENABLED", "HOSTED", "ENABLE_HOSTED"):
        monkeypatch.setenv(name, "1")
    # Only the exact value True opens the first lock, and only a stub passes the last one.
    for enabled in (False, None, 1, "true", "1", [1], object()):
        out, calls = await send(r, enabled=enabled)
        assert (out["code"], out["sent"], calls) == ("hosted_disabled", False, 0)
    for mark in (None, False, 1, "true", object()):
        assert await code_after(r, transport=real(stub=mark)) == "real_transfer_not_authorized"
    assert await code_after({**r, "enabled": True, "stub": True}, transport=real()) == "real_transfer_not_authorized"
    assert await code_after(r, transport={"stub": True, "send": lambda **x: called.append(x)}) == "real_transfer_not_authorized"
    assert called == []


def test_no_module_of_the_package_makes_a_hosted_client() -> None:
    root = Path(dsi_intelligence.__file__).parent
    for file in root.rglob("*.py"):
        names = {getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(ast.parse(file.read_text("utf-8"))) if isinstance(n, ast.Call)}
        assert "create_hosted" not in names, file


@in_loop
async def test_consent_covers_one_exact_transfer_once() -> None:
    r = transfer()
    good, calls = await send(r)
    assert (good["ok"], good["stub"], calls) == (True, True, 1)
    consent = approval(r)
    for change in (
        {"payload": "Explain another function."}, {"destination": "api.example.org"}, {"model_id": "example/model-2026-02-01"}, {"purpose": "embedding"},
        {"terms_digest": "2" * 64}, {"token_cap": 1001}, {"cash_cap_micros": 5001}, {"expires_at": "2026-06-02T01:00:00Z"}, {"currency": "EUR"},
    ):
        out, calls = await send(transfer(**change), decision=consent)
        assert (out["code"], calls) == ("subject_changed", 0), change
    assert await code_after(r, policy_digest="2" * 64) == "policy_changed"
    assert await code_after(r, at="2026-06-02T00:00:00Z") == "consent_expired"
    assert await code_after(r, at=None) == "consent_expired"
    assert await code_after(r, decision=approval(r, expires_at="2026-05-31T12:00:00Z")) == "decision_expired"
    assert await code_after(r, decision=approval(r, decided_by=sample("decision")["decided_by"], outcome="deny")) == "not_allowed"
    assert await code_after(r, decision=approval(r, decided_by={"id": "model.local", "role": "human-owner", "kind": "model"})) == "invalid_decision"
    assert await code_after(r, decision=None) == "invalid_decision"
    transport = stub()
    host = create_hosted(enabled=True, transport=transport, policy_digest=D)
    await send(r, host=host, transport=transport)
    out, calls = await send(r, host=host, transport=transport)
    assert (out["code"], calls) == ("consent_already_used", 1)


PRIVATE = {
    "email": "mail a.person@example.com", "wallet_or_key": f"0x{'a' * 40}", "credential": "api_key: abcdefghijk", "private_path": "/home/someone/x",
    "private_address": "10.0.0.1", "private_key": " ".join(("-----BEGIN", "PRIVATE KEY-----")),
}


@in_loop
async def test_private_sources_sensitive_payloads_and_unknown_prices_are_refused_before_sending() -> None:
    for classification in ("internal", "restricted", None):
        out, calls = await send(transfer(), classification=classification)
        assert (out["code"], calls) == ("source_is_not_public", 0)
    for name, payload in PRIVATE.items():
        assert name in payload_problems(payload), name
        out, calls = await send(transfer(payload=payload))
        assert out["code"].startswith("payload_") and calls == 0
    assert payload_problems("Explain this function.") == []
    assert payload_problems("password: short:\U0001f600") == ["credential"], "one such character has the length of two"
    for price in (None, float("nan"), "1", True):
        assert await code_after(transfer(), price_micros_per_1k_tokens=price) == "price_unknown"
    assert await code_after(transfer(), price_micros_per_1k_tokens=6000) == "cash_cap_too_low"
    for change, code in (
        ({"model_id": "example/model-latest"}, "exact_model_required"), ({"destination": "localhost"}, "bad_destination"), ({"token_cap": 0}, "caps_required"),
        ({"destination": "api.example.com\n"}, "bad_destination"), ({"token_cap": True}, "caps_required"), ({"payload": ""}, "bad_payload"),
        ({"terms_digest": None}, "incomplete_terms"), ({"expires_at": "soon"}, "expiry_required"),
    ):
        with pytest.raises(DsiError) as e:
            consent_subject(**transfer(**change))
        assert e.value.code == code


@in_loop
async def test_a_timeout_an_outage_a_substituted_model_and_a_cap_breach_are_failures_that_are_not_retried() -> None:
    for reply, code in (
        ("hang", "provider_timeout"), (RuntimeError("down"), "provider_unavailable"), ({"model_id": "other"}, "another_model_answered"),
        ({"tokens": 1001}, "cap_exceeded"), ({"cost_micros": 5001}, "cap_exceeded"), ({"tokens": None}, "usage_missing"),
    ):
        out, calls = await send(transfer(), transport=stub(reply))
        assert (out["ok"], out["code"], out["sent"], calls) == (False, code, True, 1)
    assert len(digest(consent_subject(**transfer()))) == 64
