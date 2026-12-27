"""Compound III (Comet) borrow accounts.

Where the formulas come from: the Compound III documentation pages "Borrow", "Liquidation", "Interest rates"
and "Helper functions", with the rounding that the protocol documents: values and factors round down, and a new
borrow principal rounds up. `test/domain/lending/markets_reference.py` states the same rules. The capacity is
not searched here as it is there: it is solved from the three rounded steps.

Comet refuses a price that is not positive (`BadPrice`), so zero is unknown and not worthless. The contract
stops reading prices as soon as the account is safe; this oracle wants every price of an asset that is held.

Corrected after the first comparison: a market cannot be made with a borrow factor above the liquidation factor,
a factor above one, or an index below one, so these inputs are refused.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from ...core.exact import ceil
from .rounding import WAD, Refused, Unknown, down, positive, show, small, up, whole

INDEX = 10**15


def _price(value: Any) -> int:
    price = whole(value, "price")
    if price == 0:
        raise Unknown("price_is_zero")
    return price


def _index(value: Any) -> int:
    index = whole(value, "index")
    if index < INDEX:
        raise Refused("index_below_one")
    return index


def _below(limit: int, numerator: int, denominator: int) -> int:
    """The largest n with floor(n * numerator / denominator) <= limit."""
    return ceil(Fraction((limit + 1) * denominator, positive(numerator))) - 1


def _capacity(can_borrow: int, debt: int, index: int, price: int, scale: int) -> int:
    """The largest new loan that the contract's own check accepts.

    The check rounds three times: ceil to a principal, floor to a debt, floor to a value. Backwards: the
    largest debt that is worth no more than the limit, the largest principal that gives no more than this debt,
    and the largest amount that needs no more than this principal.
    """
    most_debt = _below(can_borrow, price, scale)
    most_principal = _below(most_debt, index, INDEX)
    return max(0, down(most_principal, index, INDEX) - debt)


def account(q: Mapping[str, Any]) -> dict[str, Any]:
    principal, index = whole(q["principal"]), _index(q["borrow_index"])
    price, scale = _price(q["base"]["price"]), positive(whole(q["base"]["scale"]))
    debt = down(principal, index, INDEX)
    owed = down(debt, price, scale)
    rows = [(whole(a["balance"]), a) for a in q["assets"]]
    for held, a in rows:
        if held and not whole(a["borrow_factor"], "factor") <= whole(a["liquidate_factor"], "factor") <= WAD:
            raise Refused("invalid_factor")
    values = [(down(held, _price(a["price"]), positive(whole(a["scale"]))), a) for held, a in rows if held]

    def weighted(factor: str) -> int:
        return sum(down(value, whole(a[factor], "factor"), WAD) for value, a in values)

    can_borrow, limit = weighted("borrow_factor"), weighted("liquidate_factor")
    bad = principal > 0 and limit < owed
    out: dict[str, Any] = {
        "debt": show(debt),
        "debt_value": show(owed),
        "collateral_value": show(sum(v for v, _ in values)),
        "borrow_limit": show(can_borrow),
        "liquidation_limit": show(limit),
        "liquidatable": bad,
        "capacity": show(_capacity(can_borrow, debt, index, price, scale)),
        "absorb": None,
    }
    if bad:
        credit = weighted("liquidation_factor")
        rest = down(credit, scale, price) - debt
        out["absorb"] = {"credit_value": show(credit), "supplied": show(max(0, rest)), "shortfall": show(max(0, -rest))}
    return out


def _rate(curve: Mapping[str, Any], used: int) -> int:
    base, low, high, kink = (whole(curve[k], "rate") for k in ("base", "low", "high", "kink"))
    if used <= kink:
        return base + down(low, used, WAD)
    return base + down(low, kink, WAD) + down(high, used - kink, WAD)


def accrue(q: Mapping[str, Any]) -> dict[str, Any]:
    """Both indexes after some seconds. The rate is the one at the utilisation of the last state."""
    supply_index, borrow_index = _index(q["supply_index"]), _index(q["borrow_index"])
    supplied, borrowed = down(whole(q["supply_principal"]), supply_index, INDEX), down(whole(q["borrow_principal"]), borrow_index, INDEX)
    used = down(borrowed, WAD, supplied) if supplied else 0
    seconds = small(q["seconds"], 0, 10**10, "seconds")
    return {
        "utilization": show(used),
        "supply_index": show(supply_index + down(supply_index, _rate(q["supply_curve"], used) * seconds, WAD)),
        "borrow_index": show(borrow_index + down(borrow_index, _rate(q["borrow_curve"], used) * seconds, WAD)),
    }


def quote_collateral(q: Mapping[str, Any]) -> dict[str, Any]:
    """Collateral that the protocol sells for an amount of the base asset, at its storefront discount."""
    a = q["asset"]
    price, base_price, base_scale = _price(a["price"]), _price(q["base"]["price"]), positive(whole(q["base"]["scale"]))
    kept, storefront = whole(a["liquidation_factor"], "factor"), whole(q["storefront_factor"], "factor")
    if kept > WAD or storefront > WAD:
        raise Refused("invalid_factor")
    discount = down(storefront, WAD - kept, WAD)
    asked = down(price, WAD - discount, WAD)
    if asked == 0:
        raise Unknown("price_is_zero")
    return {"collateral": show(down(down(base_price * whole(q["amount"]), whole(a["scale"]), asked), 1, base_scale))}


def first_safe_price(q: Mapping[str, Any]) -> dict[str, Any]:
    """The smallest price of the one collateral asset at which the account is not liquidatable."""
    a = q["asset"]
    held, factor, scale = whole(a["balance"]), whole(a["liquidate_factor"], "factor"), positive(whole(a["scale"]))
    debt = down(whole(q["principal"]), _index(q["borrow_index"]), INDEX)
    owed = down(debt, _price(q["base"]["price"]), positive(whole(q["base"]["scale"])))
    if owed == 0:
        return {"outcome": "no_debt", "price": None}
    if held == 0 or factor == 0:
        return {"outcome": "no_price_is_enough", "price": None}
    return {"outcome": "price", "price": show(up(up(owed, WAD, factor), scale, held))}
