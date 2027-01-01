"""One ladder may not spend the review allowance twice."""

import pytest
from inference.inference_support import in_loop
from routing.test_ladder import OTHER, Q27, SMALL, setup


@pytest.mark.parametrize(("tokens", "wall"), [(100, 1000), (990, 100)])
@in_loop
async def test_an_author_that_consumes_the_reviewer_reserve_never_dispatches_review(tokens, wall):
    f = setup([SMALL, OTHER], {Q27: {"status": "answered", "output": "private draft", "tokens": tokens, "wall_ms": wall}})
    r = await f.go(needs_review=True, review_tokens=100)
    assert f.calls == [f"model:{Q27}"]
    assert r["outcome"] == "abstained" and r["output"] is None


@pytest.mark.parametrize(("elapsed", "reviews"), [(999, 1), (1000, 0), (1001, 0)])
@in_loop
async def test_review_uses_the_absolute_clock_when_the_author_reports_zero(elapsed, reviews):
    from types import SimpleNamespace


    now, seen = [0], []

    async def author(*_):
        now[0] = elapsed
        return {"status": "answered", "output": "draft", "tokens": 100, "wall_ms": 0}

    async def review(_d, _t, _o, budget):
        seen.append(budget["wall_ms"])
        return {"status": "agreed", "tokens": 50, "wall_ms": 0}

    f = setup([SMALL, OTHER])
    r = await f.go(run=SimpleNamespace(model=author, review=review), now=lambda: now[0], needs_review=True, review_tokens=100)
    assert len(seen) == reviews
    assert r["used"]["wall_ms"] >= elapsed
    if reviews:
        assert seen == [1] and r["outcome"] == "answered"
    else:
        assert r["outcome"] == "abstained" and r["output"] is None


@pytest.mark.parametrize("revoked", [False, True])
@in_loop
async def test_reviewer_expiry_and_revocation_during_authorship_do_not_trigger_substitution(revoked):
    from types import SimpleNamespace

    from routing.routing_support import AT

    from dsi_intelligence.core.times import iso, utc_ms

    now = [0]
    reviewer = {**OTHER, "qualified": {"independent_review": {"evidence_ref": "synthetic", "expires_at": iso(utc_ms(AT) + 10)}}}
    spare = {**OTHER, "cost_per_accepted_micros": 10}
    # The pinned reviewer is the only one with its route. Adding a different record under that candidate would replace its identity.
    f = setup([SMALL, reviewer, spare])

    async def author(*_):
        if revoked:
            reviewer["revoked"] = True
        else:
            now[0] = 10
        return {"status": "answered", "output": "private draft", "tokens": 100, "wall_ms": 0}

    async def review(*_):
        pytest.fail("a reviewer that lost eligibility must not run")

    r = await f.go(run=SimpleNamespace(model=author, review=review), now=lambda: now[0], needs_review=True, review_tokens=100)
    assert (r["outcome"], r["reason"], r["output"]) == ("abstained", "reviewer_no_longer_eligible", None)
    assert [s["kind"] for s in r["steps"]] == ["model"]


@in_loop
async def test_author_dispatch_rechecks_the_pinned_reviewer_after_prompt_preparation():
    from types import SimpleNamespace

    reviewer = dict(OTHER)
    f = setup([SMALL, reviewer])
    dispatched = []

    async def author(_decision, _task, allowed):
        reviewer["revoked"] = True
        if reason := allowed["authorize"]():
            return {"status": "abstained", "reason": reason, "tokens": 0}
        dispatched.append("author")
        return {"status": "answered", "output": "draft", "tokens": 100}

    async def review(*_):
        pytest.fail("the pinned reviewer was revoked")

    r = await f.go(run=SimpleNamespace(model=author, review=review), needs_review=True, review_tokens=100)
    assert dispatched == []
    assert r["outcome"] == "abstained" and r["output"] is None
    assert (r["steps"][0]["reason"], r["used"]["tokens"]) == ("reviewer_no_longer_eligible", 0)


@in_loop
async def test_cancellation_stops_an_active_callback_and_charges_unknown_usage_once():
    import asyncio
    from types import SimpleNamespace

    from dsi_intelligence.core.cancel import CancelToken

    entered, closed, token = asyncio.Event(), asyncio.Event(), CancelToken()

    async def author(*_):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def review(*_):
        pytest.fail("review must not start after cancellation")

    f = setup([SMALL, OTHER])
    request = asyncio.create_task(f.go(run=SimpleNamespace(model=author, review=review), signal=token, needs_review=True, review_tokens=100))
    await entered.wait()
    token.cancel()
    r = await request
    assert closed.is_set() and r["reason"] == "cancelled" and r["output"] is None
    assert r["used"]["tokens"] == 400 and len(r["steps"]) == 1


@pytest.mark.parametrize("revoked_role", ["author", "reviewer"])
@in_loop
async def test_an_author_or_reviewer_revoked_before_release_cannot_publish(revoked_role):
    from types import SimpleNamespace

    author_model, reviewer_model = dict(SMALL), dict(OTHER)

    async def author(*_):
        if revoked_role == "author":
            author_model["revoked"] = True
        return {"status": "answered", "output": "private draft", "tokens": 100}

    async def review(*_):
        assert revoked_role == "reviewer", "a revoked author should not dispatch a review"
        reviewer_model["revoked"] = True
        return {"status": "agreed", "tokens": 25}

    f = setup([author_model, reviewer_model])
    r = await f.go(run=SimpleNamespace(model=author, review=review), needs_review=True, review_tokens=100)
    expected = "dispatch_no_longer_eligible" if revoked_role == "author" else "reviewer_no_longer_eligible"
    assert (r["outcome"], r["reason"], r["output"]) == ("abstained", expected, None)
    assert r["used"]["tokens"] == (100 if revoked_role == "author" else 125)


@in_loop
async def test_fallback_does_not_repeat_the_same_artifact_under_another_route():
    from routing.routing_support import POLICY

    from dsi_intelligence.routing.router import create_router

    duplicate = {**next(r for r in POLICY["routes"] if r["id"] == "local.code"), "id": "local.code-alias"}
    policy = {**POLICY, "routes": [*POLICY["routes"], duplicate]}
    router = create_router(policy=policy, registry=[SMALL, OTHER], tools=[])
    f = setup([SMALL, OTHER], {Q27: {"status": "failed", "tokens": 100}})
    r = await f.go(router=router)
    assert f.calls == [f"model:{Q27}", f"model:{OTHER['model_id']}"]
    assert r["outcome"] == "answered"


@in_loop
async def test_cancellation_before_the_scheduled_callback_never_charges_a_model_attempt():
    import asyncio

    from routing.routing_support import POLICY

    from dsi_intelligence.core.cancel import CancelToken
    from dsi_intelligence.routing.router import create_router

    token = CancelToken()
    router = create_router(policy=POLICY, registry=[SMALL], tools=[])
    choose = router.choose

    def before_callback(*args, **kwargs):
        asyncio.get_running_loop().call_soon(token.cancel)
        return choose(*args, **kwargs)

    router.choose = before_callback
    f = setup([SMALL])
    r = await f.go(router=router, signal=token)
    assert f.calls == []
    assert (r["outcome"], r["reason"], r["used"]["tokens"]) == ("abstained", "cancelled", 0)
