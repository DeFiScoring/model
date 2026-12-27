"""Text and patterns of the claim rules, with the exact meaning they were tested with.

The rules count in UTF-16 units and ignore case for ASCII letters only. `units()` brings a text into that form once, at
the border of a rule module, and every pattern below then works on it directly.
"""

from __future__ import annotations

import array
from functools import lru_cache

import regex

from ..core.canonical import u16
from ..core.jsre import SPACE, js

_EDGE = js(r"\b").pattern
_BLANK = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_KELVIN, _STAND_IN = "\u212a", "\ufdd0"
_SPACES = regex.compile(f"[{SPACE}]+")


def rx(pattern: str, flags: str = "") -> regex.Pattern[str]:
    """An ECMAScript pattern without the `u` flag. For `\\p{...}` use core.jsre.js() and joined text."""
    # The ASCII mode of the engine means the same for a word edge as the long form of js(), and is much faster.
    source = js(pattern, "".join(f for f in flags if f != "i")).pattern.replace(_EDGE, r"\b")
    mode = regex.VERSION0 | regex.ASCII | (regex.IGNORECASE if "i" in flags else 0)
    return regex.compile(source, mode)


@lru_cache(maxsize=2048)
def made(pattern: str, flags: str = "") -> regex.Pattern[str]:
    """The same for a pattern that holds a name from the text. Few names repeat often, so the cache is bounded."""
    return rx(pattern, flags)


def literal(name: str) -> str:
    """A name inside a pattern."""
    return regex.sub(r"[.*+?^${}()|\[\]\\]", lambda m: "\\" + m[0], name)


def units(s: str) -> str:
    """One character for each UTF-16 unit, so lengths and windows equal the stored rules."""
    if s.isascii():
        return s
    # The engine takes the Kelvin sign for a "k" when case is ignored. The rules do not.
    s = s.replace(_KELVIN, _STAND_IN)
    if max(s) <= "\uffff":
        return s
    return "".join(map(chr, array.array("H", s.encode("utf-16-le" if _LITTLE else "utf-16-be", "surrogatepass"))))


_LITTLE = array.array("H", b"\x01\x00")[0] == 1


def joined(s: str) -> str:
    """The opposite of units()."""
    if s.isascii():
        return s
    return u16(s).decode("utf-16-be", "surrogatepass").replace(_STAND_IN, _KELVIN)


def trim(s: str) -> str:
    return s.strip(_BLANK)


def squash(s: str) -> str:
    return trim(_SPACES.sub(" ", s))


def _simple_upper(c: str) -> str:
    up = c.upper()
    return c if len(up) != 1 or (c > "\x7f" and up <= "\x7f") else up


def fold(s: str) -> str:
    """Case-insensitive comparison of whole texts, character by character."""
    return s.upper() if s.isascii() else "".join(map(_simple_upper, s))


def _wordlike(c: str) -> bool:
    return c.isascii() and (c.isalnum() or c == "_")


def stands_alone(text: str, name: str, *, more: str = "", before: bool = True, after: bool = True) -> bool:
    """True when the name occurs and no word character (or one of `more`) touches it on the asked sides."""
    at = text.find(name)
    while at >= 0:
        end = at + len(name)
        left, right = text[at - 1 : at] if at else "", text[end : end + 1]
        if not (before and left and (_wordlike(left) or left in more)) and not (after and right and (_wordlike(right) or right in more)):
            return True
        at = text.find(name, at + 1)
    return False
