"""The measurement does its work at both loads. Times are no part of a test, because they belong to a machine."""

from __future__ import annotations

from inference.measure import measure


def test_the_measurement_answers_fails_and_cancels_the_same_share_at_both_loads() -> None:
    m = measure(size=0.04)
    assert m["model"] is None, "no figure here is one of a model"
    assert [(r["backend"], r["requests"]) for r in m["rows"]] == [("script", 20), ("script", 40), ("server", 20), ("server", 40)]
    for r in m["rows"]:
        tenth = r["requests"] // 10
        assert (r["results"]["ok"], r["results"]["cancelled"]) == (8 * tenth, tenth) and sum(r["results"].values()) == r["requests"], r
        assert r["peak_mb"] > 0
