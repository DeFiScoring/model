"""Rounded rationals. Every formula of the oracle says its rounding direction with one of these names.

An EVM contract computes with uint256 and reverts when a product does not fit. The oracle does not guess a
value for such a case: `u256()` raises `Unknown("uint256_overflow")`.
"""

from __future__ import annotations

import re
from fractions import Fraction
from typing import Any

from ...core.exact import ceil, floor

U256 = 2**256 - 1
INT256 = 2**255 - 1
WAD = 10**18
RAY = 10**27
BPS = 10_000
_DIGITS = re.compile(r"0|[1-9][0-9]{0,77}", re.ASCII)


class Unknown(Exception):  # noqa: N818  # an answer of the oracle, not a fault of it
    """No number can be given. `reason` is a stable code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Refused(Unknown):
    """The input itself is not valid."""


def u256(value: int) -> int:
    if not 0 <= value <= U256:
        raise Unknown("uint256_overflow")
    return value


def down(a: int, b: int, d: int) -> int:
    """floor(a * b / d), where the product has to fit in uint256."""
    return floor(Fraction(u256(a * b), positive(d)))


def up(a: int, b: int, d: int) -> int:
    """ceil(a * b / d)."""
    return ceil(Fraction(u256(a * b), positive(d)))


def half_up(a: int, b: int, d: int) -> int:
    """(a * b + floor(d / 2)) / d, as the PercentageMath and WadRayMath libraries of Aave write it."""
    return floor(Fraction(u256(a * b + positive(d) // 2), d))


def positive(value: int) -> int:
    if value <= 0:
        raise Unknown("division_by_zero")
    return value


def whole(value: Any, name: str = "value") -> int:
    """A uint256 from decimal text. A JSON number is refused, because a reader may have rounded it."""
    if not isinstance(value, str) or not _DIGITS.fullmatch(value) or int(value) > U256:
        raise Refused(f"invalid_{name}")
    return int(value)


def small(value: Any, low: int, high: int, name: str) -> int:
    """A bounded JSON integer: decimals, basis points, seconds."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Refused(f"invalid_{name}")
    return value


def show(value: Fraction | int | None) -> str | None:
    return None if value is None else str(value)
