"""Exact measures that no protocol rounds: leverage, the price of liquidation, exposure and concentration.

Where the formulas come from: textbook definitions. Leverage is assets over equity. The price of liquidation is
the price at which collateral times threshold equals debt, with every other price held. Concentration is the
Herfindahl-Hirschman index: the sum of the squared shares.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from ...core.canonical import order
from ...core.exact import exact, is_exact
from .rounding import BPS, Refused, Unknown, show, small, whole


def amount(value: Any, name: str = "amount") -> Fraction:
    """An exact decimal text or "n/d" that is not negative. Null means: not known."""
    if value is None:
        raise Unknown(f"{name}_unknown")
    if not isinstance(value, str) or not is_exact(value) or exact(value) < 0:
        raise Refused(f"invalid_{name}")
    return exact(value)


def share(value: Any, name: str) -> Fraction:
    """An amount from zero to one."""
    out = amount(value, name)
    if out > 1:
        raise Refused(f"invalid_{name}")
    return out


def leverage(q: Mapping[str, Any]) -> dict[str, Any]:
    assets, debt = amount(q["collateral_value"]), amount(q["debt_value"])
    equity = assets - debt
    limit = share(q["ltv"], "ltv")
    return {
        "equity": show(equity),
        "ltv": show(debt / assets) if assets else None,
        "leverage": show(assets / equity) if equity > 0 else None,  # without equity there is no leverage, only a loss
        "solvent": equity >= 0,
        "max_loop_leverage": show(1 / (1 - limit)) if limit < 1 else None,
    }


def liquidation_price(q: Mapping[str, Any]) -> dict[str, Any]:
    """The exact price of the first collateral leg at which the account reaches a health factor of one."""
    legs = [
        (Fraction(whole(leg["units"]), 10 ** small(leg["decimals"], 0, 36, "decimals")), small(leg["threshold_bps"], 0, BPS, "threshold"), amount(leg["price"], "price"))
        for leg in q["legs"]
    ]
    if not legs:
        raise Refused("invalid_legs")
    debt = amount(q["debt_value"])
    others = sum((units * Fraction(threshold, BPS) * price for units, threshold, price in legs[1:]), Fraction(0))
    units, threshold, price = legs[0]
    per_price, missing = units * Fraction(threshold, BPS), debt - others
    if missing <= 0:
        return {"outcome": "others_cover_the_debt", "price": None, "fall": None}
    if per_price == 0:
        return {"outcome": "no_price_is_enough", "price": None, "fall": None}
    at = missing / per_price
    return {"outcome": "price", "price": show(at), "fall": show(1 - at / price) if price else None}


def exposure(q: Mapping[str, Any]) -> dict[str, Any]:
    """Shares by one attribute. A holding whose value or attribute is unknown makes every share unknown."""
    groups: dict[str, Fraction] = {}
    for row in q["holdings"]:
        name = row["group"]
        if name is None:
            raise Unknown("group_unknown")
        if not isinstance(name, str) or not name:
            raise Refused("invalid_group")
        groups[name] = groups.get(name, Fraction(0)) + amount(row["value"], "value")
    total = sum(groups.values(), Fraction(0))
    if total == 0:
        raise Unknown("total_is_zero")
    shares = {name: groups[name] / total for name in sorted(groups, key=order)}
    index = sum((s * s for s in shares.values()), Fraction(0))
    return {
        "total": show(total),
        "shares": {name: str(s) for name, s in shares.items()},
        "largest": show(max(shares.values())),
        "hhi": show(index),
        "effective_number": show(1 / index),
    }
