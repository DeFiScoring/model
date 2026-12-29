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
