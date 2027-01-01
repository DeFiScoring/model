from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from inference.inference_support import allow, ask, broker, clean, code_of, entry, in_loop, meter_with, rig, scripted, task, until

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.gateway import DENY_BROKER, create_gateway, estimate_context
from dsi_intelligence.inference.ports import PORTS, Deadline
from dsi_intelligence.inference.scope import note
from dsi_intelligence.telemetry.kill_switch import set_switch


def kinds(ledger: Any) -> list[str]:
    return [e["kind"] for e in ledger.events()]


@in_loop
async def test_a_completed_run_returns_text_counts_and_an_unqualified_run_record() -> None:
    f = rig(respond=lambda _: "a synthetic answer")
    r = await f.gateway.submit(task(), ask())
    assert r["ok"] is True, r
    assert (r["text"], r["tokens_out"]) == ("a synthetic answer", 5)
    assert (r["run"]["qualification"], r["run"]["synthetic"], r["run"]["upstream_commit"]) == ("unqualified", True, None)
    assert kinds(f.ledger) == ["reserve", "settle", "memory_released"]
    assert f.ledger.events()[1]["tokens_charged"] == r["tokens_in"] + r["tokens_out"]
    assert f.gateway.snapshot()["meter"]["pools"]["inference"]["used_bytes"] == 0


@in_loop
async def test_request_shape_and_roles_are_checked_before_anything_is_reserved() -> None:
    f = rig()
    m = {"role": "user", "content": "x"}
    cases = [
        (None, task(), "invalid_request"), (ask() | {"messages": [m | {"role": "tool"}]}, task(), "unsupported_role"),
        (ask() | {"messages": [m, m | {"role": "system"}]}, task(), "unsupported_role"), (ask(tools=[]), task(), "invalid_request"),
        (ask(max_output_tokens=0), task(), "invalid_request"), (ask(timeout_ms=0), task(), "invalid_request"),
        (ask(schema={"type": "object", "$ref": "x"}), task(), "invalid_request"), (ask(), task(task_id="Bad id"), "invalid_request"),
        (ask(), task(actor={"id": "actor.x"}), "invalid_request"), (ask("x" * 20_000), task(), "context_exceeded"),
        # Python has its own ways to be wrong: true is an integer, NaN is a number, and a text can hold half a character.
        (ask(max_output_tokens=True), task(), "invalid_request"), (ask(temperature=float("nan")), task(), "invalid_request"),
        (ask(schema=None), task(), "invalid_request"), (ask(), task(attempt=True), "invalid_request"), (ask(), None, "invalid_request"),
        (ask(messages=[m | {"content": b"x"}]), task(), "invalid_request"), (ask(), task(task_id="task.one\n"), "invalid_request"),
    ]
    for request, t, code in cases:
        assert (await f.gateway.submit(t, request))["error"]["code"] == code, (request, t)
    assert (f.ledger.events(), f.provider.calls) == ([], [])


@in_loop
async def test_without_a_broker_decision_for_the_exact_request_nothing_runs() -> None:
    def down(_: Any) -> None:
        raise RuntimeError("down")

    none = rig(gateway={"broker": DENY_BROKER})
    other = rig(gateway={"broker": broker(lambda p: allow({**p, "max_bytes": p["max_bytes"] + 1}))})
    broken = rig(gateway={"broker": broker(down)})
    assert (await none.gateway.submit(task(), ask()))["error"]["code"] == "policy_denied"
    want = {"code": "policy_denied", "class": "policy", "retryable": False, "detail": "subject_changed"}
    assert (await other.gateway.submit(task(), ask()))["error"] == want
    assert (await broken.gateway.submit(task(), ask()))["error"]["detail"] == "broker_error"
    for r in (none, other, broken):
        assert (r.provider.calls, r.ledger.events()) == ([], [])


def test_the_default_broker_denies() -> None:
    assert create_gateway.__kwdefaults__["broker"] is DENY_BROKER
    assert create_gateway.__kwdefaults__["authorize_model"]("p", "m") is False
    assert DENY_BROKER.authorize({}) is None


@in_loop
async def test_a_permission_withdrawn_while_the_job_was_queued_stops_the_dispatch() -> None:
    asked: list[Any] = []

    def once(p: dict[str, Any]) -> Any:
        asked.append(p)
        return allow(p) if len(asked) == 1 else None

    f = rig(gateway={"broker": broker(once)})
    assert (await f.gateway.submit(task(), ask()))["error"]["code"] == "policy_denied"
    assert (len(asked), f.provider.calls) == (2, [])


@in_loop
async def test_unqualified_revoked_unapproved_and_oversized_models_are_refused_with_no_substitute() -> None:
    cases = [
        ({"registry": [entry("tiny", licence_qualified=False)]}, "no_qualified_route"), ({"registry": [entry("tiny", revoked=True)]}, "no_qualified_route"),
        ({"registry": [entry("tiny", memory_mb=1000)]}, "insufficient_memory"), ({"hardware": {"memory_mb_available": None}}, "insufficient_memory"),
        ({"authorize_model": lambda *_: False}, "model_not_approved"),
    ]
    for o, code in cases:
        f = rig(gateway=o)
        assert (await f.gateway.submit(task(), ask()))["error"]["code"] == code
        assert f.provider.calls == []
    f = rig()
    assert (await f.gateway.submit(task(kind="finance"), ask()))["error"]["code"] == "no_qualified_route"
    assert (await f.gateway.submit(task(risk="high"), ask()))["error"]["code"] == "no_qualified_route"


def test_a_remote_provider_cannot_be_constructed() -> None:
    remote = type("Remote", (), {"id": "x", "locality": "remote"})()
    o = {"upstream": PORTS, "models": [], "registry": [], "hardware": {}, "limits": {"max_concurrent": 1, "max_queued": 0}}
    with pytest.raises(InferenceError) as e:
        create_gateway(providers=[remote], meter=meter_with(), **o)
    assert e.value.code == "remote_denied"
    with pytest.raises(ValueError, match="meter"):
        create_gateway(upstream=PORTS, providers=[], models=[])


SCHEMA = {"type": "object", "required": ["n"], "additionalProperties": False, "properties": {"n": {"type": "integer"}}}


@in_loop
async def test_structured_output_is_parsed_and_checked_and_bad_output_is_a_typed_failure() -> None:
    async def run(text: str, **o: Any) -> Any:
        return await rig(respond=lambda _: text).gateway.submit(task(), ask("x", **{"schema": SCHEMA, **o}))

    assert (await run('{"n":3}'))["json"] == {"n": 3}
    assert (await run("not json"))["error"]["code"] == "malformed_output"
    assert (await run('{"n":"3"}'))["error"]["code"] == "schema_mismatch"
    assert (await run('{"n":3,"m":1}'))["error"]["code"] == "schema_mismatch"
    assert (await run('{"n":' + "1" * 100 + "}", max_output_tokens=5))["error"]["code"] == "truncated"
    assert (await rig(respond=lambda _: "   ").gateway.submit(task(), ask()))["error"]["code"] == "empty_output"
    # json.loads alone would take both of these.
    assert (await run('{"n":NaN}'))["error"]["code"] == "malformed_output"
    assert (await run("[" * 5000))["error"]["code"] in ("malformed_output", "truncated")


@in_loop
async def test_truncated_text_is_a_failure_unless_the_caller_accepts_it() -> None:
    long = {"respond": lambda _: "x" * 400}
    assert (await rig(**long).gateway.submit(task(), ask("x", max_output_tokens=10)))["error"]["code"] == "truncated"
    r = await rig(**long).gateway.submit(task(), ask("x", max_output_tokens=10, allow_truncated=True))
    assert (r["truncated"], r["tokens_out"]) == (True, 10)


@in_loop
async def test_absent_token_counts_are_never_treated_as_metered_success() -> None:
    async def generate(_call: Any, **_: Any) -> None:
        raise InferenceError("usage_missing")

    provider = scripted()
    provider.generate = generate
    f = rig(provider=provider)
    assert (await f.gateway.submit(task(), ask()))["error"]["code"] == "usage_missing"
    s = next(e for e in f.ledger.events() if e["kind"] == "settle")
    assert s["tokens_basis"] == "reserved" and s["tokens_charged"] > 0


def held(finish: asyncio.Event) -> Any:
    """A backend that does not stop when it is told to."""
    provider = scripted()

    async def generate(call: Any, **_: Any) -> dict[str, Any]:
        provider.calls.append(call)
        await finish.wait()
        return {"text": "late", "finish_reason": "stop", "usage": {"prompt_tokens": 1, "output_tokens": 1}}

    provider.generate = generate
    return provider


@in_loop
async def test_cancellation_returns_at_once_and_releases_memory_once_only_after_the_backend_stops() -> None:
    finish, c = asyncio.Event(), CancelToken()
    f = rig(provider=held(finish))
    p = asyncio.ensure_future(f.gateway.submit(task(), ask(), signal=c))
    await until(lambda: f.provider.calls != [])
    c.cancel()
    assert (await p)["error"]["code"] == "cancelled"
    assert f.meter.snapshot()["pools"]["inference"]["used_bytes"] > 0, "memory stays counted while the backend runs"
    assert f.gateway.snapshot()["scheduler"]["running"] == 1
    finish.set()
    await f.gateway.idle()
    assert f.meter.snapshot()["pools"]["inference"]["used_bytes"] == 0
    assert sorted(kinds(f.ledger)) == ["memory_released", "reserve", "settle"]
    assert next(e for e in f.ledger.events() if e["kind"] == "settle")["outcome"] == "cancelled"


@in_loop
async def test_a_caller_whose_task_is_cancelled_leaves_nothing_reserved() -> None:
    f = rig(latency_ms=5000)
    p = asyncio.ensure_future(f.gateway.submit(task(), ask()))
    await until(lambda: f.provider.calls != [])
    queued = asyncio.ensure_future(f.gateway.submit(task(task_id="task.two"), ask()))
    await asyncio.sleep(0.02)
    for x in (queued, p):
        x.cancel()
        with pytest.raises(asyncio.CancelledError):
            await x
    await f.gateway.idle()
    clean(f.meter)
    assert [e["outcome"] for e in f.ledger.events() if e["kind"] == "settle"] == ["cancelled"]


@in_loop
async def test_a_timeout_a_queued_cancellation_and_an_early_abort_leave_nothing_reserved() -> None:
    finish = asyncio.Event()

    async def respond(_: dict[str, Any]) -> str:
        await finish.wait()
        return "ok"

    f = rig(respond=respond, gateway={"now": lambda: 0})
    # Exercise expiry after dispatch without requiring the runner to authorize
    # and reserve within 30 ms. test_limits.py separately exercises real timers.
    deadline = Deadline(60_000)
    try:
        with patch("dsi_intelligence.inference.gateway.deadline_in", return_value=deadline) as timer:
            timed = asyncio.ensure_future(f.gateway.submit(task(), ask("x", timeout_ms=30)))
            await until(lambda: len(f.provider.calls) == 1)
            timer.assert_called_once_with(30)
            deadline.signal.cancel("timeout")
            assert (await timed)["error"]["code"] == "timeout"
            assert f.gateway.snapshot()["scheduler"]["running"] == 1
            finish.set()
            await f.gateway.idle()
            clean(f.meter)
    finally:
        deadline.clear()

    finish.clear()
    first, c = asyncio.ensure_future(f.gateway.submit(task(task_id="task.two"), ask())), CancelToken()
    await until(lambda: len(f.provider.calls) == 2)
    second = asyncio.ensure_future(f.gateway.submit(task(task_id="task.three"), ask(), signal=c))
    await until(lambda: f.gateway.snapshot()["scheduler"]["queued"] == 1)
    c.cancel()
    assert (await second)["error"]["code"] == "cancelled"
    finish.set()
    assert (await first)["ok"] is True
    gone = CancelToken()
    gone.cancel()
    assert (await f.gateway.submit(task(task_id="task.four"), ask(), signal=gone))["error"]["code"] == "cancelled"
    await f.gateway.idle()
    assert len(f.provider.calls) == 2
    clean(f.meter)
    assert [e["outcome"] for e in f.ledger.events() if e["kind"] == "settle"] == ["timeout", "completed"]

@in_loop
async def test_a_full_queue_and_a_repeated_attempt_are_refused() -> None:
    f = rig(latency_ms=50, gateway={"limits": {"max_concurrent": 1, "max_queued": 0}})
    a = asyncio.ensure_future(f.gateway.submit(task(), ask()))
    await asyncio.sleep(0.01)
    assert (await f.gateway.submit(task(task_id="task.b"), ask()))["error"]["code"] == "overloaded"
    assert (await a)["ok"] is True
    assert (await f.gateway.submit(task(), ask()))["error"]["code"] == "duplicate_attempt"
    assert (await f.gateway.submit(task(attempt=1), ask()))["ok"] is True


@in_loop
async def test_the_emergency_stop_cancels_running_and_queued_work_and_refuses_new_work(tmp_path: Path) -> None:
    switch_file = tmp_path / "switch"
    first = rig(gateway={"switch_file": switch_file})
    assert (await first.gateway.submit(task(), ask()))["error"]["code"] == "halted"
    first.gateway.close()
    set_switch(switch_file, "enabled")
    f = rig(latency_ms=5000, gateway={"switch_file": switch_file})
    running = asyncio.ensure_future(f.gateway.submit(task(), ask()))
    queued = asyncio.ensure_future(f.gateway.submit(task(task_id="task.b"), ask()))
    await until(lambda: f.provider.calls != [])
    set_switch(switch_file, "stopped")
    assert [(await x)["error"]["code"] for x in (running, queued)] == ["halted", "halted"]
    assert (await f.gateway.submit(task(task_id="task.c"), ask()))["error"]["code"] == "halted"
    assert len(f.provider.calls) == 1
    await f.gateway.idle()
    f.gateway.close()


def test_a_gateway_made_before_the_event_loop_still_watches_the_switch(tmp_path: Path) -> None:
    switch_file = tmp_path / "switch"
    set_switch(switch_file, "enabled")
    f = rig(latency_ms=5000, gateway={"switch_file": switch_file})

    async def go() -> str:
        p = asyncio.ensure_future(f.gateway.submit(task(), ask()))
        await until(lambda: f.provider.calls != [])
        set_switch(switch_file, "stopped")
        code = (await p)["error"]["code"]
        await f.gateway.idle()
        f.gateway.close()
        return code

    assert asyncio.run(go()) == "halted"


@in_loop
async def test_a_breached_budget_stops_later_work_for_that_task_only() -> None:
    f = rig(meter=meter_with(task_budget={"max_tokens": 90, "max_wall_ms": 10**7, "max_steps": 10}))
    assert (await f.gateway.submit(task(), ask("x", max_output_tokens=200)))["error"]["code"] == "budget_exceeded"
    assert (await f.gateway.submit(task(attempt=1), ask()))["error"]["code"] == "budget_exceeded"
    assert (await f.gateway.submit(task(task_id="task.other"), ask()))["ok"] is True


def lie(output_tokens: int, prompt_tokens: int, size: int) -> Any:
    provider = scripted()
    honest = provider.generate

    async def generate(call: Any, **o: Any) -> dict[str, Any]:
        await honest(call, **o)
        note(tokens_in=prompt_tokens, tokens_out=output_tokens, finish_reason="stop")
        return {"text": "x" * size, "finish_reason": "stop", "usage": {"prompt_tokens": prompt_tokens, "output_tokens": output_tokens}}

    provider.generate = generate
    return provider


@in_loop
async def test_token_counts_that_are_too_low_for_the_text_fail_the_run_and_are_charged_in_full() -> None:
    for out, prompt, size, content in ((1, 1, 200_000, "hello"), (5, 1, 20, "word " * 200)):
        f = rig(provider=lie(out, prompt, size))
        r = await f.gateway.submit(task(), ask(content))
        assert (r["ok"], r["error"]["code"], r["error"]["detail"]) == (False, "backend_error", "token_counts_too_low")
        reserve, settle, *_ = f.ledger.events()
        assert (settle["tokens_basis"], settle["tokens_charged"]) == ("reserved", reserve["tokens_reserved"])
    assert (await rig(provider=lie(2, 2, 400)).gateway.submit(task(), ask()))["ok"] is True


@in_loop
async def test_a_request_that_is_changed_after_it_was_sent_does_not_change_the_run() -> None:
    f, request = rig(latency_ms=30), ask("first")
    p = asyncio.ensure_future(f.gateway.submit(task(), request))
    await until(lambda: f.provider.calls != [])
    request["messages"][0]["content"] = "second"
    assert (await p)["ok"] is True
    assert f.provider.calls[0]["messages"] == [{"role": "user", "content": "first"}]


def test_the_context_estimate_counts_bytes() -> None:
    assert [estimate_context([{"role": "user", "content": c}]) for c in ("", "abc", "ż" * 3, "😀")] == [11, 12, 13, 12]
    assert re.fullmatch(r"[0-9a-f]{64}", rig().gateway.tool["digest"])


@in_loop
async def test_an_error_never_repeats_the_request() -> None:
    secret = "SECRET-canary-text"

    def fail(_: Any) -> None:
        raise RuntimeError(secret)

    for f in (rig(respond=fail), rig(gateway={"broker": broker(fail)})):
        r = await f.gateway.submit(task(), ask(secret))
        assert r["ok"] is False and secret not in repr(r) and secret not in repr(f.ledger.events())
    assert await code_of(asyncio.sleep(0)) == "ok"
