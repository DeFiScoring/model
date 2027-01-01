"""Aave v3 account data and seizure.

Where the formulas come from:
- Account data: the `getUserAccountData` page of the Aave v3 developer documentation and the technical paper
  (health factor = sum of collateral times threshold over total debt, in the base currency).
- Rounding: the release notes of v3.5, which made balances of collateral round down and balances and values
  of debt round up, and removed the truncated average threshold from the health factor. Up to v3.4 the
  WadRayMath and PercentageMath libraries round half up. The table `RULES` repeats what the independent
  reviewer wrote down in `test/domain/lending/reference.py`.
- Seizure and close factor: the v3.3 release notes (half of the debt at most, unless the health factor is at
  or below 0.95 or one side is worth less than 2000 base units; what is left must be worth 1000 or nothing).
  The published `LiquidationLogic.sol` at the v3.5, v3.6 and v3.7 tags specifies the later rounding.
  Starting with v3.5, debt value and collateral-capped repayment round up. V3.7 uses an eight-decimal
  base, floors gross and pre-bonus collateral, and rounds the fee on the bonus up.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from ...core.exact import floor
from ...core.times import contract_ms
from .rounding import BPS, RAY, WAD, Refused, Unknown, down, half_up, positive, show, small, u256, up, whole


@dataclass(frozen=True)
class Rules:
    directed: bool  # collateral down and debt up, instead of half up; and no truncated average in the health factor
    zero_threshold_counts: bool  # collateral with threshold zero is part of the total collateral


RULES = {
    "aave-v3.3": Rules(False, False),
    "aave-v3.4": Rules(False, False),
    "aave-v3.5": Rules(True, False),
    "aave-v3.6": Rules(True, True),
    "aave-v3.7": Rules(True, True),
}
SEIZURE_RELEASES = ("aave-v3.3", "aave-v3.4", "aave-v3.5", "aave-v3.6", "aave-v3.7")
CLOSE_FACTOR_BPS = 5_000
FULL_CLOSE_HEALTH = 95 * 10**16
SMALL_POSITION = 2_000
SMALL_REST = 1_000


def _rules(release: Any) -> Rules:
    if not isinstance(release, str) or release not in RULES:
        raise Unknown("unsupported_release")
    return RULES[release]


def read_price(price: Any, now: int, max_age: int) -> int:
    """A usable price. Aave treats an answer of zero as "no answer" and asks a fallback oracle."""
    if not isinstance(price, Mapping):
        raise Refused("invalid_price")
    if price.get("status") != "observed":
        raise Unknown("price_not_observed")
    seen, known = contract_ms(price.get("observed_at")), contract_ms(price.get("known_at"))
    if seen is None or known is None or seen > known:
        raise Refused("invalid_price_time")
    if known > now:
        raise Unknown("price_not_known_yet")
    if now - seen > max_age * 1000:
        raise Unknown("price_stale")
    value = whole(price.get("value"), "price")
    if value == 0:
        raise Unknown("price_is_zero")
    return value


@dataclass
class _Sums:
    """`exact_*` have no rounding. The others are the integers of the contract, in units of the base currency."""

    exact_collateral: Fraction = Fraction(0)
    exact_adjusted: Fraction = Fraction(0)
    exact_debt: Fraction = Fraction(0)
    collateral: int = 0
    debt: int = 0
    threshold_weight: int = 0
    ltv_weight: int = 0


def _add(sums: _Sums, leg: Mapping[str, Any], rules: Rules, now: int, max_age: int, base: int) -> None:
    side, scaled = leg.get("side"), whole(leg.get("scaled_balance"), "scaled_balance")
    if side not in ("collateral", "debt"):
        raise Refused("invalid_side")
    enabled = leg.get("enabled_as_collateral")
    if side == "collateral" and not isinstance(enabled, bool):
        raise Refused("invalid_enabled_as_collateral")
    if scaled == 0 or (side == "collateral" and not enabled):
        return
    price = read_price(leg.get("price"), now, max_age)
    index, unit = whole(leg.get("index_ray"), "index_ray"), 10 ** small(leg.get("decimals"), 0, 36, "decimals")
    if index < RAY:
        raise Refused("index_below_one")  # an index starts at one and only grows
    value = Fraction(scaled) * index / RAY * price / unit / base
    if side == "debt":
        balance = up(scaled, index, RAY) if rules.directed else half_up(scaled, index, RAY)
        sums.exact_debt += value
        sums.debt = u256(sums.debt + (up if rules.directed else down)(balance, price, unit))
        return
    threshold, ltv = small(leg.get("liquidation_threshold_bps"), 0, BPS, "threshold"), small(leg.get("ltv_bps"), 0, BPS, "ltv")
    if ltv > threshold:
        raise Refused("ltv_above_threshold")  # the pool configurator does not accept it
    sums.exact_collateral += value
    sums.exact_adjusted += value * Fraction(threshold, BPS)
    if threshold or rules.zero_threshold_counts:
        balance = down(scaled, index, RAY) if rules.directed else half_up(scaled, index, RAY)
        worth = down(balance, price, unit)
        sums.collateral = u256(sums.collateral + worth)
        sums.threshold_weight = u256(sums.threshold_weight + worth * threshold)
        sums.ltv_weight = u256(sums.ltv_weight + worth * ltv)


def account(q: Mapping[str, Any]) -> dict[str, Any]:
    """Collateral, debt, health factor and borrow capacity of one account. One unusable price makes it unknown."""
    rules = _rules(q["release"])
    now, base = contract_ms(q["as_of"]), 10 ** small(q["base_decimals"], 0, 36, "decimals")
    if now is None:
        raise Refused("invalid_as_of")
    max_age = small(q["max_price_age_seconds"], 0, 10**9, "max_price_age_seconds")
    s = _Sums()
    for leg in q["legs"]:
        _add(s, leg, rules, now, max_age, base)
    average = s.threshold_weight // s.collateral if s.collateral else 0
    average_ltv = s.ltv_weight // s.collateral if s.collateral else 0
    if s.debt == 0:
        health = None  # the contract returns the largest uint256: there is no debt, and no ratio
    elif rules.directed:
        health = half_up(s.threshold_weight, WAD, s.debt) // BPS
    else:
        health = half_up(half_up(s.collateral, average, BPS), WAD, s.debt)
    power = (down if rules.directed else half_up)(s.collateral, average_ltv, BPS)
    return {
        "exact_health_factor": show(s.exact_adjusted / s.exact_debt) if s.exact_debt else None,
        "exact_ltv": show(s.exact_debt / s.exact_collateral) if s.exact_collateral else None,
        "exact_buffer": show(s.exact_adjusted - s.exact_debt),
        "total_collateral_base": show(s.collateral),
        "total_debt_base": show(s.debt),
        "average_threshold_bps": show(average),
        "average_ltv_bps": show(average_ltv),
        "health_factor_wad": show(health),
        "available_borrows_base": show(max(0, power - s.debt)),
        "liquidatable": health is not None and health < WAD,
    }


def seizure(q: Mapping[str, Any]) -> dict[str, Any]:
    """What one liquidation call repays and seizes for the explicitly supported release."""
    release = q["release"]
    if release not in SEIZURE_RELEASES:
        raise Unknown("unsupported_release")
    rules = RULES[release]
    v37 = release == "aave-v3.7"
    base = 10 ** small(q["base_decimals"], 8 if v37 else 0, 8 if v37 else 36, "base_decimals")
    c, d = q["collateral"], q["debt"]
    held, c_price, c_unit = whole(c["balance"]), whole(c["price"], "price"), 10 ** small(c["decimals"], 0, 36, "decimals")
    owed, d_price, d_unit = whole(d["balance"]), whole(d["price"], "price"), 10 ** small(d["decimals"], 0, 36, "decimals")
    bonus, fee = small(c["bonus_bps"], BPS, 2 * BPS, "bonus"), small(c["protocol_fee_bps"], 0, BPS, "fee")
    total, health, cover = whole(q["total_debt_base"]), whole(q["health_factor_wad"]), whole(q["debt_to_cover"])
    if c_price == 0 or d_price == 0:
        raise Unknown("price_is_zero")
    if health >= WAD:
        return {"outcome": "healthy"}
    if held == 0 or owed == 0 or cover == 0:
        return {"outcome": "nothing_to_liquidate"}
    limit = owed
    debt_round = up if rules.directed else down
    worth_held, worth_owed = down(held, c_price, c_unit), debt_round(owed, d_price, d_unit)
    if worth_held >= SMALL_POSITION * base and worth_owed >= SMALL_POSITION * base and health > FULL_CLOSE_HEALTH:
        most = half_up(total, CLOSE_FACTOR_BPS, BPS)
        if worth_owed > most:
            limit = down(most, d_unit, d_price)
    repaid = min(cover, limit)
    collateral_round = down if v37 else half_up
    wanted = collateral_round(floor(Fraction(u256(u256(d_price * repaid) * c_unit), positive(u256(c_price * d_unit)))), bonus, BPS)
    if wanted > held:
        taken = held
        repayment_round = up if rules.directed else half_up
        repaid = repayment_round(floor(Fraction(u256(u256(c_price * held) * d_unit), u256(d_price * c_unit))), BPS, bonus)
    else:
        taken = wanted
    fee_round = up if v37 else half_up
    protocol = fee_round(taken - collateral_round(taken, BPS, bonus), fee, BPS) if fee else 0
    if repaid < owed and taken < held:
        rest = SMALL_REST * base
        if debt_round(owed - repaid, d_price, d_unit) < rest or down(held - taken, c_price, c_unit) < rest:
            return {"outcome": "must_not_leave_dust"}
    return {
        "outcome": "liquidated",
        "repaid": show(repaid),
        "seized": show(taken),
        "to_liquidator": show(taken - protocol),
        "protocol_fee": show(protocol),
        "debt_left": show(owed - repaid),
        "collateral_left": show(held - taken),
    }
