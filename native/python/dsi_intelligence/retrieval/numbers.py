"""Arithmetic whose last bit decides a rank, so it has to give the legacy numbers exactly.

Two Python defaults differ from the legacy runtime. sum() of floats is compensated since Python 3.12, and math.log() is
that of the C library, which differs in the last bit for about one argument in twenty-five.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from functools import reduce
from operator import add

_LN2_HIGH, _LN2_LOW = 6.93147180369123816490e-01, 1.90821492927058770002e-10
_L1, _L2, _L3, _L4, _L5, _L6, _L7 = (
    6.666666666666735130e-01, 3.999999999940941908e-01, 2.857142874366239149e-01, 2.222219843214978396e-01,
    1.818357216161805012e-01, 1.531383769920937332e-01, 1.479819860511658591e-01,
)


def add_up(xs: Iterable[float]) -> float:
    """Plain left-to-right addition."""
    return reduce(add, xs, 0)


def log(x: float) -> float:
    """Natural logarithm of a normal positive number, by the fdlibm method that the legacy runtime uses."""
    bits = struct.unpack("<Q", struct.pack("<d", x))[0]
    high = bits >> 32
    k, high = (high >> 20) - 1023, high & 0xFFFFF
    up = (high + 0x95F64) & 0x100000
    k += up >> 20
    f = struct.unpack("<d", struct.pack("<Q", (high | (up ^ 0x3FF00000)) << 32 | bits & 0xFFFFFFFF))[0] - 1.0
    if 0xFFFFF & (2 + high) < 3:
        # The number is almost a power of two.
        r = f * f * (0.5 - 0.33333333333333333 * f)
        return f - r if k == 0 else k * _LN2_HIGH - ((r - k * _LN2_LOW) - f)
    s = f / (2.0 + f)
    z = s * s
    w = z * z
    r = z * (_L1 + w * (_L3 + w * (_L5 + w * _L7))) + w * (_L2 + w * (_L4 + w * _L6))
    if (high - 0x6147A) | (0x6B851 - high) > 0:
        half = 0.5 * f * f
        return f - (half - s * (half + r)) if k == 0 else k * _LN2_HIGH - ((half - (s * (half + r) + k * _LN2_LOW)) - f)
    return f - s * (f - r) if k == 0 else k * _LN2_HIGH - ((s * (f - r) - k * _LN2_LOW) - f)


def fixed(x: float, digits: int) -> float:
    """Rounds the exact value of x to a number of decimals. A tie goes away from zero, not to the even digit."""
    return float(Decimal(x).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP))
