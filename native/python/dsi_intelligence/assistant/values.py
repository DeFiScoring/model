"""Finds where a file states a value for a name: `ttl_s = 300`, "ttl_s": 300, `ttl_s` is 300."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import regex

from ..core.canonical import number, quote
from .patterns import joined, literal, rx, trim, units

_NUMBER = r"-?(?:0x[\da-f]+|\d[\d_,]*(?:\.\d+)?(?:e[+-]?\d+)?)n?"
_PRODUCT = rf"{_NUMBER}(?:\s*\*\s*{_NUMBER})*"
_IS_PRODUCT, _WHOLE = rx(f"^{_PRODUCT}$", "i"), rx(r"^-?(?:0x[\da-f]+|\d+)$", "i")
_FLOAT = rx(r"^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$", "i")
_QUOTED = rx("^([\"'`])([^\"'`\\\\\\n]{0,120})\\1$")
_DIGITS = 4000  # Python reads and writes at most 4300 digits at once
_STATED = f"({_PRODUCT}|true|false|null|\"[^\"\\\\\\n]{{0,120}}\"|'[^'\\\\\\n]{{0,120}}'|`[^`\\\\\\n]{{0,120}}`)"


def _integer(s: str) -> int:
    sign, s = (-1, s[1:]) if s.startswith("-") else (1, s)
    if s[:2] in ("0x", "0X"):
        return sign * int(s[2:], 16)
    n = 0
    for i in range(0, len(s), _DIGITS):
        part = s[i : i + _DIGITS]
        n = n * 10 ** len(part) + int(part)
    return sign * n


def _real(s: str) -> float:
    if s[:2] in ("0x", "0X"):
        try:
            return float(int(s[2:], 16))
        except (OverflowError, ValueError):
            return math.inf
    return float(s) if _FLOAT.search(s) else math.nan


def normal_value(raw: str) -> str | None:
    """One spelling for one value: 86_400, 24 * 60 * 60 and 86400 are the same number. None when it is not a plain value."""
    s = trim(raw)
    if _IS_PRODUCT.search(s):
        parts = [trim(p).removesuffix("n").replace("_", "").replace(",", "") for p in s.split("*")]
        # Whole numbers stay exact, because amounts in the smallest unit are larger than a double can hold.
        if all(_WHOLE.search(p) for p in parts):
            return _spell(math.prod(_integer(p) for p in parts))
        n = 1.0
        for p in parts:
            n *= _real(p)
        return number(n) if math.isfinite(n) else None
    if s in ("true", "false", "null"):
        return s
    q = _QUOTED.search(s)
    return quote(q[2]) if q else None


def _spell(n: int) -> str:
    if abs(n) < 10**_DIGITS:
        return str(n)
    sign, n, out = "-" if n < 0 else "", abs(n), []
    while n:
        n, low = divmod(n, 10**_DIGITS)
        out.append(str(low).zfill(_DIGITS))
    return sign + "".join(reversed(out)).lstrip("0")


@lru_cache(maxsize=512)
def _statement(name: str) -> regex.Pattern[str]:
    return rx(
        rf"(?<![\w$.-])[\"'`]?{literal(name)}[\"'`]?(?:\s*(?::(?!:)|=(?![=>]))|\s+(?:is|equals)(?!\s+not)|\s+of)\s*{_STATED}(?![\w$.(]|\s*[-+/*%?&|<>=])",
        "i",
    )


def values_in(text: str, name: str) -> list[tuple[str, int]]:
    """(value, offset) for every place of a text in units() form that gives the name a plain value."""
    if name not in text:
        return []
    out = []
    for m in _statement(name).finditer(text):
        # Case is ignored for true and null only, not for the name.
        if name in m[0] and (v := normal_value(m[1])) is not None:
            out.append((v, m.start()))
    return out


def stated_values(data: bytes, name: str) -> list[dict[str, Any]]:
    """Every line that gives the name a plain value. A comparison, a type or a computed value is not one."""
    if name.encode("utf-8", "replace") not in data:
        return []
    text = units(data.decode("utf-8", "replace"))
    out, line, seen = [], 1, 0
    for value, at in values_in(text, units(name)):
        line, seen = line + text.count("\n", seen, at), at
        out.append({"value": joined(value), "line": line})
    return out
