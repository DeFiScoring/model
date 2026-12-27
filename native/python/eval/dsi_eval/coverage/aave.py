"""Independent reference for the health factor of an account in the style of Aave V3.

The rules were read from the contract source and written again from their arithmetic. No contract code is copied. The
rounding differs by release:

  v3.0 to v3.4  balances half up, both values down, the average threshold cut to a whole basis point, then two half-up steps
  v3.5 to v3.7  collateral down, debt up, the weighted sum not cut, one half-up step and one down

Collateral whose threshold is zero is left out before v3.6 and counted from v3.6. That moves the total and the average,
and in v3.6 not the health factor.

Sources, read on 2026-12-24 (GenericLogic, WadRayMath, PercentageMath):
  aave/aave-v3-core        782f51917056a53a2c228701058a6c3fb233684a
  aave-dao/aave-v3-origin  v3.1.0 to v3.7.0: e627c742, 7c6023e6, 5431379f, d7a64127, 6138e1fd, 5a230ec8, cff15de6
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.errors import fail
from .snapshot import whole

WAD, RAY, BPS = 10**18, 10**27, 10_000
_LIMIT = 1 << 256
# Release: whether balances round against the account, and whether collateral with a zero threshold counts.
RELEASES = {
    "v3.0": (False, False), "v3.1": (False, False), "v3.2": (False, False), "v3.3": (False, False), "v3.4": (False, False),
    "v3.5": (True, False), "v3.6": (True, True), "v3.7": (True, True),
}  # fmt: skip


@dataclass(frozen=True)
class Leg:
    """One reserve of an account. `threshold` is in basis points. `price` has the base currency's 8 decimals."""

    side: str
    scaled: int
    threshold: int = 0
    index: int = RAY
    decimals: int = 8
    price: int = 100_000_000
    enabled: bool = True


@dataclass(frozen=True)
class Account:
    collateral: int
    debt: int
    average: int
    health: int | None
    liquidatable: bool


@dataclass(frozen=True)
class Exact:
    """The economics without rounding: weighted collateral and debt over one denominator."""

    weighted: int
    debt: int
    scale: int

    @property
    def liquidatable(self) -> bool:
        return self.weighted < self.debt


def _word(x: int) -> int:
    if x < 0 or x >= _LIMIT:
        fail("usage", "uint256_overflow")
    return x


def _down(a: int, b: int, d: int) -> int:
    return _word(a * b) // d


def _up(a: int, b: int, d: int) -> int:
    return (_word(a * b) + d - 1) // d


def _half(a: int, b: int, d: int) -> int:
    return _word(a * b + d // 2) // d


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check(legs: Sequence[Leg]) -> None:
    for leg in legs:
        if leg.side not in ("collateral", "debt") or not _integer(leg.scaled) or leg.scaled < 0 or not _integer(leg.index) or leg.index < RAY:
            fail("usage", "leg")
        if not _integer(leg.decimals) or not 0 <= leg.decimals <= 36:
            fail("usage", "decimals")
        if not _integer(leg.price) or leg.price <= 0:
            fail("usage", "price")  # a missing price is refused and never zero
        if leg.side == "collateral" and not (_integer(leg.threshold) and 0 <= leg.threshold <= BPS):
            fail("usage", "threshold")


def account(legs: Sequence[Leg], release: str) -> Account:
    if release not in RELEASES:
        fail("usage", "unknown_release")
    _check(legs)
    directed, counts_zero = RELEASES[release]
    collateral = weighted = debt = 0
    for leg in legs:
        unit = 10**leg.decimals
        if leg.side == "debt":
            balance = (_up if directed else _half)(leg.scaled, leg.index, RAY)
            debt = _word(debt + (_up if directed else _down)(balance, leg.price, unit))
            continue
        if not leg.enabled or (leg.threshold == 0 and not counts_zero):
            continue
        value = _down((_down if directed else _half)(leg.scaled, leg.index, RAY), leg.price, unit)
        collateral = _word(collateral + value)
        weighted = _word(weighted + value * leg.threshold)
    average = weighted // collateral if collateral else 0
    if debt == 0:
        return Account(collateral, debt, average, None, False)
    health = _half(weighted, WAD, debt) // BPS if directed else _half(_half(collateral, average, BPS), WAD, debt)
    return Account(collateral, debt, average, health, health < WAD)


def exact(legs: Sequence[Leg]) -> Exact:
    _check(legs)
    top = max([0, *(leg.decimals for leg in legs)])
    weighted = debt = 0
    for leg in legs:
        value = leg.scaled * leg.index * leg.price * 10 ** (top - leg.decimals)
        if leg.side == "debt":
            debt += value * BPS
        elif leg.enabled:
            weighted += value * leg.threshold
    return Exact(weighted, debt, RAY * 10**top * BPS)


def _price_problem(price: Mapping[str, Any] | None, at: int, max_age_s: int) -> str | None:
    if not price:
        return "missing"
    observed, known = price.get("observed"), price.get("known")
    if observed is None or known is None or not all(whole(t, -(2**53) + 1) for t in (observed, known)):
        return "untimed"
    if known < observed:
        return "known_before_observed"
    if known > at or observed > at:
        return "not_yet_known"
    return "stale" if at - observed > max_age_s else None


def assess(legs: Sequence[Leg], prices: Sequence[Mapping[str, Any] | None], release: str, *, at: Any, max_age_s: Any) -> dict[str, Any]:
    """`account()`, but only from prices that were known and fresh at `at`, in seconds.

    A price is {value, observed, known} or None. One price that cannot be used withholds the whole account, because
    without that leg the account would look better or worse than it is.
    """
    if not (whole(at, 0) and whole(max_age_s, 0)):
        fail("usage", "time")
    if len(prices) != len(legs):
        fail("usage", "leg")
    gaps = [{"leg": i, "reason": reason} for i, p in enumerate(prices) if (reason := _price_problem(p, at, max_age_s))]
    if gaps:
        return {"status": "withheld", "gaps": gaps}
    priced = [Leg(leg.side, leg.scaled, leg.threshold, leg.index, leg.decimals, p["value"], leg.enabled) for leg, p in zip(legs, prices, strict=True) if p]
    return {"status": "computed", "account": account(priced, release)}
