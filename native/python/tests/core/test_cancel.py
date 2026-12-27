from __future__ import annotations

import asyncio

import pytest

from dsi_intelligence.core.authority import UnavailableAuthority
from dsi_intelligence.core.cancel import Cancelled, CancelToken, guarded
from dsi_intelligence.core.errors import DsiError


def test_cancelled_work_is_stopped_and_awaited() -> None:
    ended: list[str] = []

    async def work() -> str:
        try:
            await asyncio.sleep(30)
        finally:
            ended.append("cleaned")
        return "done"

    async def go() -> None:
        token = CancelToken()
        child = CancelToken(token)
        asyncio.get_running_loop().call_later(0.01, token.cancel, "stop")
        with pytest.raises(Cancelled) as e:
            await guarded(work(), child)
        assert e.value.reason == "stop" and ended == ["cleaned"]
        with pytest.raises(Cancelled):
            await guarded(work(), child)
        assert await guarded(asyncio.sleep(0, "x"), CancelToken()) == "x"
        # The caller's own cancellation is not turned into a result.
        outer = asyncio.create_task(guarded(work(), CancelToken()))
        await asyncio.sleep(0.01)
        outer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await outer

    asyncio.run(go())


def test_a_finished_child_lets_go_of_its_parent() -> None:
    parent = CancelToken()
    CancelToken(parent).close()
    assert parent._callbacks == []


def test_without_the_authority_every_approval_is_refused() -> None:
    with pytest.raises(DsiError) as e:
        UnavailableAuthority().authenticate({}, {})
    assert e.value.exit == 6
