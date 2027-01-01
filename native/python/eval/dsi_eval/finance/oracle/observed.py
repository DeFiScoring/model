"""Independent account intervals for a dated portfolio of Comet and Morpho positions.

Reuse the evaluator's protocol math. Treat unread nonnegative amounts as
intervals. Each market is tested against its own debt in its own units.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from . import comet, morpho
from .rounding import WAD, Refused, down, whole

Json = dict[str, Any]


@dataclass(frozen=True)
class Bounds:
    low: int
    high: int | None

    @classmethod
    def definite(cls, amount: int) -> Bounds:
        return cls(amount, amount)

    def __add__(self, other: Bounds) -> Bounds:
        high = None if self.high is None or other.high is None else self.high + other.high
        return Bounds(self.low + other.low, high)

    def health(self, debt: Bounds) -> Json:
        # Positive debt is required for a finite ratio. Quotients grow with
        # collateral and fall with debt, so use opposite interval endpoints.
        low = None if not debt.high else Fraction(self.low, debt.high)
        high = None if self.high is None or not debt.low else Fraction(self.high, debt.low)
        if debt.high is not None and self.low >= debt.high:
            eligible: bool | None = False
        elif self.high is not None and self.high < debt.low:
            eligible = True
        else:
            eligible = None
        return {"liquidatable": eligible, "health_at_least": str(low) if low is not None else None, "health_at_most": str(high) if high is not None else None}


UNKNOWN = Bounds(0, None)


class Evidence:
    def __init__(self, block: int, as_of: int, price_age: int) -> None:
        self.block, self.as_of, self.price_age = block, as_of, price_age
        self.gaps: dict[str, str] = {}

    def read(self, field: str, record: Json, *, current: bool, price: bool = False, zero_price: bool = False) -> int | None:
        if "failed" in record:
            self.gaps[field] = record["failed"] or "missing"
            return None
        observed = record["value"]
        value = whole(observed["value"])
        at = observed["updated_at"]
        if observed["block"] != self.block:
            reason = "other_block"
        elif price and value == 0 and not zero_price:
            reason = "not_positive"
        elif price and at is None:
            reason = "malformed"
        elif price and at > self.as_of:
            reason = "future"
        elif price and self.as_of - at > self.price_age:
            reason = "stale"
        else:
            return value
        self.gaps[field] = reason
        return value if reason == "stale" and not current else None


def _exposure(amount: int | None, price: int | None, scale: int, factor: int = WAD, *, positive_price: bool = False) -> Bounds:
    if amount == 0 or price == 0 or factor == 0:
        return Bounds.definite(0)
    if amount is None:
        return UNKNOWN
    if price is None and not positive_price:
        return UNKNOWN
    # Comet rejects zero and its price is in integer ticks. The value at
    # one tick is therefore an independently derivable lower bound even
    # when the actual price cannot be used. Morpho allows a zero quote.
    value = down(down(amount, price if price is not None else 1, scale), factor, WAD)
    return Bounds(value, value if price is not None else None)


def _comet(position: Json, evidence: Evidence, current: bool) -> Json:
    def read(field: str) -> int | None:
        return evidence.read(field, position[field], current=current)

    principal, index = read("principal"), read("borrow_index")
    price = evidence.read("base.price", position["base_price"], current=current, price=True)
    scale = whole(position["base_scale"])
    if not scale:
        raise Refused("bad_scale")
    if index is not None and index < comet.INDEX:
        raise Refused("bad_index")
    debt = 0 if principal == 0 else None if principal is None or index is None else down(principal, index, comet.INDEX)
    assets = position["assets"]
    if len({a["id"] for a in assets}) != len(assets):
        raise Refused("asset_listed_twice")
    collateral = Bounds.definite(0) if position["assets_listed"] else UNKNOWN
    if not position["assets_listed"]:
        evidence.gaps["assets"] = "list_not_read"
    for asset in assets:
        name = asset["id"]
        factor, scale = whole(asset["liquidate_factor"]), whole(asset["scale"])
        if not scale:
            raise Refused("bad_scale")
        if factor > WAD:
            raise Refused("bad_factor")
        balance = evidence.read(f"{name}.balance", asset["balance"], current=current)
        if balance == 0:
            continue
        spot = evidence.read(f"{name}.price", asset["price"], current=current, price=True)
        collateral += _exposure(balance, spot, scale, factor, positive_price=True)
    return collateral.health(_exposure(debt, price, whole(position["base_scale"]), positive_price=True))


def _morpho(position: Json, evidence: Evidence, current: bool) -> Json:
    def read(field: str) -> int | None:
        return evidence.read(field, position[field], current=current)

    shares, collateral = read("shares"), read("collateral")
    price = evidence.read("price", position["price"], current=current, price=True, zero_price=True)
    threshold = whole(position["lltv"])
    if threshold >= WAD:
        raise Refused("invalid_lltv")
    assets, total, last, rate = (
        evidence.read(f"market.{field}", position[name], current=current)
        for name, field in (("borrow_assets", "borrowAssets"), ("borrow_shares", "borrowShares"), ("last_update", "last_update"), ("rate", "rate"))
    )
    if last is not None and last > evidence.as_of:
        raise Refused("future_accrual")
    if shares == 0:
        debt = Bounds.definite(0)
    elif shares is None or assets is None or total is None or last is None:
        debt = UNKNOWN
    elif rate is None:
        debt = Bounds(morpho.Totals(assets, total).owed(shares), None)
    else:
        accrued = morpho.accrued(assets, rate, evidence.as_of - last)
        debt = Bounds.definite(morpho.Totals(accrued, total).owed(shares))
    return _exposure(collateral, price, morpho.ORACLE_SCALE, threshold).health(debt)


def _summary(positions: list[Json], side: str, unanswered: list[str]) -> Json:
    breached = sorted(row["id"] for row in positions if row[side]["liquidatable"] is True)
    undetermined = sorted(row["id"] for row in positions if row[side]["liquidatable"] is None)
    # Debt-free positions have no health ratio and cannot lower the portfolio minimum.
    indebted = [row[side] for row in positions if row[side] != {"liquidatable": False, "health_at_least": None, "health_at_most": None}]
    highs = [Fraction(row["health_at_most"]) for row in indebted if row["health_at_most"] is not None]
    maximum = str(min(highs)) if highs else None
    all_exact = all(row["health_at_least"] is not None and row["health_at_least"] == row["health_at_most"] for row in indebted)
    return {
        "state": "breach" if breached else "undetermined" if undetermined or unanswered else "no_breach",
        "breached": breached,
        "undetermined": undetermined,
        "unanswered": unanswered,
        "lowest_health": maximum if all_exact and not unanswered else None,
        "lowest_health_at_most": maximum,
    }


def portfolio(question: Json, as_of: int) -> tuple[str, Json]:
    if not question["searched"]:
        raise Refused("search_result_required")
    places = [search["place"] for search in question["searched"]]
    if any(not place.strip() for place in places):
        raise Refused("search_place_required")
    if len(set(places)) != len(places):
        raise Refused("search_place_listed_twice")
    identifiers = [p["id"] for family in ("comet", "morpho") for p in question[family]]
    if len(set(identifiers)) != len(identifiers):
        raise Refused("position_listed_twice")
    positions = []
    for family, assess in (("comet", _comet), ("morpho", _morpho)):
        for p in question[family]:
            evidence = Evidence(question["block"], as_of, question["max_price_age_seconds"])
            contract, current = assess(p, evidence, False), assess(p, evidence, True)
            unread = [{"field": k, "reason": v} for k, v in sorted(evidence.gaps.items())]
            positions.append({"id": p["id"], "contract": contract, "current": current, "unread": unread})
    unanswered = sorted(x["place"] for x in question["searched"] if not x["answered"])
    out = {"positions": positions, **{side: _summary(positions, side, unanswered) for side in ("contract", "current")}}
    return ("partial" if unanswered or any(p["unread"] for p in positions) else "calculated"), out
