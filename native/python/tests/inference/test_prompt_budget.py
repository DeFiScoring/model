"""Exercise the complete prompt boundary with an offline rendering fixture."""

import asyncio
import json
from dataclasses import replace

import pytest
from inference.inference_support import ask, in_loop, meter_with, rig, scripted, task

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.prompt_budget import PromptCounter
from dsi_intelligence.inference.providers.loopback import create_loopback_provider
from dsi_intelligence.inference.scope import current_scope, note

TOKENIZER, TEMPLATE = "a" * 64, "b" * 64
BINDING = {"model_id": "tiny", "provider": "scripted", "digest": "1" * 64, "synthetic": True,
           "shared_bytes": 100, "own_bytes_per_token": 1, "tokenizer_sha256": TOKENIZER, "template_sha256": TEMPLATE}
MESSAGES = [{"role": "system", "content": "Use cited evidence only. Tool description: decimal amount."},
            {"role": "user", "content": '"to":"0x0123456789abcdef","value":"0.0123456" 日本語 café'}]
SCHEMA = {"type": "object", "properties": {"amount": {"type": "string"}}, "required": ["amount"]}


def wire(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def payload(call, *, schema=None):
    return {"special": ["begin-of-dialogue", "generation-prompt"], "messages": call["messages"], "schema": schema,
            "template_options": {"generation_separator": "<assistant>"}}


def count(p):
    return len(wire(p))


def station(*, change=0, counter=None, meter=None, finish=None, limit=None):
    provider = scripted()
    provider.prompt_payload, provider.serialize_prompt = payload, wire

    async def generate(call, *, signal=None):
        provider.calls.append(call)
        n = count(payload(call, schema=current_scope().schema)) + change
        if finish is not None:
            await finish.wait()
        note(tokens_in=n, tokens_out=5)
        return {"text": '{"amount":"0.0123456"}', "finish_reason": "stop", "usage": {"prompt_tokens": n, "output_tokens": 5}}

    provider.generate = generate
    opt = {"models": [BINDING], "prompt_counters": {"tiny": counter or PromptCounter(TOKENIZER, TEMPLATE, count)}}
    if limit:
        opt["limits"] = limit
    return rig(provider=provider, meter=meter, gateway=opt)


@pytest.mark.parametrize("difference", [-1, 0, 1])
@in_loop
async def test_exact_budget_includes_template_schema_and_completion(difference):
    f = station()
    request = ask(messages=MESSAGES, schema=SCHEMA, max_output_tokens=40)
    plan = f.gateway.count_prompt("tiny", request)
    assert plan.prompt_tokens == count(payload({"messages": MESSAGES}, schema=SCHEMA))
    result = await f.gateway.submit(task(model_id="tiny", model_digest=BINDING["digest"]), request, token_budget=plan.total + difference)
    if difference < 0:
        assert result["error"]["detail"] == "complete_prompt_over_budget"
        assert not f.provider.calls and not f.ledger.events()
    else:
        assert result["ok"] and len(f.provider.calls) == 1
        reserve, settle, _ = f.ledger.events()
        assert (reserve["tokens_reserved"], settle["tokens_charged"], result["accounting"]["payload_digest"]) == (
            plan.total, plan.prompt_tokens + 5, plan.payload_digest)
        assert MESSAGES[1]["content"] not in json.dumps(f.ledger.events())


@in_loop
async def test_count_identity_and_failed_counters_refuse_before_dispatch():
    def broken(_):
        raise ValueError("private implementation detail")

    original = PromptCounter(TOKENIZER, TEMPLATE, count)
    request = ask(messages=MESSAGES, schema=SCHEMA)
    for counter, detail in ((replace(original, tokenizer_sha256="9" * 64), "prompt_counter_identity_changed"),
                            (replace(original, count=broken), "prompt_count_unavailable")):
        f = station(counter=counter)
        result = await f.gateway.submit(task(model_id="tiny"), request, token_budget=1000)
        assert result["error"]["detail"] == detail
        assert not f.provider.calls and not f.ledger.events()


@in_loop
async def test_provider_disagreement_keeps_actual_counts_and_charges_the_reserved_floor():
    f = station(change=-1)
    request = ask(messages=MESSAGES, schema=SCHEMA)
    plan = f.gateway.count_prompt("tiny", request)
    r = await f.gateway.submit(task(model_id="tiny"), request, token_budget=plan.total)
    assert r["error"]["detail"] == "prompt_token_mismatch" and "text" not in r
    _, settle, _ = f.ledger.events()
    assert (settle["tokens_in"], settle["tokens_charged"], settle["tokens_basis"]) == (plan.prompt_tokens - 1, plan.total, "reserved")
    assert r["accounting"]["tokens_charged"] == plan.total


@in_loop
async def test_two_dispatches_competing_for_one_reservation_do_not_overspend():
    ready = asyncio.Event()
    meter = meter_with(task_budget={"max_tokens": 500, "max_wall_ms": 30_000, "max_steps": 2})
    f = station(meter=meter, finish=ready, limit={"max_concurrent": 2, "max_queued": 2})
    request = ask(messages=MESSAGES, schema=SCHEMA)
    plan = f.gateway.count_prompt("tiny", request)
    assert plan.total <= 500 < plan.total * 2
    first = asyncio.create_task(f.gateway.submit(task(model_id="tiny"), request, token_budget=plan.total))
    try:
        for _ in range(100):
            if f.provider.calls:
                break
            await asyncio.sleep(0)
        assert len(f.provider.calls) == 1
        denied = await f.gateway.submit(task(model_id="tiny", attempt=1), request, token_budget=plan.total)
        assert not denied["ok"] and not denied["accounting"]["dispatched"]
    finally:
        ready.set()
    assert (await first)["ok"]
    assert f.gateway.snapshot()["meter"]["open"] == 0


def test_loopback_uses_the_same_payload_for_counting_and_wire_format():
    p = create_loopback_provider(id="local", dialect="llama.cpp", endpoint="unix:/tmp/synthetic.sock",
                                 model={"id": "tiny", "context_tokens": 4096, "max_output_tokens": 50}, template_kwargs={"mode": "compact"})
    b = p.prompt_payload({"messages": MESSAGES, "response_format": "json", "max_output_tokens": 40}, schema=SCHEMA)
    assert b["response_format"]["json_schema"]["schema"] == SCHEMA and b["chat_template_kwargs"] == {"mode": "compact"}
    assert json.loads(p.serialize_prompt(b)) == b


@in_loop
async def test_last_dispatch_check_can_revoke_the_route_without_counting_a_call():
    f = station()
    r = await f.gateway.submit(task(model_id="tiny"), ask(messages=MESSAGES, schema=SCHEMA), token_budget=1000,
                               before_dispatch=lambda: "dispatch_no_longer_eligible")
    assert (r["error"]["code"], r["accounting"]["dispatched"], r["accounting"]["tokens_charged"]) == ("policy_denied", False, 0)
    assert f.provider.calls == [] and [e["kind"] for e in f.ledger.events()] == ["reserve", "settle", "memory_released"]


@pytest.mark.parametrize("slots", [1, 4])
@pytest.mark.parametrize("terminal", ["cancelled", "backend_error"])
@in_loop
async def test_measured_slots_settle_once_after_disconnect_or_late_usage(slots, terminal):
    f = station(limit={"max_concurrent": slots, "max_queued": 0})
    started, release = asyncio.Event(), asyncio.Event()

    async def generate(call, *, signal=None):
        f.provider.calls.append(call)
        if len(f.provider.calls) == slots:
            started.set()
        await release.wait()
        if terminal == "backend_error":
            raise InferenceError("backend_error")
        note(tokens_in=1, tokens_out=1)
        return {"text": "late payload", "finish_reason": "stop", "usage": {"prompt_tokens": 1, "output_tokens": 1}}

    f.provider.generate = generate
    request = ask(messages=MESSAGES, schema=SCHEMA)
    plan = f.gateway.count_prompt("tiny", request)
    signals = [CancelToken() for _ in range(slots)]
    pending = [
        asyncio.create_task(f.gateway.submit(task(task_id=f"task.slot{i}", model_id="tiny"), request, token_budget=plan.total, signal=signal))
        for i, signal in enumerate(signals)
    ]
    try:
        await asyncio.wait_for(started.wait(), 5)
        if terminal == "cancelled":
            for signal in signals:
                signal.cancel()
        else:
            release.set()
        replies = await asyncio.wait_for(asyncio.gather(*pending), 5)
        assert all(r["error"]["code"] == terminal and r["accounting"]["dispatched"] and "text" not in r for r in replies)
        assert all(r["accounting"]["tokens_charged"] == plan.total for r in replies)
    finally:
        release.set()
        await f.gateway.idle()
    events = f.ledger.events()
    assert [sum(e["kind"] == k for e in events) for k in ("reserve", "settle", "memory_released")] == [slots] * 3
    assert f.gateway.snapshot()["meter"]["open"] == 0
    assert "late payload" not in json.dumps(events) and MESSAGES[1]["content"] not in json.dumps(events)


@in_loop
async def test_payload_change_during_capability_check_never_dispatches():
    f = station()
    old = f.provider.capabilities

    async def capabilities(*, signal=None):
        f.provider.prompt_payload = lambda call, *, schema=None: {**payload(call, schema=schema), "generation_suffix": "<changed>"}
        return await old(signal=signal)

    f.provider.capabilities = capabilities
    request = ask(messages=MESSAGES, schema=SCHEMA)
    plan = f.gateway.count_prompt("tiny", request)
    result = await f.gateway.submit(task(model_id="tiny"), request, token_budget=plan.total)
    assert result["error"]["detail"] == "prompt_plan_changed"
    assert not result["accounting"]["dispatched"] and result["accounting"]["tokens_charged"] == 0
    assert not f.provider.calls
