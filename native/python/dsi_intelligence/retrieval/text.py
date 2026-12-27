"""Two details of the legacy text rules that core/jsre.py does not cover."""

from __future__ import annotations

import regex

from ..core.jsre import js

_WIDE = regex.compile("[\U00010000-\U0010ffff]")


def ignoring_case(pattern: str) -> regex.Pattern[str]:
    """An ECMAScript pattern with the flag i and without u, where only the plain letters A to Z have two cases.

    The flag "i" of js() also takes the long s for an s and the Kelvin sign for a k. For \\W it goes the other way: the
    letters i, k and s then count as no letters.
    """
    return regex.compile(js(pattern).pattern, regex.VERSION0 | regex.IGNORECASE | regex.ASCII)


def units(s: str) -> str:
    """One character for each UTF-16 unit, for a pattern without the flag u that counts characters."""
    return s if s.isascii() else _WIDE.sub(_halves, s)


def _halves(m: regex.Match[str]) -> str:
    high, low = divmod(ord(m[0]) - 0x10000, 0x400)
    return chr(0xD800 + high) + chr(0xDC00 + low)
