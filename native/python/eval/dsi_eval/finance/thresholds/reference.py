"""Exact expectations for the threshold rules, in whole numbers only (cents and basis points).

Written from the rules that the product documents and not from `wallet_credit.py`: a second author and a second method.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

WEIGHTS = {"loan_reliability": 35, "portfolio_health": 25, "liquidity_provision": 15, "governance": 10, "account_age": 15}


def spread_band(top: int, total: int) -> int:
    """Points by largest share. A share exactly on a limit belongs to the lower band ("above 80%")."""
    return next((points for limit, points in ((9500, 20), (8000, 45), (6000, 65), (4000, 80)) if top * 10_000 > limit * total), 95)


def size_band(total: int) -> int:
    return next((points for limit, points in ((5_000, 10), (25_000, 35), (100_000, 60), (1_000_000, 80)) if total < limit), 95)


def portfolio_pillar(top: int, total: int, chains: int) -> int:
    twice = spread_band(top, total) + size_band(total) + 2 * (10 if chains >= 3 else 5 if chains >= 2 else 0)
    return min(100, (twice + 1) // 2)


# The concentration penalty of each model version.
#   2026.11 compares the share after rounding it to three decimals, so it starts at 80.05%.
#   2026.12 compares the exact share with 80%.
# How 2026.11 should round exactly 80.05% is not written down anywhere: see `undefined_tie`.
PENALTY: dict[str, Callable[[int, int], bool]] = {
    "2026.11": lambda top, total: top * 10_000 >= 8005 * total,
    "2026.12": lambda top, total: top * 10_000 > 8000 * total,
}


def base_score(pillars: Sequence[int]) -> int:
    """300 + 5.5 x the weighted mean of the five values, ties up."""
    weighted = sum(w * v for w, v in zip(WEIGHTS.values(), pillars, strict=True))
    return (200 * 300 + 11 * weighted + 100) // 200


def units_to_exceed(weights: Sequence[int], num: int, den: int) -> int | None:
    """The smallest k for which the k largest weights together exceed num/den of the total, or None."""
    whole, running = sum(weights), 0
    for i, w in enumerate(sorted(weights, reverse=True), 1):
        running += w
        if running * den > num * whole:
            return i
    return None
