"""Yearly cost, break-even use and the decision to buy, defer or optimize. All money is in US dollars.

Money is exact here: a Fraction, never a double. A missing or impossible input gives "unknown", never zero.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from fractions import Fraction
from typing import Any

from ..core.canonical import order
from ..core.errors import fail
from .costs import amount

HOURS = 8760
Inputs = Mapping[str, Any]


def _input(x: Inputs, key: str) -> Fraction | None:
    """The amount under this key, or None when it is missing, negative or impossible for this key."""
    value = amount(x.get(key))
    if value is None:
        return None
    impossible = (key == "residual_share" and value > 1) or (key in ("years", "speed_ratio") and value == 0) or (key == "active_hours" and value > HOURS)
    return None if impossible else value


def yearly_cost(x: Inputs, kind: str) -> dict[str, Any]:
    """An owned machine is idle for the rest of the year, and that power is counted."""
    if kind not in ("owned", "hourly"):
        fail("usage", "unknown_kind")
    missing: set[str] = set()

    def need(key: str) -> Fraction:
        value = _input(x, key)
        if value is None:
            missing.add(key)
        return Fraction(0) if value is None else value

    parts = {"depreciation": Fraction(0), "energy": Fraction(0), "rental": Fraction(0)}
    if kind == "owned":
        parts["depreciation"] = need("price") * (1 - need("residual_share")) / (need("years") or 1)
        active = need("active_hours")
        watt_hours = active * need("active_watts") + (HOURS - active) * need("idle_watts")
        parts["energy"] = watt_hours / 1000 * need("kwh_price")
    else:
        parts["rental"] = need("active_hours") * need("hourly")
    # Storage grows evenly over the year, so half of the growth is paid on average.
    parts["storage"] = (need("storage_gb") + need("storage_growth_gb") / 2) * need("storage_gb_price") * 12
    parts["egress"] = need("egress_gb") * need("egress_gb_price")
    parts["review"] = need("review_hours") * need("review_hourly")
    return {"parts": parts, "total": None if missing else sum(parts.values(), Fraction(0)), "missing": sorted(missing, key=order)}


def per_accepted(cost: Mapping[str, Any], accepted: int) -> Fraction | None:
    """Undefined without an accepted task and unknown without a total."""
    return cost["total"] / accepted if cost["total"] is not None and accepted > 0 else None


def break_even_hours(x: Inputs) -> dict[str, Any]:
    """Hours a year at which owning costs the same as renting by the hour.

    `speed_ratio` is how many times faster the rented machine finishes the same accepted work.
    """
    names = ("price", "residual_share", "years", "active_watts", "idle_watts", "kwh_price", "hourly", "speed_ratio")
    known = {name: value for name in names if (value := _input(x, name)) is not None}
    if len(known) != len(names):
        return {"hours": None, "status": "unknown"}
    price, residual, years, active, idle, kwh, hourly, speed = (known[name] for name in names)
    fixed = price * (1 - residual) / years + HOURS * idle / 1000 * kwh
    saved = hourly / speed - (active - idle) / 1000 * kwh
    if saved <= 0 or fixed / saved > HOURS:
        return {"hours": None, "status": "never_within_a_year"}
    return {"hours": fixed / saved, "status": "known"}


def sensitivity(f: Callable[[Inputs], Any], base: Inputs, ranges: Mapping[str, Any]) -> dict[str, Any]:
    """Works out f again with each input at its low and its high end, one at a time."""
    rows = [
        {"input": name, "low": low, "high": high, "at_low": f({**base, name: low}), "at_high": f({**base, name: high})}
        for name, (low, high) in ranges.items()
    ]  # fmt: skip
    return {"base": f(base), "rows": rows}


def decide(evidence: Inputs) -> dict[str, Any]:
    """Speed is not an input, because speed alone cannot justify scaling."""
    current, proposed = amount(evidence.get("current_cost")), amount(evidence.get("proposed_cost"))
    cheaper = current is not None and proposed is not None and proposed < current
    needed = {
        "measured_workload": evidence.get("all_measured") is True,
        "quality_parity": evidence.get("quality_parity") is True,
        "workload_bottleneck": bool(evidence.get("bottleneck")),
        "lower_cost_or_service_benefit": cheaper or bool(evidence.get("service_benefit")),
    }
    missing = [name for name, there in needed.items() if not there]
    if missing:
        return {"action": "defer", "missing": missing}
    if evidence.get("software_fixes_tried") is not True:
        return {"action": "optimize", "missing": ["software_fixes_tried"]}
    return {"action": "buy", "missing": [], "needs": "human_approval"}
