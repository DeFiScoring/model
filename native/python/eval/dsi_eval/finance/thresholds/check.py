"""Checks a product's own functions against `reference.py`.

The product is passed in, so the same checks run on any revision, and on broken copies in the tests. Its inputs hold
doubles on purpose: that is what the product reads, and where its ties go wrong. Every expectation is a whole number.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from itertools import product as every
from typing import Any, Protocol

from ...core.prng import Rng
from .reference import PENALTY, WEIGHTS, base_score, portfolio_pillar, units_to_exceed

LIMITS = (40, 60, 80, 95)
Read = Mapping[str, Any]


class Product(Protocol):
    """What the website offers. A connector supplies an empty environment, a zero address and a network that refuses."""

    def pillar_portfolio_health(self, portfolio: Read) -> int: ...

    def coverage_of(self, pillars: Read) -> float: ...

    def compute_wallet_score(self, read: Read, *, model: str, now_ms: int) -> Read: ...


def portfolio(top: int, total: int, chains: int) -> dict[str, Any]:
    return {"success": True, "portfolioFiat": total / 100, "activeChains": chains, "totalTokens": 1, "chains": [{"tokens": [{"valueFiat": top / 100}]}]}


def _note(examples: list[Any], x: Any) -> None:
    if len(examples) < 5:
        examples.append(x)


def pillar_ties(p: Product, *, max_cents: int, step: int = 1) -> dict[str, Any]:
    """Every total up to `max_cents` at which a band limit can be hit exactly, and one cent on either side of it.

    A difference beside a limit would be a defect of another kind than one on it, so the two are counted apart.
    """
    out = {str(limit): {"ties": 0, "wrong_on_tie": 0, "beside": 0, "wrong_beside": 0} for limit in LIMITS}
    examples: list[Any] = []
    for limit, total in every(LIMITS, range(20 * step, max_cents + 1, 20 * step)):
        at, r = total // 20 * (limit // 5), out[str(limit)]  # every limit is a multiple of 5%
        for top in (at - 1, at, at + 1):
            wrong = p.pillar_portfolio_health(portfolio(top, total, 1)) != portfolio_pillar(top, total, 1)
            r["ties" if top == at else "beside"] += 1
            r["wrong_on_tie" if top == at else "wrong_beside"] += wrong
            if wrong and top == at:
                _note(examples, {"limit": limit, "top_cents": top, "total_cents": total})
    return {"max_cents": max_cents, "step": 20 * step, "limits": out, "examples": examples}


_HEALTH = {min(100, (s + z + 2 * b + 1) // 2) for s in (20, 45, 65, 80, 95) for z in (10, 35, 60, 80, 95) for b in (0, 5, 10)}
PILLAR_VALUES: dict[str, list[int]] = {
    "lr": [0, 20, 40, 50, 65, 80, 85, 95],
    "ph": sorted(_HEALTH | {50}),
    "lp": [50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100],
    "gv": [30, 50, 55, 75, 90, 100],
    "ag": [20, 25, 50, 70, 85, 100],
}


def base_scores(formula: Callable[..., int]) -> dict[str, Any]:
    """Every possible combination of pillar values, through the product's own arithmetic."""
    cases = wrong = 0
    examples: list[Any] = []
    for values in every(*PILLAR_VALUES.values()):
        cases += 1
        if formula(*values) != base_score(values):
            wrong += 1
            _note(examples, list(values))
    return {"cases": cases, "wrong": wrong, "examples": examples}


def coverages(p: Product) -> dict[str, int]:
    """All 32 combinations of observed pillars."""
    wrong = 0
    for mask in every((False, True), repeat=len(WEIGHTS)):
        on = [k for k, seen in zip(WEIGHTS, mask, strict=True) if seen]
        wrong += p.coverage_of({k: {"real": True} for k in on}) != sum(WEIGHTS[k] for k in on) / 100
    return {"cases": 32, "wrong": wrong}


def _shares_near_80(total: int) -> list[tuple[str, int]]:
    """The reference computes these in doubles and leaves out what is not a whole cent. The number of cases depends on that."""
    rows = [("at_80_00", total / 100 * 80), ("one_cent_above_80", total / 100 * 80 + 1)]
    rows += [(f"at_80_{x - 8000:02d}", total / 10_000 * x) for x in (8004, 8005, 8006)]
    return [(kind, int(top)) for kind, top in rows if top.is_integer()]


def scores_near_80(p: Product, model: str, *, totals: Sequence[int]) -> dict[str, Any]:
    """Shares around 80% for one model version, in the score that a user would see."""
    kinds: dict[str, dict[str, int]] = {}
    examples: list[Any] = []
    names = ("cases", "wrong_pillar", "wrong_penalty", "wrong_score", "max_points", "pillar_and_penalty_disagree")
    for total, (kind, top) in ((t, x) for t in totals for x in _shares_near_80(t)):
        r = p.compute_wallet_score({"portfolio": portfolio(top, total, 1), "defiByChain": []}, model=model, now_ms=0)
        value, fined = r["pillars"]["portfolio_health"]["value"], any(a["name"] == "over_concentrated" for a in r["adjustments"])
        penalty, pillar = PENALTY[model](top, total), portfolio_pillar(top, total, 1)
        want = base_score([50, pillar, 50, 50, 50]) - (50 if penalty else 0)
        k = kinds.setdefault(kind, dict.fromkeys(names, 0))
        k["cases"] += 1
        k["wrong_pillar"] += value != pillar
        k["wrong_penalty"] += fined != penalty
        # The two rules name one limit (80%). Taking a lower band without the penalty, or the reverse, is inconsistent.
        k["pillar_and_penalty_disagree"] += (value < portfolio_pillar(1, total, 1) - 15) != fined
        if r["score"] != want:
            k["wrong_score"] += 1
            k["max_points"] = max(k["max_points"], abs(r["score"] - want))
            _note(examples, {"kind": kind, "top_cents": top, "total_cents": total, "score": r["score"], "exact": want})
    return {"model": model, "undefined_tie": "at_80_05" if model == "2026.11" else None, "kinds": kinds, "examples": examples}


def threshold_counts(threshold_count: Callable[[list[float], float], int | None], *, seed: Any, n: int) -> dict[str, Any]:
    """Units needed to exceed 1/3 or 1/2: ties on purpose (equal weights), and random weights without a tie."""
    r, out = Rng(seed), {"equal_weights": Counter[str](cases=0, wrong=0), "random_weights": Counter[str](cases=0, wrong=0)}
    examples: list[Any] = []

    def test(kind: str, cents: list[int], num: int, den: int) -> None:
        want, got = units_to_exceed(cents, num, den), threshold_count([c / 100 for c in cents], num / den)
        out[kind]["cases"] += 1
        if got != want:
            out[kind]["wrong"] += 1
            _note(examples, {"units": len(cents), "weight": cents[0] / 100, "share": f"{num}/{den}", "product": got, "exact": want})

    for units, _, den in every(range(2, 61), range(40), (2, 3)):
        test("equal_weights", [r.int(1, 100_000)] * units, 1, den)
    for _ in range(n):
        test("random_weights", [r.int(1, 1_000_000) for _ in range(r.int(2, 40))], 1, r.pick([2, 3]))
    return {**{k: dict(v) for k, v in out.items()}, "examples": examples}
