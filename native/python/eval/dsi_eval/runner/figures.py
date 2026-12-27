"""Rounding and counting of report figures, as the frozen reference did them.

`toFixed` and `toPrecision` of ECMAScript round the exact value of the double, and a tie goes up. Python's own
formatting sends a tie to the even digit, so it is not used here. These are report figures and never money.
"""

from __future__ import annotations

import json
import math
from collections.abc import Hashable, Iterable, Sequence
from decimal import ROUND_HALF_UP, Context, Decimal
from fractions import Fraction
from typing import Any

from ..core.canonical import MAX_SAFE, canonical, order
from ..core.exact import from_double, round_to

_EXACT = Context(prec=2000, rounding=ROUND_HALF_UP)


def to_fixed(value: float, places: int) -> str:
    """`Number.prototype.toFixed` for a finite value below 1e21."""
    if value == 0:
        value = 0  # the reference prints no sign for a negative zero
    return format(Decimal(value).quantize(Decimal(1).scaleb(-places), context=_EXACT), "f")


def rounded(value: float | None, places: int = 4) -> float | None:
    """A figure with this many decimals. None stays None: it was not measured."""
    return None if value is None else float(to_fixed(value, places))


def significant(value: float | None, digits: int = 6) -> float | None:
    """A figure with this many digits. A cost of $0.00002 is not zero."""
    if value is None:
        return None
    if value == 0:
        return 0.0
    exact = Decimal(value)
    return float(exact.quantize(Decimal(1).scaleb(exact.adjusted() - digits + 1), context=_EXACT))


def nearest(value: float | Fraction) -> int:
    """`Math.round`: a tie goes up."""
    return round_to(value if isinstance(value, Fraction) else from_double(value))


def ratio(part: int, whole: int) -> float | None:
    return rounded(part / whole) if whole else None


def total(values: Iterable[float | None]) -> float | None:
    """One unknown amount makes the total unknown. Added one after the other, because sum() corrects rounding."""
    out: float = 0
    for value in values:
        if value is None:
            return None
        out += value
    return out


def is_number(value: Any) -> bool:
    """A finite number. True and False are none."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def is_integer(value: Any) -> bool:
    """An integer that a double holds exactly. JSON does not tell 5 from 5.0."""
    return is_number(value) and float(value).is_integer() and abs(value) <= MAX_SAFE


def is_count(value: Any) -> bool:
    return is_integer(value) and value >= 0


def distinct[T: Hashable](values: Iterable[T]) -> list[T]:
    """Every value once, in the order of its first appearance."""
    return list(dict.fromkeys(values))


def ordered(values: Iterable[str]) -> list[str]:
    """Every text once, in UTF-16 order."""
    return sorted(set(values), key=order)


def tally(values: Sequence[str]) -> dict[str, int]:
    return {k: sum(1 for v in values if v == k) for k in ordered(values)}


def families_passed(rows: Iterable[tuple[str, bool]]) -> dict[str, bool]:
    """(family, passed) per case. A family passes only when all of its cases do."""
    out: dict[str, bool] = {}
    for family, passed in rows:
        out[family] = out.get(family, True) and passed
    return out


def plain_copy(value: Any) -> Any:
    """A copy as plain JSON values. It keeps every value that has a canonical form.

    `core.canonical.loads` is stricter, because it reads documents. It refuses the double 1e21, which is a wrong answer
    here and no reason to stop.
    """
    return json.loads(canonical(value))
