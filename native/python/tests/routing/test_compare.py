from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from inference.inference_support import code_of, in_loop
from routing.routing_support import POLICY

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.routing.compare import compare_arms, recommend, rollback_reason, run_solo, run_team, sign_test

BUDGET = {"tokens": 100, "wall_ms": 1000}
ARMS = ("solo", "team")


def row(arm: str, i: int, accepted: bool, **o: Any) -> dict[str, Any]:
    return {
        "arm": arm, "case_id": f"c{i}", "split": "development", "evidence": "measured", "accepted": accepted, "reviewer_independent": True, "budget": BUDGET,
        "tokens": 90, "wall_ms": 900, "energy_wh": 1, "review_minutes": 5, "peak_bytes": 10, **o,
    }


def pairs(n: int, a: Callable[[int], bool], b: Callable[[int], bool], **o: Any) -> list[dict[str, Any]]:
    return [r for i in range(n) for r in (row("solo", i, a(i), **o), row("team", i, b(i), **o))]


def half(i: int) -> bool:
    return i < 20


def most(i: int) -> bool:
    return i < 32


def test_the_comparison_is_paired_equally_budgeted_and_limited_to_development_cases() -> None:
    rows = pairs(40, half, most)
    c = compare_arms(rows, ARMS, expected_cases=40)
    assert (c["solo"]["accepted"], c["team"]["accepted"], c["only"], c["acceptance_difference"]) == (20, 32, {"solo": 0, "team": 12}, 0.3)
    assert abs(c["p_value"] - 2 * 0.5**12) < 1e-12
    assert c["solo"]["tokens_per_accepted"] == 180
    for bad, code, n in (
        (rows[1:], "cases_missing", 40), (rows, "cases_missing", 41), ([*rows, rows[0]], "duplicate_row", 40),
        ([{**rows[0], "split": "holdout"}, *rows[1:]], "only_development_cases", 40), ([{**rows[0], "arm": "x"}, *rows[1:]], "unknown_arm", 40),
        ([{**rows[0], "budget": {"tokens": 200, "wall_ms": 1000}}, *rows[1:]], "budgets_differ", 40),
    ):
        with pytest.raises(DsiError) as e:
            compare_arms(bad, ARMS, expected_cases=n)
        assert e.value.code == code
    over = compare_arms([{**rows[0], "tokens": 101}, {**rows[2], "reviewer_independent": False}, rows[1], rows[3], *rows[4:]], ARMS, expected_cases=40)
    assert over["solo"]["accepted"] == 18, "over budget or self-reviewed work is not accepted"
    unknown = compare_arms([{**rows[0], "tokens": None}, *rows[1:]], ARMS, expected_cases=40)["solo"]
    assert (unknown["accepted"], unknown["tokens_per_accepted"]) == (19, None), "an unknown count is not within a budget"
    nobody = compare_arms(pairs(5, lambda _: False, lambda _: True), ARMS, expected_cases=5)
    assert nobody["solo"]["tokens_per_accepted"] is None
    assert [sign_test(0, 0), sign_test(1, 1), sign_test(0, 5)] == [1, 1, 0.0625]


def test_a_recommendation_needs_measured_evidence_a_clear_gain_and_no_extra_review_load() -> None:
    def rec(rows: list[dict[str, Any]], n: int = 40) -> dict[str, Any]:
        return recommend(compare_arms(rows, ARMS, expected_cases=n), policy=POLICY, challenger_arm="team", version=1)

    good = rec(pairs(40, half, most))
    assert (good["action"], good["reasons"], good["needs"]) == ("propose_change", [], "human_approval")
    assert rec(pairs(40, half, most, evidence="synthetic"))["reasons"] == ["evidence_is_synthetic"]
    assert "too_few_cases" in rec(pairs(5, lambda _: False, lambda _: True), 5)["reasons"]
    assert "no_clear_gain" in rec(pairs(40, lambda _: True, lambda _: True))["reasons"]
    slower = [{**r, "review_minutes": 15} if r["arm"] == "team" else r for r in pairs(40, half, most)]
    assert "more_review_per_accepted_task" in rec(slower)["reasons"]
    assert "review_load_unknown" in rec(pairs(40, half, most, review_minutes=None))["reasons"]
    assert rollback_reason(good, accepted=7, total=20) == "acceptance_dropped"
    assert rollback_reason(good, accepted=9, total=20) is None
    assert rollback_reason(good, accepted=0, total=5) is None
    assert rollback_reason(good, accepted=5, total=5, events=["model_revoked"]) == "model_revoked"


@in_loop
async def test_reviewers_work_apart_share_the_solo_budget_and_their_contribution_is_traced() -> None:
    seen: list[Any] = []

    def worker(id: str, family: str, answer: Any) -> Any:
        async def run(**x: Any) -> dict[str, Any]:
            seen.append((x.get("answers"), x["budget"]["tokens"]))
            x["sources"].append("changed")
            return {"answer": answer(x) if callable(answer) else answer, "tokens": 10, "wall_ms": 5}

        return SimpleNamespace(id=id, family=family, run=run)

    sources = ["s"]
    base = {"question": "q", "sources": sources, "budget": {"tokens": 90, "wall_ms": 30}}
    judge = worker("adj", "a", lambda x: x["answers"][1])
    team = await run_team(**base, reviewers=[worker("r1", "a", "x"), worker("r2", "b", "y")], adjudicator=judge)
    assert (team["answer"], team["tokens"], team["attribution"]) == ("y", 30, {"reviewers_agreed": False, "final_from": "r2"})
    assert seen == [(None, 30), (None, 30), (["x", "y"], 30)]
    assert sources == ["s"]
    same = [worker("r1", "a", 1), worker("r2", "a", 1)]
    assert await code_of(run_team(**base, reviewers=same, adjudicator=judge)) == "reviewers_not_independent"
    twice = [worker("r1", "a", 1), worker("r1", "b", 1)]
    assert await code_of(run_team(**base, reviewers=twice, adjudicator=judge)) == "three_workers_required"
    assert (await run_solo(**base, worker=worker("s", "a", "z")))["answer"] == "z"
