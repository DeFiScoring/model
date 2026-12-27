"""The hosted stub behind the authority. Nothing is sent anywhere: every transport here is a function of the test."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from approvals.approval_support import CONTEXT, World, decision_in, now_ms
from routing.routing_support import D, approval, stub, transfer

from dsi_intelligence.approvals.adapters import HostedGate
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.routing.hosted import consent_subject, create_hosted

WHO: dict[str, Any] = {"context": CONTEXT, "authors": ["model-writer"]}


def wanted(**o: Any) -> dict[str, Any]:
    return transfer(**{"expires_at": iso(now_ms() + 3_000_000), **o})


def gate(w: World, transport: Any) -> HostedGate:
    """A new process has a new service with an empty memory."""
    return HostedGate(w.service, lambda guard: create_hosted(enabled=True, transport=guard(transport), policy_digest=D))


def sign(w: World, r: dict[str, Any], **o: Any) -> Any:
    return w.approve(gate(w, stub()).request_for(r, **WHO), **o)


def send(w: World, transport: Any, r: dict[str, Any], envelope: Any, **o: Any) -> dict[str, Any]:
    options = {"classification": "public", "price_micros_per_1k_tokens": 1000, "timeout_ms": 50, "at": iso(now_ms()), **o}
    return gate(w, transport).send(r, envelope, **WHO, **options)


def test_a_consent_stays_used_after_a_restart(world: World) -> None:
    transport, r = stub(), wanted()
    e = sign(world, r)
    assert send(world, transport, wanted(payload="Another text."), e)["code"] == "input_changed"
    out = send(world, transport, r, e)
    assert (out["status"], out["code"], out["result"]["ok"], out["result"]["stub"]) == ("done", None, True, True)
    assert send(world, transport, r, e)["status"] == "already_done"
    assert send(world, transport, r, sign(world, r))["status"] == "already_done"
    assert len(transport.calls) == 1


@pytest.mark.parametrize(("reply", "code"), [("hang", "provider_timeout"), (RuntimeError("private text"), "provider_unavailable")])
def test_a_call_without_a_reply_is_not_repeated_with_a_new_approval(world: World, reply: Any, code: str) -> None:
    transport, r = stub(reply), wanted()
    out = send(world, transport, r, sign(world, r))
    assert (out["status"], out["code"]) == ("unknown", code) and "result" not in out
    assert send(world, stub(), r, sign(world, r))["status"] == "unknown"
    assert len(transport.calls) == 1


def test_a_reply_that_breaks_its_cap_still_used_the_consent(world: World) -> None:
    transport, r = stub({"tokens": 1001}), wanted()
    out = send(world, transport, r, sign(world, r))
    assert (out["status"], out["result"]["ok"], out["result"]["code"]) == ("done", False, "cap_exceeded")
    assert send(world, transport, r, sign(world, r))["status"] == "already_done" and len(transport.calls) == 1


def test_a_real_transport_gets_nothing(world: World) -> None:
    called: list[Any] = []
    for marks in ({}, {"stub": 1}, {"stub": False}):
        r = wanted(token_cap=900 + len(called) + len(marks))
        out = send(world, SimpleNamespace(send=lambda **x: called.append(x), **marks), r, sign(world, r))
        assert (out["status"], out["code"]) == ("not_done", "real_transfer_not_authorized")
    assert send(world, None, r, sign(world, r))["code"] == "real_transfer_not_authorized"
    assert called == []


def test_the_rules_of_the_service_still_apply_and_nothing_left(world: World) -> None:
    transport, r = stub(), wanted()
    for o, code in (({"classification": "internal"}, "source_is_not_public"), ({"price_micros_per_1k_tokens": None}, "price_unknown"), ({"at": r["expires_at"]}, "consent_expired")):
        out = send(world, transport, r, sign(world, r), **o)
        assert (out["status"], out["code"]) == ("not_done", code)
    # Nothing was sent, so a new approval can still be used.
    assert transport.calls == [] and send(world, transport, r, sign(world, r))["status"] == "done"


def test_one_consent_lets_one_call_through(world: World) -> None:
    got: list[Any] = []

    def twice(guard: Callable[[Any], Any]) -> Any:
        door = guard(SimpleNamespace(stub=True, send=lambda **x: got.append(x["payload"])))

        async def both(*_: Any, **__: Any) -> Any:
            door.send(payload="one")
            door.send(payload="two")

        return SimpleNamespace(send=both)

    g, r = HostedGate(world.service, twice), wanted()
    out = g.send(r, sign(world, r), **WHO, at=iso(now_ms()))
    assert (out["status"], out["code"], got) == ("unknown", "consent_already_used", ["one"])


def test_a_decision_past_the_gate_reaches_no_transport(world: World) -> None:
    transport, r = stub(), wanted()
    options = {"classification": "public", "price_micros_per_1k_tokens": 1000, "at": iso(now_ms())}
    signed = sign(world, r)
    for decision in (approval(r, decided_at=iso(now_ms() - 1000), expires_at=iso(now_ms() + 60_000)), decision_in(signed)):
        g = gate(world, transport)
        out = asyncio.run(g.hosted.send(r, decision=decision, **options))
        assert (out["ok"], out["code"]) == (False, "provider_unavailable")
    # Also after a call through the same gate, when its door is shut again.
    g = gate(world, transport)
    assert g.send(r, signed, **WHO, **options)["status"] == "done"
    other = wanted(token_cap=700)
    assert asyncio.run(g.hosted.send(other, decision=approval(other, decided_at=iso(now_ms() - 1000), expires_at=iso(now_ms() + 60_000)), **options))["ok"] is False
    assert len(transport.calls) == 1


def test_a_missing_foreign_or_withdrawn_approval_sends_nothing(world: World) -> None:
    transport, r = stub(), wanted()
    assert send(world, transport, r, None)["code"] == "decision_required"
    request = gate(world, transport).request_for(r, **WHO)
    assert request["subject"] == {"kind": "permission", "digest": digest(consent_subject(**r))}
    own = {**WHO, "authors": ["owner-1"]}
    e = sign(world, r)
    assert gate(world, transport).send(r, e, **own, at=iso(now_ms()))["code"] == "reviewer_is_author"
    world.halt()
    assert send(world, transport, r, e)["code"] == "halted"
    assert transport.calls == []


def test_a_stop_right_before_the_call_is_seen(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    transport, r = stub(), wanted()
    e, confirm = sign(world, r), world.service.confirm

    def late(ticket: Any) -> None:
        confirm(ticket)
        world.halt()

    monkeypatch.setattr(world.service, "confirm", late)
    out = send(world, transport, r, e)
    assert (out["status"], out["code"], transport.calls) == ("not_done", "halted", [])


def test_a_running_event_loop_is_refused_before_the_decision_is_used(world: World) -> None:
    transport, r = stub(), wanted()
    e = sign(world, r)

    async def inside() -> None:
        send(world, transport, r, e)

    with pytest.raises(DsiError, match="event_loop_running"):
        asyncio.run(inside())
    assert send(world, transport, r, e)["status"] == "done"
