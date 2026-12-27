"""Paired comparison of two ways of working on the same development cases."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from ..inference.ports import value_of
from ..telemetry.economics import finite, percentile, whole

Row = dict[str, Any]


def sign_test(b: int, c: int) -> float:
    """Exact two-sided sign test on the cases where the arms disagree."""
    n = b + c
    if not n:
        return 1
    term, tail = 0.5**n, 0.0
    for k in range(min(b, c) + 1):
        tail += term
        term = (term * (n - k)) / (k + 1)
    return whole(min(1.0, 2 * tail))


def _total(rows: Sequence[Row], name: str) -> Any:
    """None when one value is unknown."""
    values = [r.get(name) for r in rows]
    return whole(sum(values)) if all(map(finite, values)) else None


def _good(r: Row) -> bool:
    """A failed or over-budget run counts as not accepted."""
    within = all(finite(r.get(k)) and finite(r["budget"].get(k)) and r[k] <= r["budget"][k] for k in ("tokens", "wall_ms"))
    return r.get("accepted") is True and r.get("reviewer_independent") is True and within


def _arm(rows: Sequence[Row]) -> dict[str, Any]:
    accepted = sum(map(_good, rows))

    def per(name: str) -> Any:
        t = _total(rows, name)
        return None if t is None or not accepted else whole(t / accepted)

    walls, peaks = [r.get("wall_ms") for r in rows], [r.get("peak_bytes") for r in rows]
    return {
        "accepted": accepted, "tokens_per_accepted": per("tokens"), "wall_ms_per_accepted": per("wall_ms"), "energy_wh_per_accepted": per("energy_wh"),
        "review_minutes_per_accepted": per("review_minutes"), "wall_ms_p50": percentile(walls, 50), "wall_ms_p95": percentile(walls, 95),
        "peak_bytes": max(peaks) if all(map(finite, peaks)) else None,
    }


def _paired(rows: Sequence[Row], arms: Sequence[str], expected_cases: int) -> list[dict[str, Row]]:
    if any(r.get("split") != "development" for r in rows):
        fail("refused", "only_development_cases")
    if any(r.get("arm") not in arms for r in rows):
        fail("usage", "unknown_arm")
    by_case: dict[Any, dict[str, Row]] = {}
    for r in rows:
        case = by_case.setdefault(r["case_id"], {})
        if r["arm"] in case:
            fail("usage", "duplicate_row")
        case[r["arm"]] = r
    cases = list(by_case.values())
    if len(cases) != expected_cases or any(len(c) != 2 for c in cases):
        fail("refused", "cases_missing")
    if any(digest(c[arms[0]]["budget"]) != digest(c[arms[1]]["budget"]) for c in cases):
        fail("refused", "budgets_differ")
    return cases


def compare_arms(rows: Sequence[Row], arms: Sequence[str], *, expected_cases: int) -> dict[str, Any]:
    """rows: [{arm, case_id, split, evidence, accepted, reviewer_independent, budget: {tokens, wall_ms}, tokens, wall_ms, energy_wh,
    review_minutes, peak_bytes}]

    Every case needs one row in each arm under the same budget.
    """
    a, b = arms
    cases = _paired(rows, (a, b), expected_cases)
    only: Callable[[str, str], int] = lambda x, y: sum(1 for c in cases if _good(c[x]) and not _good(c[y]))
    only_a, only_b = only(a, b), only(b, a)
    return {
        "schema": "dsi.route-comparison.v1", "arms": [a, b], "cases": len(cases),
        "evidence": "measured" if all(r.get("evidence") == "measured" for r in rows) else "synthetic",
        a: _arm([c[a] for c in cases]), b: _arm([c[b] for c in cases]), "only": {a: only_a, b: only_b},
        "acceptance_difference": whole((only_b - only_a) / len(cases)), "p_value": sign_test(only_a, only_b),
    }


async def run_team(*, question: Any, sources: Any, reviewers: Sequence[Any], adjudicator: Any, budget: dict[str, int]) -> dict[str, Any]:
    """Two reviewers work apart from the same sources and an adjudicator sees both answers.

    All three share the budget that the solo worker gets. A worker has id, family and
    run(question=, sources=, budget=, answers=) -> {answer, tokens, wall_ms}. Only the adjudicator gets answers.
    """
    if len(reviewers) != 2 or len({w.id for w in (*reviewers, adjudicator)}) != 3:
        fail("usage", "three_workers_required")
    if reviewers[0].family == reviewers[1].family:
        fail("refused", "reviewers_not_independent")
    part = {k: budget[k] // 3 for k in ("tokens", "wall_ms")}

    async def work(w: Any, **more: Any) -> dict[str, Any]:
        return await value_of(w.run(question=question, sources=deepcopy(sources), budget=dict(part), **more))

    both = [asyncio.ensure_future(work(w)) for w in reviewers]
    try:
        x, y = await asyncio.gather(*both)
    finally:
        for task in both:
            task.cancel()
    z = await work(adjudicator, answers=[x["answer"], y["answer"]])
    # Which step produced the final answer, so a gain can be traced to it.
    dx, dy, dz = (digest(r["answer"]) for r in (x, y, z))
    final = "both" if dz == dx == dy else reviewers[0].id if dz == dx else reviewers[1].id if dz == dy else "adjudicator"
    return {
        "answer": z["answer"], "tokens": _total([x, y, z], "tokens"), "wall_ms": _total([x, y, z], "wall_ms"),
        "attribution": {"reviewers_agreed": dx == dy, "final_from": final},
    }


async def run_solo(*, question: Any, sources: Any, worker: Any, budget: dict[str, int]) -> dict[str, Any]:
    r = await value_of(worker.run(question=question, sources=deepcopy(sources), budget=budget))
    return {"answer": r["answer"], "tokens": r.get("tokens"), "wall_ms": r.get("wall_ms")}


ADOPTION = {"min_cases": 30, "max_p": 0.05, "min_gain": 0.05, "max_review_ratio": 1}


def recommend(
    comparison: dict[str, Any], *, policy: dict[str, Any], challenger_arm: str, version: int, rules: dict[str, float] = ADOPTION
) -> dict[str, Any]:
    """A versioned proposal for a person to decide. It changes no policy."""
    base = next(x for x in comparison["arms"] if x != challenger_arm)
    a, b, reasons = comparison[base], comparison[challenger_arm], []
    gain = comparison["acceptance_difference"] * (1 if comparison["arms"][1] == challenger_arm else -1)
    if comparison["evidence"] != "measured":
        reasons.append("evidence_is_synthetic")
    if comparison["cases"] < rules["min_cases"]:
        reasons.append("too_few_cases")
    if not (gain >= rules["min_gain"] and comparison["p_value"] <= rules["max_p"]):
        reasons.append("no_clear_gain")
    before, after = a["review_minutes_per_accepted"], b["review_minutes_per_accepted"]
    if before is None or after is None:
        reasons.append("review_load_unknown")
    elif after > before * rules["max_review_ratio"]:
        reasons.append("more_review_per_accepted_task")
    return {
        "schema": "dsi.routing-recommendation.v1", "version": version, "policy_digest": digest(policy), "comparison_digest": digest(comparison),
        "action": "keep_current" if reasons else "propose_change", "reasons": reasons, "needs": "human_approval",
        "rollback": {
            "to_policy_digest": digest(policy), "baseline_acceptance": whole(a["accepted"] / comparison["cases"]), "window": 20, "max_drop": 0.1,
            "also_when": ["model_digest_changed", "model_revoked", "budget_breach"],
        },
    }


def rollback_reason(recommendation: dict[str, Any], *, accepted: int, total: int, events: Sequence[str] = ()) -> str | None:
    """Why to go back, or None. A short window alone never decides."""
    r = recommendation["rollback"]
    event = next((e for e in r["also_when"] if e in events), None)
    if event:
        return event
    return "acceptance_dropped" if total >= r["window"] and accepted / total < r["baseline_acceptance"] - r["max_drop"] else None
