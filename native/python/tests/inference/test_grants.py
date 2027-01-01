from __future__ import annotations

import asyncio
import time
from typing import Any

from inference.inference_support import allow, ask, broker, clean, in_loop, rig, task

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.inference.grants import OPERATION, request_grant, session_broker

SESSION = "5" * 64


class Granting:
    """Follows the interface of the capability broker."""

    def __init__(self, *, authorize: str | None = None, redeem: str | None = None, live: Any = lambda: {"ok": True, "code": "allowed"}) -> None:
        self.log: list[str] = []
        self.requests: dict[str, Any] = {}
        self.used: Any = None
        self._deny_authorize, self._deny_redeem, self._live = authorize, redeem, live

    def authorize(self, r: dict[str, Any]) -> dict[str, Any]:
        self.log.append("authorize")
        if self._deny_authorize:
            return {"decision": "deny", "code": self._deny_authorize, "record": None}
        grant_id = f"g-{len(self.requests) + 1}"
        self.requests[grant_id] = r
        return {"decision": "allow", "code": "allowed", "record": allow(r["permission"]), "grant": {"grant_id": grant_id}}

    def redeem(self, id: str, r: dict[str, Any]) -> dict[str, Any]:
        self.log.append(f"redeem {id}")
        if self._deny_redeem or digest(r) != digest(self.requests[id]):
            return {"decision": "deny", "code": self._deny_redeem or "grant_mismatch"}
        return {"decision": "allow", "code": "allowed"}

    def check(self, _id: str) -> Any:
        return self._live()

    def settle(self, id: str, actual: dict[str, Any]) -> dict[str, Any]:
        self.log.append(f"settle {id} {actual['calls']}")
        self.used = actual
        return {"decision": "allow"}


def with_broker(b: Granting, **o: Any) -> Any:
    return rig(**o, gateway={"broker": session_broker(b, SESSION), "grant_poll_ms": 5})


@in_loop
async def test_a_grant_is_redeemed_just_before_the_work_and_settled_once_with_the_real_use() -> None:
    b = Granting()
    f = with_broker(b, respond=lambda _: {"text": "hi"})
    r = await f.gateway.submit(task(purpose="answer"), ask())
    assert r["ok"] is True, r
    assert b.log == ["authorize", "settle g-1 0", "authorize", "redeem g-2", "settle g-2 1"]
    assert b.used["tokens"] == r["tokens_in"] + r["tokens_out"]
    p = b.requests["g-2"]["permission"]
    assert {k: v for k, v in b.requests["g-2"].items() if k != "permission"} == {"session": SESSION, "lease": None, "approval": None}
    assert [p["operation"], p["tool"]["name"], p["host"], p["purpose"]] == [OPERATION["operation"], OPERATION["tool"], OPERATION["host"], "answer"]
    assert p["tool"] == f.gateway.tool, "the pinned digest is the one that is sent"
    assert p["inputs"][0]["digest"] != b.requests["g-1"]["permission"]["inputs"][0]["digest"], "the second request names the model"


@in_loop
async def test_a_denial_at_either_step_dispatches_nothing_and_an_unused_grant_goes_back() -> None:
    assert (await with_broker(Granting(authorize="halted")).gateway.submit(task(), ask()))["error"]["detail"] == "halted"
    late = Granting(redeem="session_revoked")
    f = with_broker(late)
    r = await f.gateway.submit(task(), ask())
    assert (r["error"]["code"], r["error"]["detail"]) == ("policy_denied", "session_revoked")
    assert late.log[-1] == "settle g-2 0"
    assert next(e for e in f.ledger.events() if e["kind"] == "settle")["tokens_charged"] == 0
    assert f.provider.calls == []


@in_loop
async def test_work_stops_when_the_grant_is_withdrawn_or_the_broker_stops_answering() -> None:
    def gone() -> None:
        raise RuntimeError("gone")

    for live, why in ((lambda: {"ok": False, "code": "halted"}, "halted"), (gone, "broker_error"), (lambda: {"ok": 1}, "broker_error")):
        b = Granting(live=lambda: live() if f.provider.calls else {"ok": True})
        f, t0 = with_broker(b, latency_ms=5000), time.monotonic()
        r = await f.gateway.submit(task(), ask())
        assert (r["ok"], r["error"]["code"], r["error"]["detail"]) == (False, "policy_denied", why)
        assert time.monotonic() - t0 < 2
        assert f.provider.calls and b.log.count("settle g-2 1") == 1
        assert f.meter.snapshot()["pools"]["inference"]["used_bytes"] == 0


@in_loop
async def test_cancelled_work_settles_its_grant_too() -> None:
    b, c = Granting(), CancelToken()
    f = with_broker(b, latency_ms=5000)
    p = asyncio.ensure_future(f.gateway.submit(task(), ask(), signal=c))
    await asyncio.sleep(0.03)
    c.cancel()
    assert (await p)["error"]["code"] == "cancelled"
    await f.gateway.idle()
    await asyncio.sleep(0.005)
    assert len([x for x in b.log if x.startswith("settle g-2")]) == 1


@in_loop
async def test_an_allowed_answer_without_a_grant_is_refused() -> None:
    b = broker(lambda p: {"decision": "allow", "code": "allowed", "record": allow(p)})
    assert (await rig(gateway={"broker": b}).gateway.submit(task(), ask()))["error"]["detail"] == "grant_missing"


@in_loop
async def test_a_grant_that_arrives_after_the_caller_left_goes_back_unused() -> None:
    b, c = Granting(), CancelToken()
    entered, release, settled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slowly(r: dict[str, Any]) -> dict[str, Any]:
        entered.set()
        await release.wait()
        return Granting.authorize(b, r)

    def settle(id: str, actual: dict[str, Any]) -> dict[str, Any]:
        result = Granting.settle(b, id, actual)
        settled.set()
        return result

    b.authorize, b.settle = slowly, settle
    f = with_broker(b)
    p = asyncio.ensure_future(f.gateway.submit(task(), ask(), signal=c))
    await asyncio.wait_for(entered.wait(), timeout=1)
    c.cancel()
    assert (await p)["error"]["code"] == "cancelled"
    release.set()
    await asyncio.wait_for(settled.wait(), timeout=1)
    assert b.log == ["authorize", "settle g-1 0"]
    clean(f.meter)


@in_loop
async def test_a_broker_code_is_repeated_only_when_it_is_a_plain_code() -> None:
    for code, why in (("rights_expired", "rights_expired"), ("Token abc", "broker_denied"), (None, "broker_denied"), (5, "broker_denied"), ("a" * 81, "broker_denied"), ("a\n", "broker_denied")):
        error, grant = await request_grant(broker(lambda _p, code=code: {"decision": "deny", "code": code, "record": None}), {}, clock=lambda: 0)
        assert (error["detail"], grant) == (why, None)


@in_loop
async def test_a_slow_broker_is_given_up_and_stopped() -> None:
    stopped = asyncio.Event()

    async def never(_p: Any) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    error, _ = await request_grant(broker(never), {}, clock=lambda: 0, limit_ms=10)
    assert error["detail"] == "broker_error"
    await asyncio.wait_for(stopped.wait(), 1)
