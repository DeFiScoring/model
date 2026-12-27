"""A liquidation cascade against an order book with a known depth.

There is no protocol document for this one. The rules are a textbook definition, and this docstring is their
only source:

1. The price falls by the shock. With `oracle: "frozen"` the lending protocol keeps the price from before.
2. In one round, every position with units * price * threshold < debt is liquidated at the oracle price. The
   liquidator repays the close factor of the debt, or what the collateral pays for after the bonus if this is
   less, and takes repaid * (1 + bonus) / price units.
3. All units of the round are sold into the bids, best bid first. A bid is used up before the next one.
4. The market price is then the best bid that is left. The oracle follows it down, and never up.
5. It ends when nothing can be liquidated. When the bids are not enough, or none is left to give a price that the
   oracle has to follow, the answer is `book_exhausted` with the units that found no buyer: no price is made up
   for them, and the rest of the cascade is unknown. After the largest number of rounds the answer is
   `not_converged`.

This is a scenario. It is not a forecast, and no number here is a probability.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .measures import amount, share
from .rounding import Refused, show, small


@dataclass
class _Position:
    units: Fraction
    debt: Fraction
    threshold: Fraction
    bonus: Fraction
    close_factor: Fraction

    def unsafe(self, price: Fraction) -> bool:
        return self.debt > 0 and self.units * price * self.threshold < self.debt

    def liquidate(self, price: Fraction) -> tuple[Fraction, Fraction]:
        """Units taken and debt repaid."""
        repaid = min(self.debt * self.close_factor, self.units * price / (1 + self.bonus))
        taken = repaid * (1 + self.bonus) / price
        self.units -= taken
        self.debt -= repaid
        return taken, repaid


def _position(row: Mapping[str, Any]) -> _Position:
    close_factor = share(row["close_factor"], "close_factor")
    if close_factor == 0:
        raise Refused("invalid_close_factor")
    return _Position(amount(row["units"], "units"), amount(row["debt"], "debt"), share(row["threshold"], "threshold"), share(row["bonus"], "bonus"), close_factor)


def _bids(rows: Any) -> list[list[Fraction]]:
    bids = [[amount(price, "price"), amount(size, "size")] for price, size in rows]
    if any(price == 0 for price, _ in bids):
        raise Refused("invalid_price")
    return sorted((b for b in bids if b[1] > 0), key=lambda b: -b[0])


def sell(bids: list[list[Fraction]], units: Fraction) -> tuple[Fraction, Fraction]:
    """Proceeds, and units that found no buyer. It uses up the bids that it is given."""
    proceeds = Fraction(0)
    while units > 0 and bids:
        price, size = bids[0]
        sold = min(units, size)
        proceeds, units = proceeds + sold * price, units - sold
        bids[0][1] = size - sold
        if bids[0][1] == 0:
            bids.pop(0)
    return proceeds, units


def cascade(q: Mapping[str, Any]) -> dict[str, Any]:
    price, shock = amount(q["price"], "price"), share(q["shock"], "shock")
    if q["oracle"] not in ("market", "frozen"):
        raise Refused("invalid_oracle")
    follows, limit = q["oracle"] == "market", small(q["max_rounds"], 1, 10_000, "max_rounds")
    positions, bids = [_position(row) for row in q["positions"]], _bids(q["bids"])
    seen = price * (1 - shock) if follows else price
    status, rounds, taken, repaid, proceeds, unsold = "settled", 0, Fraction(0), Fraction(0), Fraction(0), Fraction(0)
    while unsafe := [p for p in positions if p.unsafe(seen) and p.units * seen > 0]:
        if rounds == limit:
            status = "not_converged"
            break
        rounds += 1
        done = [p.liquidate(seen) for p in unsafe]
        now = sum((t for t, _ in done), Fraction(0))
        taken, repaid = taken + now, repaid + sum((r for _, r in done), Fraction(0))
        got, unsold = sell(bids, now)
        proceeds += got
        if unsold > 0 or (follows and not bids):
            status = "book_exhausted"
            break
        if follows:
            seen = min(seen, bids[0][0])
    known = status == "settled"
    return {
        "status": status,
        "rounds": rounds,
        "units_sold": show(taken - unsold),
        "units_unsold": show(unsold),
        "debt_repaid": show(repaid),
        "proceeds": show(proceeds),
        "debt_left": show(sum((p.debt for p in positions), Fraction(0))),
        "debt_without_collateral": show(sum((p.debt for p in positions if p.units * seen == 0), Fraction(0))) if known else None,
        "last_price": show(seen) if status != "book_exhausted" else None,
    }
