"""Morpho Blue positions, interest, liquidation and the price of its Chainlink oracle.

Where the formulas come from: the Morpho Blue white paper and the documentation pages "Interest rate",
"Liquidation" and "Oracles". Shares use 10**6 virtual shares and one virtual asset. What a borrower owes rounds
up, and what the collateral allows rounds down. The liquidation incentive is min(1.15, 1 / (1 - 0.3 (1 - LLTV))).
Interest compounds with three terms of the Taylor series. `test/domain/lending/markets_reference.py` states the
same rules, but gives `limit - debt` as the capacity. Here `headroom` is that number and `borrowable` is the
largest loan that the health check after the loan accepts, with the new shares rounded up.

Corrected after the first comparison: a call without an amount is `inconsistent_input` before the health of the
position is looked at, and a loan so large that the check would not fit in uint256 is not accepted (it made the
whole answer unknown). An LLTV of zero stays allowed: idle markets use it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from ...core.exact import floor
from .rounding import INT256, WAD, Refused, Unknown, down, positive, show, small, u256, up, whole

ORACLE_SCALE = 10**36
VIRTUAL_SHARES = 10**6
MAX_INCENTIVE = 115 * 10**16
CURSOR = 3 * 10**17
MAX_LOAN = 2**128 - 1


@dataclass(frozen=True)
class Totals:
    assets: int
    shares: int

    def owed(self, shares: int) -> int:
        return up(shares, self.assets + 1, self.shares + VIRTUAL_SHARES)

    def shares_up(self, assets: int) -> int:
        return up(assets, self.shares + VIRTUAL_SHARES, self.assets + 1)


def accrued(assets: int, rate: int, seconds: int) -> int:
    x = u256(rate * seconds)
    second = down(x, x, 2 * WAD)
    third = down(second, x, 3 * WAD)
    return assets + down(assets, x + second + third, WAD)


def incentive(lltv: int) -> int:
    return min(MAX_INCENTIVE, down(WAD, WAD, WAD - down(CURSOR, WAD - lltv, WAD)))


@dataclass(frozen=True)
class _State:
    totals: Totals
    shares: int
    collateral: int
    price: int
    lltv: int

    def limit(self) -> int:
        return down(down(self.collateral, self.price, ORACLE_SCALE), self.lltv, WAD)


def _state(q: Mapping[str, Any]) -> _State:
    seconds = small(q["seconds"], 0, 10**10, "seconds")
    totals = Totals(accrued(whole(q["borrow_assets"]), whole(q["rate"]), seconds), whole(q["borrow_shares"]))
    shares, lltv = whole(q["shares"]), whole(q["lltv"])
    if shares > totals.shares:
        raise Refused("position_exceeds_market")
    if lltv >= WAD:
        raise Refused("invalid_lltv")  # governance can only enable an LLTV below one
    return _State(totals, shares, whole(q["collateral"]), whole(q["price"], "price"), lltv)


def _borrowable(s: _State, limit: int) -> int:
    """Bisection. The debt after a loan never falls when the loan grows, because the position holds at most all shares."""

    def accepted(loan: int) -> bool:
        try:
            new = s.totals.shares_up(loan)
            return Totals(s.totals.assets + loan, s.totals.shares + new).owed(s.shares + new) <= limit
        except Unknown:
            return False

    if limit == 0 or not accepted(1):
        return 0
    low, high = 1, 2
    while high <= MAX_LOAN and accepted(high):
        low, high = high, high * 2
    high = min(high, MAX_LOAN + 1)
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if accepted(middle) else (low, middle)
    return low


def position(q: Mapping[str, Any]) -> dict[str, Any]:
    s = _state(q)
    debt, limit = s.totals.owed(s.shares), s.limit()
    return {
        "borrow_assets": show(s.totals.assets),
        "debt": show(debt),
        "limit": show(limit),
        "liquidatable": s.shares > 0 and limit < debt,
        "headroom": show(max(0, limit - debt)),
        "borrowable": show(_borrowable(s, limit)),
        "first_safe_price": show(_first_safe_price(s, debt)),
    }


def _first_safe_price(s: _State, debt: int) -> int | None:
    """The smallest oracle price at which the position is healthy. None when no price is enough."""
    if debt == 0:
        return 0
    if s.collateral == 0 or s.lltv == 0:
        return None
    return up(up(debt, WAD, s.lltv), ORACLE_SCALE, s.collateral)


def liquidate(q: Mapping[str, Any]) -> dict[str, Any]:
    """One call that names the collateral to seize. When nothing of it is left, the lenders take the rest as a loss."""
    s, seized = _state(q), whole(q["seized"])
    if seized == 0:
        return {"outcome": "inconsistent_input"}
    if s.limit() >= s.totals.owed(s.shares):
        return {"outcome": "healthy"}
    if seized > s.collateral:
        return {"outcome": "exceeds_collateral"}
    paid_shares = s.totals.shares_up(up(up(seized, s.price, ORACLE_SCALE), WAD, incentive(s.lltv)))
    if paid_shares > s.shares:
        return {"outcome": "exceeds_debt"}
    repaid = s.totals.owed(paid_shares)
    after = Totals(max(0, s.totals.assets - repaid), s.totals.shares - paid_shares)
    left, lost = s.shares - paid_shares, 0
    if seized == s.collateral:
        lost, left = min(after.assets, after.owed(left)), 0
    return {
        "outcome": "liquidated",
        "incentive": show(incentive(s.lltv)),
        "repaid_shares": show(paid_shares),
        "repaid_assets": show(repaid),
        "collateral_left": show(s.collateral - seized),
        "shares_left": show(left),
        "bad_debt_assets": show(lost),
    }


def oracle_price(q: Mapping[str, Any]) -> dict[str, Any]:
    """Price of the base token in the quote token, scaled by 10**(36 + quote decimals - base decimals)."""

    # A feed returns an int256. The contract reads anything above its largest value as negative and reverts.
    for feed in (*q["base"]["feeds"], *q["quote"]["feeds"]):
        if whole(feed["answer"], "price") > INT256 and feed.get("status", "observed") == "observed":
            raise Refused("invalid_price")

    def side(name: str) -> tuple[int, int, int, int]:
        # The order is the one of price(): assets * feed 1 * feed 2, where every step has to fit.
        s, feed_decimals = q[name], 0
        product = whole(s["assets"])
        for feed in s["feeds"]:
            answer = whole(feed["answer"], "price")
            if feed.get("status", "observed") != "observed":
                raise Unknown("price_not_observed")
            product, feed_decimals = u256(product * answer), feed_decimals + small(feed["decimals"], 0, 36, "decimals")
        return product, positive(whole(s["sample"])), small(s["decimals"], 0, 36, "decimals"), feed_decimals

    top, base_sample, base_decimals, base_feeds = side("base")
    bottom, quote_sample, quote_decimals, quote_feeds = side("quote")
    power = 36 + quote_decimals + quote_feeds - base_decimals - base_feeds
    if power < 0:
        raise Unknown("scale_below_one")
    if bottom == 0:
        raise Unknown("division_by_zero")
    scale = down(u256(10**power), quote_sample, base_sample)
    exact = Fraction(top, base_sample) * quote_sample / bottom * 10**power
    # The contract multiplies with 512 bits here, so only the result has to fit.
    return {"price": show(u256(floor(Fraction(scale * top, bottom)))), "exact_price": show(exact)}
