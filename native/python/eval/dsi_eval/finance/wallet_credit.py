"""Independent exact calculation of the published wallet-credit model, version 2026.11.

Written from its behaviour as the evidence notes of issue #25 describe it. It exists only to check the authoritative
implementation and is never a source of scores. A fact that was not observed is None, never a default.

facts = {
  "lending": None or {"lowest_health_factor": decimal or None, "has_debt": bool},
  "portfolio": None or {"total_usd", "top_position_usd": decimal or None, "active_chains", "tokens"},  tokens found, priced or not
  "liquidity": None or {"positions", "chains", "value_usd": decimal or None},
  "votes": None or integer,
  "age": None or {"days": integer or None, "remembered": bool},  days None: the chains answered, no transaction
}
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from ..core.exact import exact, round_to, text

MODEL = "wallet-credit@2026.11"
WEIGHTS = {"loan_reliability": 35, "portfolio_health": 25, "liquidity_provision": 15, "governance": 10, "account_age": 15}
NEUTRAL = 50
Facts = Mapping[str, Any]
Table = Sequence[tuple[Any, int]]


def _first(holds: Callable[[Any, Any], bool]) -> Callable[[Any, Table, int], int]:
    return lambda v, table, last: next((points for limit, points in table if holds(exact(v), exact(limit))), last)


_below, _above, _from = _first(operator.lt), _first(operator.gt), _first(operator.ge)


def _loans(lending: Facts | None) -> int | None:
    if lending is None:
        return None
    if lending["lowest_health_factor"] is None:
        return 50 if lending["has_debt"] else 80
    return _below(lending["lowest_health_factor"], [("1", 0), ("1.25", 20), ("1.5", 40), ("2", 65), ("3", 85)], 95)


def _portfolio(p: Facts) -> tuple[int, bool]:
    """Points, and whether the penalty for one large position applies."""
    whole, chains = exact(p["total_usd"]), p["active_chains"]
    share = Fraction(1) if p["top_position_usd"] is None else exact(p["top_position_usd"]) / whole
    spread = _above(share, [("0.95", 20), ("0.8", 45), ("0.6", 65), ("0.4", 80)], 95)
    size = _below(whole, [(50, 10), (250, 35), (1000, 60), (10000, 80)], 95)
    points = round_to(Fraction(spread + size, 2) + (10 if chains >= 3 else 5 if chains >= 2 else 0))
    # This version compares the share after rounding it to three decimals.
    return min(100, points), Fraction(round_to(share * 1000), 1000) > exact("0.8")


def _liquidity(q: Facts | None) -> int | None:
    if q is None:
        return None
    if q["value_usd"] is None:
        points = _from(q["positions"], [(20, 95), (5, 80), (2, 65)], 50)
    else:
        points = _from(q["value_usd"], [(250000, 95), (50000, 85), (10000, 75), (1000, 65), (100, 55)], 50)
    return min(100, points + (5 if q["chains"] >= 2 else 0))


def _age(age: Facts | None) -> int | None:
    if age is None:
        return None
    return 20 if age["days"] is None else _below(age["days"], [(30, 25), (180, 50), (365, 70), (1095, 85)], 100)


def _used(facts: Facts, priced: bool) -> bool:
    """Tokens without a price still show that the wallet is used."""
    portfolio, age = facts["portfolio"], facts["age"]
    found = portfolio is not None and portfolio["tokens"] > 0
    return priced or found or facts["lending"] is not None or facts["liquidity"] is not None or (facts["votes"] or 0) > 0 or (age is not None and age["days"] is not None)


def reference_score(facts: Facts) -> dict[str, Any]:
    lending, portfolio, votes, age = facts["lending"], facts["portfolio"], facts["votes"], facts["age"]
    # A portfolio without any priced value is not observed.
    priced = portfolio is not None and exact(portfolio["total_usd"]) > 0
    health, concentrated = _portfolio(portfolio) if priced else (None, False)
    pillars = {
        "loan_reliability": _loans(lending),
        "portfolio_health": health,
        "liquidity_provision": _liquidity(facts["liquidity"]),
        "governance": None if votes is None else _below(votes, [(1, 30), (5, 55), (25, 75), (100, 90)], 100),
        "account_age": _age(age),
    }
    observed = [k for k in WEIGHTS if pillars[k] is not None]
    coverage = text(Fraction(sum(WEIGHTS[k] for k in observed), 100))
    live = any(k != "account_age" for k in observed) or (age is not None and not age["remembered"])
    if not live or not _used(facts, priced):
        return {"model": MODEL, "state": "unscored", "score": None, "grade": None, "coverage": coverage, "pillars": pillars, "adjustments": []}
    weighted = sum(w * (NEUTRAL if (v := pillars[k]) is None else v) for k, w in WEIGHTS.items())  # hundredths of a point
    score = round_to(Fraction(3_000_000 + weighted * 550, 10_000))
    lowest = None if lending is None or lending["lowest_health_factor"] is None else exact(lending["lowest_health_factor"])
    chains = portfolio["active_chains"] if priced and portfolio is not None else 0
    rules = [
        ("aave_safe_lender", 50, lowest is not None and lowest > 2),
        ("multichain_user", 30, chains >= 3),
        ("liquidation_risk", -150, lowest is not None and lowest < 1),
        ("over_concentrated", -50, concentrated),
    ]
    score = min(850, max(300, score + sum(points for _, points, on in rules if on)))
    grade = "excellent" if score >= 720 else "good" if score >= 660 else "fair" if score >= 580 else "poor"
    return {"model": MODEL, "state": "scored", "score": str(score), "grade": grade, "coverage": coverage, "pillars": pillars, "adjustments": [name for name, _, on in rules if on]}
