from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from inference.inference_support import allow, ask, broker, clean, in_loop, rig, scripted, task
from inference.test_grants import Granting, with_broker

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.times import iso
from dsi_intelligence.inference.grants import session_broker
from dsi_intelligence.inference.scope import note


@in_loop
async def test_generation_keeps_the_authorized_task_identity() -> None:
    request_task = task(actor=dict(task()["actor"]))
    entered, release = asyncio.Event(), asyncio.Event()
    permissions = []

    async def authorize(permission: dict[str, Any]) -> dict[str, Any]:
        permissions.append((permission["task_id"], permission["actor"]["id"]))
        entered.set()
        await release.wait()
        return allow(permission)

    f = rig(gateway={"broker": broker(authorize)})
    pending = asyncio.create_task(f.gateway.submit(request_task, ask()))
    await entered.wait()
    original_actor = request_task["actor"]["id"]
    request_task.update(task_id="task.changed", attempt=42)
    request_task["actor"]["id"] = "actor.changed"
    release.set()
    result = await pending
    assert result["ok"], result
    assert (result["task_id"], result["attempt"]) == ("task.one", 0)
    assert permissions == [("task.one", original_actor)] * 2
    assert {(e["task_id"], e.get("attempt")) for e in f.ledger.events() if e["kind"] in ("reserve", "settle")} == {("task.one", 0)}


@in_loop
async def test_generation_checks_live_grant_after_waiting_for_capabilities() -> None:
    entered, release = asyncio.Event(), asyncio.Event()
    live = {"ok": True}
    b = Granting(live=lambda: live)
    p = scripted()
    original = p.capabilities

    async def capabilities(**kwargs: Any) -> Any:
        entered.set()
        await release.wait()
        return await original(**kwargs)

    p.capabilities = capabilities
    f = with_broker(b, provider=p)
    pending = asyncio.create_task(f.gateway.submit(task(), ask(), report_attempt=True))
    await entered.wait()
    live.update(ok=False, code="session_revoked")
    release.set()
    r = await pending
    assert (r["error"]["code"], r["error"]["detail"]) == ("policy_denied", "session_revoked")
    assert not r["accounting"]["dispatched"]
    assert r["accounting"]["tokens_charged"] == 0
    assert p.calls == []
    assert b.log.count("settle g-2 0") == 1
    clean(f.meter)


@in_loop
async def test_generation_rejects_a_plain_decision_that_expires_during_preflight() -> None:
    now = [0]
    p = scripted()
    original = p.capabilities

    def authorize(permission: dict[str, Any]) -> Any:
        return {**allow(permission), "expires_at": iso(10)}

    async def capabilities(**kwargs: Any) -> Any:
        now[0] = 10
        return await original(**kwargs)

    p.capabilities = capabilities
    f = rig(provider=p, gateway={"clock": lambda: now[0], "broker": broker(authorize)})
    r = await f.gateway.submit(task(), ask(), report_attempt=True)
    assert (r["error"]["code"], r["error"]["detail"]) == ("policy_denied", "decision_expired")
    assert (r["accounting"]["dispatched"], r["accounting"]["tokens_charged"], p.calls) == (False, 0, [])
    clean(f.meter)


@pytest.mark.parametrize("checkpoint", ["capabilities", "routed_check", "model_approval"])
@in_loop
async def test_generation_rechecks_time_and_model_approval_at_dispatch(checkpoint: str) -> None:
    now, approved = [0], [True]
    p = scripted()
    original = p.capabilities

    async def capabilities(**kwargs: Any) -> Any:
        if checkpoint == "capabilities":
            now[0] = 100
        if checkpoint == "model_approval":
            approved[0] = False
        return await original(**kwargs)

    def routed_check() -> None:
        if checkpoint == "routed_check":
            now[0] = 100

    p.capabilities = capabilities
    f = rig(provider=p, gateway={"now": lambda: now[0], "authorize_model": lambda *_: approved[0]})
    r = await f.gateway.submit(task(), ask(timeout_ms=100), report_attempt=True, before_dispatch=routed_check)
    assert r["error"]["code"] == ("model_not_approved" if checkpoint == "model_approval" else "timeout")
    assert (r["accounting"]["dispatched"], r["accounting"]["tokens_charged"], p.calls) == (False, 0, [])
    clean(f.meter)


@pytest.mark.parametrize("slots", [1, 4])
@in_loop
async def test_late_usage_after_cancellation_cannot_change_grant_or_ledger_charge(slots: int) -> None:
    entered, finish = asyncio.Queue(), asyncio.Event()
    b, p = Granting(), scripted()
    charged = {}
    original = b.settle

    def settle(grant_id: str, actual: dict[str, Any]) -> Any:
        if actual["calls"]:
            task_id = b.requests[grant_id]["permission"]["task_id"]
            assert task_id not in charged
            charged[task_id] = actual["tokens"]
        return original(grant_id, actual)

    async def generate(call: dict[str, Any], **_: Any) -> Any:
        known = call["messages"][0]["content"] == "known"
        if known:
            note(tokens_in=3, tokens_out=1)
        entered.put_nowait(known)
        await finish.wait()
        note(tokens_in=10, tokens_out=5)
        return {"text": "late", "finish_reason": "stop", "usage": {"prompt_tokens": 10, "output_tokens": 5}}

    b.settle, p.generate = settle, generate
    f = rig(provider=p, gateway={"limits": {"max_concurrent": slots, "max_queued": 0}, "broker": session_broker(b, "5" * 64)})
    signal = CancelToken()
    pending = [
        asyncio.create_task(f.gateway.submit(
            task(task_id=f"task.late{i}", attempt=i), ask("unknown" if i % 2 == 0 else "known"), signal=signal, report_attempt=True,
        ))
        for i in range(slots)
    ]
    for _ in pending:
        await asyncio.wait_for(entered.get(), timeout=1)
    signal.cancel()
    results = await asyncio.wait_for(asyncio.gather(*pending), timeout=1)
    assert all(r["error"]["code"] == "cancelled" and r["accounting"]["dispatched"] and "text" not in r for r in results)
    assert f.gateway.snapshot()["scheduler"]["running"] == slots
    finish.set()
    await f.gateway.idle()
    settle_events = [e for e in f.ledger.events() if e["kind"] == "settle"]
    assert len(settle_events) == slots
    assert {e["attempt"]: e["tokens_basis"] for e in settle_events} == {i: "reserved" if i % 2 == 0 else "actual" for i in range(slots)}
    assert charged == {e["task_id"]: e["tokens_charged"] for e in settle_events} == {r["task_id"]: r["accounting"]["tokens_charged"] for r in results}
    clean(f.meter)


@pytest.mark.parametrize("port", ["embed", "rerank"])
@in_loop
async def test_numeric_cancellation_during_redeem_does_not_dispatch_or_charge(port: str) -> None:
    signal, calls = CancelToken(), []
    b = Granting()
    original = b.redeem

    async def redeem(*args: Any) -> Any:
        signal.cancel()
        return original(*args)

    async def send(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return {"tokens_in": 1}

    b.redeem = redeem
    p = scripted()
    setattr(p, port, send)
    f = with_broker(b, provider=p)
    query = {"query": "q"} if port == "rerank" else {}
    r = await getattr(f.gateway, port)(task(), model_id="tiny", texts=["a"], signal=signal, **query)
    assert r["error"]["code"] == "cancelled"
    assert calls == []
    assert b.used == {"calls": 0, "bytes": 0, "tokens": 0, "wall_ms": 0}
    assert [e["tokens_charged"] for e in f.ledger.events() if e["kind"] == "settle"] == [0]
    clean(f.meter)


@in_loop
async def test_a_cancelled_numeric_redeem_returns_and_settles_without_waiting_for_the_broker() -> None:
    signal, started, stopped = CancelToken(), asyncio.Event(), asyncio.Event()
    b, p = Granting(), scripted()

    async def redeem(*_: Any) -> Any:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def send(**_: Any) -> Any:
        pytest.fail("the provider must not run")

    b.redeem, p.rerank = redeem, send
    f = with_broker(b, provider=p)
    pending = asyncio.create_task(f.gateway.rerank(task(), model_id="tiny", query="q", texts=["a"], signal=signal))
    await started.wait()
    signal.cancel()
    r = await asyncio.wait_for(pending, timeout=1)
    await asyncio.wait_for(stopped.wait(), timeout=1)
    assert r["error"]["code"] == "cancelled"
    assert b.log.count("settle g-1 0") == 1
    clean(f.meter)


@pytest.mark.parametrize(
    ("out", "expected", "basis"),
    [
        ({"scores": [-2]}, "usage_missing", "reserved"),
        ({"scores": [], "tokens_in": 1}, "malformed_output", "actual"),
        ({"scores": [-2], "tokens_in": 100}, "budget_exceeded", "actual"),
    ],
)
@in_loop
async def test_numeric_invalid_replies_are_withheld_and_settled(out: dict[str, Any], expected: str, basis: str) -> None:
    async def send(**_: Any) -> Any:
        return out

    b, p = Granting(), scripted()
    p.rerank = send
    f = with_broker(b, provider=p)
    result = await f.gateway.rerank(task(), model_id="tiny", query="q", texts=["a"])
    assert result["error"]["code"] == expected
    assert "scores" not in result
    reserve, settle, _ = f.ledger.events()
    charged = out.get("tokens_in", reserve["tokens_reserved"])
    assert settle["tokens_basis"] == basis
    assert settle["tokens_charged"] == b.used["tokens"] == charged
    clean(f.meter)


@in_loop
async def test_numeric_dispatch_rejects_a_substituted_model_and_invalid_vector() -> None:
    async def send(**_: Any) -> Any:
        return {"vectors": [[float("nan")]], "dim": 1, "tokens_in": 1}

    p = scripted()
    p.embed = send
    f = rig(provider=p)
    refused = await f.gateway.embed(task(model_id="another"), model_id="tiny", texts=["a"])
    assert refused["error"]["code"] == "backend_identity_mismatch"
    assert f.ledger.events() == []
    malformed = await f.gateway.embed(task(), model_id="tiny", texts=["a"])
    assert malformed["error"]["code"] == "malformed_output" and "vectors" not in malformed
    assert [e["tokens_charged"] for e in f.ledger.events() if e["kind"] == "settle"] == [1]
    clean(f.meter)


@pytest.mark.parametrize(("which", "expected"), [("meter", "meter_unavailable"), ("broker", "policy_denied")])
@in_loop
async def test_numeric_returns_no_payload_if_settlement_unconfirmed(which: str, expected: str) -> None:
    async def send(**_: Any) -> Any:
        return {"scores": [-2], "tokens_in": 1}

    b, p = Granting(), scripted()
    p.rerank = send
    f = with_broker(b, provider=p)
    owner = f.meter if which == "meter" else b
    original = owner.settle

    def unconfirmed(*args: Any, **kwargs: Any) -> Any:
        original(*args, **kwargs)
        return {"ok": False, "decision": "deny"}

    with patch.object(owner, "settle", unconfirmed):
        result = await f.gateway.rerank(task(), model_id="tiny", query="q", texts=["a"])
    assert result["error"]["code"] == expected
    assert "scores" not in result
    assert b.log.count("settle g-1 1") == 1
    assert len([e for e in f.ledger.events() if e["kind"] == "settle"]) == 1
    clean(f.meter)


@in_loop
async def test_generation_withholds_a_reply_completed_between_grant_polls() -> None:
    live = {"ok": True}
    b, p = Granting(live=lambda: live), scripted()

    async def generate(*_: Any, **__: Any) -> Any:
        live.update(ok=False, code="session_revoked")
        note(tool_proposals=[{"name": "unconfirmed-private-draft"}])
        return {"text": "revoked draft", "finish_reason": "stop", "usage": {"prompt_tokens": 10, "output_tokens": 5}}

    p.generate = generate
    f = rig(provider=p, gateway={"broker": session_broker(b, "5" * 64), "grant_poll_ms": 60_000})
    r = await f.gateway.submit(task(), ask(), report_attempt=True)
    assert (r["error"]["code"], r["error"]["detail"]) == ("policy_denied", "session_revoked")
    assert "text" not in r and r["tool_proposals"] == []
    assert r["accounting"]["tokens_charged"] == b.used["tokens"] == 15
    clean(f.meter)


@pytest.mark.parametrize("port", ["embed", "rerank"])
@in_loop
async def test_numeric_withholds_a_reply_after_model_revocation(port: str) -> None:
    approved = True
    b, p = Granting(), scripted()

    async def send(**_: Any) -> Any:
        nonlocal approved
        approved = False
        return {"vectors": [[1]], "dim": 1, "scores": [1], "tokens_in": 2}

    setattr(p, port, send)
    f = rig(provider=p, gateway={"broker": session_broker(b, "5" * 64), "authorize_model": lambda *_: approved})
    kwargs = {"query": "q"} if port == "rerank" else {}
    r = await getattr(f.gateway, port)(task(), model_id="tiny", texts=["a"], **kwargs)
    assert r["error"]["code"] == "model_not_approved"
    assert not ({"vectors", "scores"} & r.keys())
    assert b.used["tokens"] == 2
    clean(f.meter)


@pytest.mark.parametrize("cancel_task", [False, True])
@in_loop
async def test_cancelled_numeric_call_holds_its_slot_and_charges_once_until_provider_exits(cancel_task: bool) -> None:
    signal = CancelToken()
    entered, finish = asyncio.Event(), asyncio.Event()
    b, p = Granting(), scripted()

    async def send(**_: Any) -> Any:
        entered.set()
        await finish.wait()
        return {"vectors": [[1]], "dim": 1, "tokens_in": 1}

    p.embed = send
    f = rig(provider=p, gateway={"broker": session_broker(b, "5" * 64), "limits": {"max_concurrent": 1, "max_queued": 0}})
    pending = asyncio.create_task(f.gateway.embed(task(), model_id="tiny", texts=["a"], signal=signal))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        if cancel_task:
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(pending), 1)
        else:
            signal.cancel()
            r = await asyncio.wait_for(asyncio.shield(pending), 1)
            assert r["error"]["code"] == "cancelled" and "vectors" not in r
        refused = await f.gateway.embed(task(attempt=1), model_id="tiny", texts=["a"])
        assert refused["error"]["code"] == "overloaded"
        assert f.meter.snapshot()["pools"]["inference"]["used_bytes"] > 0
    finally:
        finish.set()
        await asyncio.gather(pending, return_exceptions=True)
        await f.gateway.idle()
    settled = [e for e in f.ledger.events() if e["kind"] == "settle"]
    assert len(settled) == sum(e["kind"] == "reserve" for e in f.ledger.events()) == 1
    assert settled[0]["tokens_basis"] == "reserved"
    assert b.used["tokens"] == settled[0]["tokens_charged"] > 1
    clean(f.meter)


@in_loop
async def test_numeric_reservation_and_live_qualification_gate_the_provider() -> None:
    qualified = True
    b, p = Granting(), scripted()
    original = b.redeem

    def redeem(*args: Any) -> Any:
        nonlocal qualified
        qualified = False
        return original(*args)

    async def send(**_: Any) -> Any:
        pytest.fail("the retrieval port is unqualified at dispatch")

    async def qualification() -> bool:
        return qualified

    b.redeem, p.embed = redeem, send
    f = with_broker(b, provider=p)
    request = {"model_id": "tiny", "texts": ["a"], "check_qualification": qualification}
    over = await f.gateway.embed(task(), token_budget=8, **request)
    assert over["error"]["detail"] == "retrieval_reservation_over_budget"
    assert not b.log and not f.ledger.events()
    denied = await f.gateway.embed(task(), token_budget=9, **request)
    assert denied["error"]["detail"] == "retrieval_qualification_lost"
    assert b.log.count("settle g-1 0") == 1
    assert [e["tokens_charged"] for e in f.ledger.events() if e["kind"] == "settle"] == [0]
    clean(f.meter)
