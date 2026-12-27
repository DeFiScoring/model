"""Reduces a failing input to a minimal regression fixture and pairs it with a negative example."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail

#: Says whether an input still fails. Only True and False count, so a broken check is never taken for an answer.
Fails = Callable[[list[Any]], Awaitable[bool] | bool]


async def _ask(fails: Fails, parts: Sequence[Any]) -> Any:
    answer = fails(list(parts))
    return await answer if inspect.isawaitable(answer) else answer


async def minimize(parts: Sequence[Any], fails: Fails, *, max_runs: int = 2000) -> dict[str, Any]:
    """Delta debugging. Removing any single part of the result makes the failure disappear."""
    runs = 0

    async def check(x: Sequence[Any]) -> bool:
        nonlocal runs
        runs += 1
        if runs > max_runs:
            fail("abstained", "fixture_run_limit")
        return await _ask(fails, x) is True

    async def without_one_piece(kept: list[Any], size: int) -> list[Any] | None:
        for at in range(0, len(kept), size):
            rest = kept[:at] + kept[at + size :]
            if rest and await check(rest):
                return rest
        return None

    if not await check(parts):
        fail("abstained", "failure_not_reproduced")
    kept, pieces = list(parts), 2
    while len(kept) > 1:
        size = -(-len(kept) // pieces)
        smaller = await without_one_piece(kept, size)
        if smaller is not None:
            kept, pieces = smaller, max(2, pieces - 1)
        elif size == 1:
            break
        else:
            pieces = min(len(kept), pieces * 2)
    return {"parts": kept, "runs": runs}


async def build_fixture(
    *, parts: Sequence[Any], negative: Any, fails: Fails, scope: Any, counterevidence: Sequence[str] = (), repeats: int = 3,
) -> dict[str, Any]:
    """negative looks like the failure and must not fail. It marks where the lesson stops.

    repeats guards against a flaky failure, which cannot be a regression test.
    """
    if not isinstance(negative, list) or not negative or not isinstance(scope, list) or not scope:
        fail("usage", "fixture_needs_negative_example_and_scope")
    small = await minimize(parts, fails)
    for _ in range(repeats):
        if await _ask(fails, small["parts"]) is not True:
            fail("abstained", "failure_is_flaky")
        if await _ask(fails, negative) is not False:
            fail("abstained", "negative_example_fails_too")
    body = {
        "schema": "dsi.regression-fixture.v1", "positive": small["parts"], "negative": negative, "scope": scope,
        "counterevidence": list(counterevidence),
    }
    return {**body, "digest": digest(body), "runs": small["runs"] + repeats * 2}
