"""Exact numbers on `fractions.Fraction`. Nothing here depends on binary floating point.

`exact()` refuses a float. A float is accepted only through `from_double()`, which says so in its name.
"""

from __future__ import annotations

import re
from fractions import Fraction
from math import isqrt
from typing import Any

from .canonical import MAX_SAFE

_DECIMAL = re.compile(r"([+-]?)([0-9]+)(?:\.([0-9]+))?")
_FRACTION = re.compile(r"([+-]?[0-9]+)/([0-9]+)")


class NotExact(TypeError):
    pass


def exact(value: Any) -> Fraction:
    """The exact value of an integer, a Fraction, a decimal text or "n/d"."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise NotExact("a truth value is not a number")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if value.is_integer() and abs(value) <= MAX_SAFE:
            return Fraction(int(value))
        raise NotExact("a double is not exact; pass a decimal text or use from_double()")
    if isinstance(value, str):
        if m := _DECIMAL.fullmatch(value):
            fraction = m[3] or ""
            size = Fraction(int(m[2] + fraction), 10 ** len(fraction))
            return -size if m[1] == "-" else size
        if m := _FRACTION.fullmatch(value):
            if int(m[2]) == 0:
                raise ZeroDivisionError("division_by_zero")
            return Fraction(int(m[1]), int(m[2]))
    raise NotExact("not an exact number")


def is_exact(value: Any) -> bool:
    try:
        exact(value)
    except (NotExact, ZeroDivisionError):
        return False
    return True


def from_double(value: float) -> Fraction:
    """The exact rational value of a double."""
    try:
        return Fraction(value)
    except (ValueError, OverflowError):
        raise NotExact("non_finite_number") from None


def floor(x: Fraction) -> int:
    return x.numerator // x.denominator


def ceil(x: Fraction) -> int:
    return -(-x.numerator // x.denominator)


def round_to(x: Fraction, mode: str = "half_up") -> int:
    """`half_up`: ties go up, as `Math.round` does. `half_away`: ties go away from zero. Python's own round() goes to even."""
    if mode == "half_up":
        return floor(x + Fraction(1, 2))
    if mode == "half_away":
        return -floor(-x + Fraction(1, 2)) if x < 0 else floor(x + Fraction(1, 2))
    if mode == "down":
        return floor(x)
    if mode == "up":
        return ceil(x)
    raise ValueError("unknown rounding mode")


def fixed(x: Fraction, places: int, mode: str = "half_up") -> str:
    """Decimal text with exactly this many places."""
    units = round_to(x * 10**places, mode)
    text = str(abs(units)).rjust(places + 1, "0")
    body = f"{text[:-places]}.{text[-places:]}" if places else text
    return f"-{body}" if units < 0 else body


def text(x: Fraction) -> str:
    """ "n" or "n/d", as the reference writes it."""
    return str(x)


def sqrt_fixed(value: Any, places: int) -> str:
    """Square root as decimal text, rounded half up. The last digit is decided exactly."""
    v = exact(value)
    if v < 0:
        raise ValueError("sqrt of a negative")
    scale = 10**places
    scaled = v * scale * scale
    root = isqrt(floor(scaled))
    if scaled * 4 >= (2 * root + 1) ** 2:
        root += 1
    return fixed(Fraction(root, scale), places)
