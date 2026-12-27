"""Text and numbers as the legacy intake counted and read them.

Stored offsets, size limits and digests were made with UTF-16 lengths, JSON.parse, JSON.stringify and Number(). An existing store
has to stay readable, and the same export has to give the same bytes, so these rules are kept in one place.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

from ..core.canonical import MAX_SAFE, number, quote
from ..core.jsre import SPACE

#: \s inside a character class, for patterns that need the faster standard engine.
SPACE_CLASS = SPACE
#: What trim() removes. Python's strip() without an argument removes another set.
BLANKS = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_ASTRAL, _HALF = re.compile("[\U00010000-\U0010ffff]"), re.compile("[\ud800-\udfff]")


def trim(s: str) -> str:
    """Linear also for a very long run of blanks, unlike a pattern."""
    return s.strip(BLANKS)


def wide(s: str) -> str:
    """The text with one item for each UTF-16 unit, so that len(), slices and searches use legacy offsets. Only for work in memory."""
    if s.isascii() or not _ASTRAL.search(s):
        return s
    return _ASTRAL.sub(lambda m: chr(0xD7C0 + (ord(m[0]) >> 10)) + chr(0xDC00 + (ord(m[0]) & 0x3FF)), s)


def narrow(s: str) -> str:
    """Undoes wide(). A half without its partner stays as it is."""
    if s.isascii() or not _HALF.search(s):
        return s
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def units(s: str) -> int:
    """Length in UTF-16 units."""
    return len(s) if s.isascii() else len(s) + len(_ASTRAL.findall(s))


def decode_utf8(data: bytes) -> str:
    """Strict UTF-8. One byte order mark at the start is not text. Raises UnicodeDecodeError."""
    return data.decode("utf-8").removeprefix("\ufeff")


_RADIX = re.compile(r"0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+")
_DECIMAL = re.compile(r"[+-]?(?:Infinity|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")


def to_number(s: str | None) -> float:
    """Number(s). A missing value and other text give NaN, and blank text gives 0."""
    if s is None:
        return math.nan
    s = trim(s)
    if not s:
        return 0.0
    if _RADIX.fullmatch(s):
        try:
            return float(int(s, 0))
        except OverflowError:
            return math.inf
    return float(s) if _DECIMAL.fullmatch(s) else math.nan


def whole(n: float) -> int | None:
    """The number as an integer when it is one that a double holds exactly, or None."""
    return int(n) if math.isfinite(n) and n.is_integer() and abs(n) <= MAX_SAFE else None


def _integer(s: str) -> int | float:
    # A longer one is rounded to a double. Python also refuses to convert more than 4,300 digits.
    if len(s) < 16 or (len(s) < 18 and abs(int(s)) <= MAX_SAFE):
        return int(s)
    return float(s)


def _real(s: str) -> int | float:
    f = float(s)
    return int(f) if f.is_integer() and abs(f) <= MAX_SAFE else f


def _refused(_: str) -> Any:
    raise ValueError("not JSON")


_PARSER = json.JSONDecoder(parse_int=_integer, parse_float=_real, parse_constant=_refused)
_CHECKER = json.JSONDecoder(parse_int=str, parse_float=str, parse_constant=_refused)


def parse_json(text: str) -> Any:
    """JSON.parse. Raises ValueError, also for a depth that this runtime cannot read."""
    try:
        return _PARSER.decode(text)
    except RecursionError:
        raise ValueError("too deep") from None


_TOKEN = re.compile(
    r"""[ \t\n\r]*(?:([\[\]{},:])|("(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*")"""
    r"""|(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|true|false|null))"""
)
_OPENED = {"]": ("[", "first"), "}": ("{", "first key")}


def valid_json(text: str) -> bool:
    """Whether JSON.parse accepts the text."""
    try:
        _CHECKER.decode(text)
    except RecursionError:
        return _valid_deep(text)
    except ValueError:
        return False
    return True


def _valid_deep(text: str) -> bool:
    """The same without recursion. Depth is no error in JSON, and the legacy parser had no limit for it."""
    stack: list[str] = []
    want, at, end = "value", 0, len(text.rstrip(" \t\n\r"))
    while at < end:
        m = _TOKEN.match(text, at)
        if not m:
            return False
        at, mark, is_text = m.end(), m[1], m[2] is not None
        if mark in ("[", "{") and want in ("value", "first"):
            stack.append(mark)
            want = "first" if mark == "[" else "first key"
        elif mark in _OPENED and stack[-1:] == [_OPENED[mark][0]] and want in ("next", _OPENED[mark][1]):
            stack.pop()
            want = "next" if stack else "end"
        elif mark == "," and want == "next":
            want = "value" if stack[-1] == "[" else "key"
        elif mark == ":" and want == "colon":
            want = "value"
        elif is_text and want in ("key", "first key"):
            want = "colon"
        elif mark is None and want in ("value", "first"):
            want = "next" if stack else "end"
        else:
            return False
    return want == "end"


def stringify(v: Any) -> str:
    """JSON.stringify of a value that came from JSON: keys in their given order, but array indexes first."""
    if isinstance(v, Mapping):
        return "{" + ",".join(f"{quote(k)}:{stringify(v[k])}" for k in _own_order(list(v))) + "}"
    if isinstance(v, list | tuple):
        return "[" + ",".join(map(stringify, v)) + "]"
    if isinstance(v, str):
        return quote(v)
    if v is None or isinstance(v, bool):
        return "null" if v is None else "true" if v else "false"
    return "null" if isinstance(v, float) and not math.isfinite(v) else number(v)


def _own_order(keys: list[str]) -> list[str]:
    index = [k for k in keys if len(k) < 11 and k.isascii() and k.isdigit() and str(int(k)) == k and int(k) < 2**32 - 1]
    return sorted(index, key=int) + [k for k in keys if k not in index] if index else keys


def truthy(v: Any) -> bool:
    """An empty list or object counts as given. Only null, false, 0, NaN and empty text do not."""
    return bool(v) or isinstance(v, Mapping | list)

