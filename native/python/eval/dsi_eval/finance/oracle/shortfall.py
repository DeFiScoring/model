"""How much of the debt a settled cascade leaves without backing: a range, with the exact worst case at its upper end.

The rule comes from a description in words by the coordinator of #125 and from `src/domain/risk/README.md` after
pull request 106. The code of that pull request and the Rust engine were not read. The bids that remain are given:

- Lower end: every unit is worth the best remaining bid. A borrower with units and no bid at all counts as covered,
  because nothing is known about the price.
- Worst case: whoever may have to sell sells everything into the remaining bids, one after the other, in the order
  that loses most. That is a borrower past the limit at the price of the feed or of the market, and one whose
  collateral would not repay the debt even if nobody else sold.
- `left_out` counts the other borrowers and their debt. Nothing is said about a sale by them.

What a borrower receives depends on the units that were sold before, and not on their order. So the worst loss of
every set of borrowers follows from the smaller sets, which is the same as trying every order. This is exact, and it
doubles with each seller: `MOST_SELLERS` is the limit. An engine may give a larger upper end, never a smaller one.

Sales that alternate in parts lose no more than the worst order: the loss is convex in what each borrower receives, and
the orders are the corners of everything that can be received.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .rounding import show

MOST_SELLERS = 12
ZERO = Fraction(0)
Bids = Sequence[Sequence[Fraction]]


@dataclass
class Account:
    units: Fraction
    debt: Fraction
    threshold: Fraction

    def adjusted(self, price: Fraction) -> Fraction:
        return self.units * price * self.threshold


def _proceeds(bids: Bids, units: Fraction) -> Fraction:
    """What the first units bring, best bid first. Units without a bid bring nothing."""
    total = ZERO
    for price, size in bids:
        part = min(units, size)
        total, units = total + part * price, units - part
    return total


def worst_order(bids: Bids, sellers: Sequence[Account]) -> Fraction:
    """The largest sum of what stays unpaid, over every order of the sellers."""
    units, worst = [ZERO] * (1 << len(sellers)), [ZERO] * (1 << len(sellers))
    raised = [ZERO] * len(units)
    for group in range(1, len(units)):
        lowest = (group & -group).bit_length() - 1
        units[group] = units[group & (group - 1)] + sellers[lowest].units
        raised[group] = _proceeds(bids, units[group])
        last = [(i, group ^ (1 << i)) for i in range(len(sellers)) if group >> i & 1]
        worst[group] = max(worst[before] + max(ZERO, sellers[i].debt - (raised[group] - raised[before])) for i, before in last)
    return worst[-1]


def shortfall(accounts: Sequence[Account], bids: Bids, feed: Fraction, market: Fraction) -> dict[str, Any]:
    def must_sell(a: Account) -> bool:
        return a.adjusted(feed) < a.debt or a.adjusted(market) < a.debt or _proceeds(bids, a.units) < a.debt

    borrowers = [a for a in accounts if a.debt > 0]
    best = bids[0][0] if bids else None
    lower = sum((max(ZERO, a.debt - a.units * best) if best is not None else a.debt if a.units == 0 else ZERO for a in borrowers), ZERO)
    forced, others = [a for a in borrowers if must_sell(a)], [a for a in borrowers if not must_sell(a)]
    sellers, bare = [a for a in forced if a.units > 0], sum((a.debt for a in forced if a.units == 0), ZERO)
    known = len(sellers) <= MOST_SELLERS
    return {
        "lower": show(lower),
        "worst_case": show(bare + worst_order(bids, sellers)) if known else None,
        **({} if known else {"unsupported": f"more_than_{MOST_SELLERS}_sellers"}),
        "left_out": {"accounts": len(others), "debt": show(sum((a.debt for a in others), ZERO))},
    }
