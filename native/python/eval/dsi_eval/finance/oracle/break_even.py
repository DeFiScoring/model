"""The cascade of the risk laboratory (#24) for one asset, where liquidators do not sell at a loss.

This one was NOT written blind. The rules come from `src/domain/risk/README.md` and the header comment of the old
`cascade.mjs`, after `cascade.py` had been written, hashed and compared. It is weaker evidence than the rest of the
oracle. It exists because the engine of #112 ports these rules, and the textbook rules of `cascade.py` differ:

- The shock and the lost depth change the bids too.
- A liquidator takes only what sells at oracle / (1 + bonus) or better. Collateral that no such bid takes stays.
- The position with the worst health goes first; a tie goes to the first position of the list.
- A repayment below `min_repay` becomes the whole debt.
- A round that repays nothing and moves no price ends the cascade.

The method is another one than there: the depth above the limit is a budget of units that is shared out, and the
bids are used up once for the whole round.

`shortfall` is a range since pull request 106. Its rule is in `shortfall.py`. It is null when the cascade did not settle.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from .cascade import sell
from .measures import amount, share
from .rounding import Refused, show, small
from .shortfall import Account, shortfall

ZERO = Fraction(0)


def _above_zero(value: Any, name: str) -> Fraction:
    out = amount(value, name)
    if out == 0:
        raise Refused(f"invalid_{name}")
    return out


def _round(accounts: list[Account], price: Fraction, depth: Fraction, q: Mapping[str, Fraction]) -> Fraction:
    """Shares the depth out and returns the units sold."""
    per_unit, start = price / (1 + q["bonus"]), depth
    unsafe = [a for a in accounts if a.debt > 0 and a.adjusted(price) < a.debt]
    if per_unit > 0:
        for a in sorted(unsafe, key=lambda x: x.adjusted(price) / x.debt):  # sorted() keeps the order of a tie
            part = a.debt * q["close_factor"]
            wanted = (a.debt if part < q["min_repay"] else part) / per_unit
            taken = min(a.units, wanted, depth)
            depth, a.units, a.debt = depth - taken, a.units - taken, a.debt - taken * per_unit
    return start - depth


def cascade(q: Mapping[str, Any]) -> dict[str, Any]:
    price, keep, thin = _above_zero(q["price"], "price"), 1 - share(q["shock"], "shock"), 1 - share(q["depth_lost"], "depth_lost")
    if q["oracle"] not in ("live", "frozen"):
        raise Refused("invalid_oracle")
    rules = {"bonus": amount(q["bonus"], "bonus"), "min_repay": _above_zero(q["min_repay"], "min_repay"), "close_factor": share(q["close_factor"], "close_factor")}
    if rules["close_factor"] == 0:
        raise Refused("invalid_close_factor")
    accounts = [Account(amount(a["units"], "units"), amount(a["debt"], "debt"), share(a["threshold"], "threshold")) for a in q["positions"]]
    book = [[amount(p, "price") * keep, amount(size, "size") * thin] for p, size in q["bids"]]
    bids = sorted((b for b in book if b[0] > 0 and b[1] > 0), key=lambda b: -b[0])
    market, live = price * keep, q["oracle"] == "live"
    seen, debt, sold, settled = market if live else price, sum((a.debt for a in accounts), ZERO), ZERO, False
    for _ in range(small(q["max_rounds"], 1, 10_000, "max_rounds")):
        limit = seen / (1 + rules["bonus"])
        now = _round(accounts, seen, sum((size for p, size in bids if p >= limit), ZERO), rules)
        sell(bids, now)
        sold += now
        moved = sold > 0 and bool(bids) and bids[0][0] < market
        if moved:
            market = bids[0][0]
            seen = market if live else seen
        if now == 0 and not moved:
            settled = True
            break
    left = sum((a.debt for a in accounts), ZERO)
    stuck = [a for a in accounts if a.debt > 0 and a.adjusted(seen) < a.debt]
    depth_left = sum((size for _, size in bids), ZERO)
    proceeds, _ = sell([list(b) for b in bids], sum((a.units for a in stuck), ZERO))
    return {
        "state": "settled" if settled else "not_converged",
        "units_sold": show(sold),
        "debt_repaid": show(debt - left),
        "debt_left": show(left),
        "oracle_price": show(seen),
        "depth_left": show(depth_left),
        "joint_sale_shortfall": show(max(ZERO, sum((a.debt for a in stuck), ZERO) - proceeds)),
        "shortfall": shortfall(accounts, bids, seen, market) if settled else None,
    }
