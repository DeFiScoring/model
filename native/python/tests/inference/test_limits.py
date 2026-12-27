"""A request must end at its deadline, on cancellation and on a halt, and must leave no reservation behind."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from inference.inference_support import allow, ask, broker, clean, entry, fake_server, in_loop, rig, say, sse, task, until, within

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.providers.loopback import create_loopback_provider
from dsi_intelligence.inference.structured import schema_problems
from dsi_intelligence.telemetry.kill_switch import set_switch


def provider(endpoint: str, **o: Any) -> Any:
    return create_loopback_provider(id="lb", dialect="llama.cpp", endpoint=endpoint, model={"id": "tiny", "context_tokens": 4096, "max_output_tokens": 1024, **o})


SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}}


async def never(*_: Any) -> None:
    await asyncio.Event().wait()


def silent(*_: Any) -> None:
    return None


@in_loop
async def test_a_server_that_never_answers_cannot_hold_a_request_past_its_deadline_a_cancellation_or_a_halt(tmp_path: Path) -> None:
    async with fake_server(tmp_path, silent, health=silent) as s:
        for code, act, timeout_ms in (("timeout", lambda g, c: None, 80), ("cancelled", lambda g, c: c.cancel(), 5000), ("halted", lambda g, c: g.halt(), 5000)):
            f, c = rig(provider=provider(s.endpoint)), CancelToken()
            p = asyncio.ensure_future(f.gateway.submit(task(), ask("x", schema=SCHEMA, timeout_ms=timeout_ms), signal=c))
            await asyncio.sleep(0.03)
            act(f.gateway, c)
            assert (await within(p))["error"]["code"] == code
            await f.gateway.idle()
            clean(f.meter)
        assert s.seen and all(r.url in ("/health", "/v1/models", "/props", "/v1/chat/completions") for r in s.seen)


@in_loop
async def test_a_broker_that_never_answers_cannot_hold_a_request_or_an_embedding(tmp_path: Path) -> None:
    async with fake_server(tmp_path, silent) as s:
        f = rig(provider=provider(s.endpoint, embeddings=True), gateway={"broker": broker(never)})
        assert (await within(f.gateway.submit(task(), ask("x", timeout_ms=50))))["error"]["code"] == "timeout"
        assert (await within(f.gateway.embed(task(), model_id="tiny", texts=["a"], timeout_ms=50)))["error"]["code"] == "timeout"
        clean(f.meter)
        assert s.seen == []


@in_loop
async def test_a_caller_that_leaves_during_either_permission_check_leaves_no_reservation() -> None:
    for at in (0, 1):
        c, asked = CancelToken(), []

        async def leave(p: Any, at: int = at, c: CancelToken = c, asked: list[Any] = asked) -> Any:
            asked.append(p)
            if len(asked) - 1 == at:
                c.cancel()
            return allow(p)

        f = rig(gateway={"broker": broker(leave)})
        assert (await f.gateway.submit(task(), ask(), signal=c))["error"]["code"] == "cancelled"
        await f.gateway.idle()
        clean(f.meter)
        assert (f.provider.calls, len(asked)) == ([], at + 1)


@in_loop
async def test_impossible_numbers_from_a_backend_are_unknown_and_the_reservation_is_still_settled(tmp_path: Path) -> None:
    chunks: list[Any] = []
    async with fake_server(tmp_path, lambda r, res: sse(res, chunks)) as s:
        async def go(new: list[Any]) -> Any:
            chunks[:] = new
            f = rig(provider=provider(s.endpoint))
            r = await f.gateway.submit(task(), ask())
            await f.gateway.idle()
            clean(f.meter)
            return r, f.ledger.events()[1]

        for bad in (-1, 1.5, "5", True, 1e300):
            r, settle = await go(say("hi", usage={"prompt_tokens": bad, "completion_tokens": 3}))
            assert (r["error"]["code"], settle["tokens_basis"]) == ("usage_missing", "reserved")
        for bad in (-1, "x", None, [1], 1e400):
            timed = say("hi")
            timed[2]["timings"] = {"predicted_ms": bad, "prompt_ms": 1}
            if bad == 1e400:
                timed[2] = '{"model":"tiny","choices":[{"delta":{},"finish_reason":"stop"}],"timings":{"predicted_ms":1e400,"prompt_ms":1}}'
            r, settle = await go(timed)
            assert r["ok"] is True, (bad, r)


@in_loop
async def test_a_malformed_schema_is_refused_before_a_run_and_an_absent_field_stays_absent() -> None:
    for bad in ({"required": 5}, {"required": [1]}, {"enum": "ab"}, {"enum": []}, {"maxLength": -1}, {"minimum": "0"}, {"items": 3}, {"maxItems": True}, {"minimum": float("nan")}):
        assert schema_problems(bad), bad
    f = rig()
    assert (await f.gateway.submit(task(), ask("x", schema={"type": "object", "required": 5})))["error"]["code"] == "invalid_request"
    assert f.provider.calls == []
    assert (await f.gateway.submit(task(), ask("x", stop=[])))["ok"] is True
    assert "stop" not in f.provider.calls[0] or not f.provider.calls[0]["stop"]
    await f.gateway.idle()
    clean(f.meter)


@in_loop
async def test_a_halt_or_a_cancellation_stops_an_embedding_and_embeddings_count_against_the_concurrency_limit(tmp_path: Path) -> None:
    open_now = 0

    async def hold(_r: Any, res: Any) -> None:
        nonlocal open_now
        open_now += 1

        async def left() -> None:
            nonlocal open_now
            await res.closed.wait()
            open_now -= 1

        res.watch = asyncio.ensure_future(left())

    async with fake_server(tmp_path, hold) as s:
        file = tmp_path / "switch"
        set_switch(file, "enabled")
        f = rig(provider=provider(s.endpoint, embeddings=True), gateway={"switch_file": file})

        def embed(attempt: int, **o: Any) -> Any:
            return asyncio.ensure_future(f.gateway.embed(task(attempt=attempt), model_id="tiny", texts=["a"], **o))

        c = CancelToken()
        one = embed(0, signal=c)
        await until(lambda: open_now == 1)
        assert (await embed(1))["error"]["code"] == "overloaded"
        waiting = f.gateway.submit(task(task_id="task.two"), ask("x", timeout_ms=60))
        assert (await within(waiting))["error"]["code"] == "timeout", "a generation waits for the slot"
        c.cancel()
        assert (await within(one))["error"]["code"] == "cancelled"
        await until(lambda: open_now == 0)
        two = embed(2)
        await until(lambda: open_now == 1)
        set_switch(file, "stopped")
        assert (await within(two))["error"]["code"] == "halted"
        await until(lambda: open_now == 0)
        clean(f.meter)
        f.gateway.close()


@in_loop
async def test_a_generation_runs_as_soon_as_an_embedding_frees_its_slot(tmp_path: Path) -> None:
    go = asyncio.Event()

    async def answer(r: Any, res: Any) -> None:
        if r.url.endswith("embeddings"):
            await go.wait()
            res.end('{"data":[{"index":0,"embedding":[1,2]}],"usage":{"prompt_tokens":1}}')
        else:
            sse(res, say("x"))

    async with fake_server(tmp_path, answer) as s:
        f = rig(provider=provider(s.endpoint, embeddings=True))
        one = asyncio.ensure_future(f.gateway.embed(task(), model_id="tiny", texts=["a"]))
        await until(lambda: s.seen != [])
        two = asyncio.ensure_future(f.gateway.submit(task(task_id="task.two"), ask()))
        await asyncio.sleep(0.02)
        assert not two.done()
        go.set()
        assert ((await one)["ok"], (await two)["ok"]) == (True, True)
        clean(f.meter)


@in_loop
async def test_a_cancelled_task_stops_an_embedding_and_settles_it(tmp_path: Path) -> None:
    async with fake_server(tmp_path, silent) as s:
        f = rig(provider=provider(s.endpoint, embeddings=True))
        p = asyncio.ensure_future(f.gateway.embed(task(), model_id="tiny", texts=["a"]))
        await until(lambda: s.seen != [])
        p.cancel()
        with pytest.raises(asyncio.CancelledError):
            await p
        clean(f.meter)
        await until(lambda: s.seen[0].closed)


@in_loop
async def test_the_qualified_model_bytes_must_be_the_ones_that_are_served() -> None:
    f = rig()
    assert (await f.gateway.submit(task(model_id="tiny", model_digest="2" * 64), ask()))["error"]["code"] == "backend_identity_mismatch"
    assert f.provider.calls == []
    assert (await f.gateway.submit(task(model_id="tiny", model_digest="1" * 64), ask()))["ok"] is True
    with pytest.raises(InferenceError) as e:
        rig(gateway={"registry": [entry("tiny", digest="2" * 64)]})
    assert e.value.code == "backend_identity_mismatch"
