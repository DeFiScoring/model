"""Small value rules of the release format: times, identity of values, and strict JSON."""

from __future__ import annotations

import json
import math
from typing import Any

from ...core.canonical import MAX_SAFE, u16
from ...core.jsre import js
from ...core.times import utc_ms

HEX = js(r"^[0-9a-f]{64}$")
SHA = js(r"^sha256:[0-9a-f]{64}$")


def ms(value: object) -> float:
    """Milliseconds of a timestamp, or NaN. Every comparison with NaN is false, so a bad date never passes a check."""
    t = utc_ms(value)
    return math.nan if t is None else t


def matches(pattern: Any, value: object) -> bool:
    """A value that is not text has to fail, and must not be turned into text first."""
    return isinstance(value, str) and pattern.search(value) is not None


def one(value: object) -> bool:
    """The number 1. In Python, True equals 1."""
    return type(value) is int and value == 1


def text_order(value: object) -> bytes:
    """Sort key that also accepts what is not text. The check after the sort refuses such a value."""
    return u16(value) if isinstance(value, str) else b""


def parse_json(text: str) -> Any:
    """JSON with the numbers of the legacy parser: every number is a double, and a whole one in the safe range an integer."""

    def number(s: str) -> int | float:
        f = float(s)
        return int(f) if math.isfinite(f) and f.is_integer() and abs(f) <= MAX_SAFE else f

    def constant(_: str) -> Any:
        raise ValueError("not JSON")

    return json.loads(text, parse_int=number, parse_float=number, parse_constant=constant)
