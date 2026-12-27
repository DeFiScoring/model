"""Canonical JSON and digests. Every digest in DSI is over these bytes, which equal those of the legacy implementation."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from typing import Any

MAX_SAFE = 2**53 - 1
_ESCAPE = re.compile("[\\x00-\\x1f\"\\\\\ud800-\udfff]")
_SHORT = {"\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r", '"': '\\"', "\\": "\\\\"}


def u16(s: str) -> bytes:
    """Sort key for UTF-16 code-unit order. Python compares code points, which differs above U+FFFF."""
    return s.encode("utf-16-be", "surrogatepass")


def u16len(s: str) -> int:
    """String length in UTF-16 code units, as contracts and stored offsets count it."""
    return len(s) + sum(1 for c in s if c > "\uffff")


def compare(a: Any, b: Any) -> int:
    """Code-unit order for strings, numeric order otherwise."""
    if isinstance(a, str) and isinstance(b, str):
        a, b = u16(a), u16(b)
    return -1 if a < b else 1 if a > b else 0


def sha256(data: bytes | str) -> str:
    """Text is hashed as UTF-8. A lone surrogate becomes U+FFFD, as in the legacy implementation."""
    return hashlib.sha256(utf8(data) if isinstance(data, str) else data).hexdigest()


def utf8(s: str) -> bytes:
    try:
        return s.encode("utf-8")
    except UnicodeEncodeError:
        return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")


def quote(s: str) -> str:
    """JSON string without escapes that are not needed."""
    # Two halves of one character are one character, however they were joined.
    if _ESCAPE.search(s) is None:
        return f'"{s}"'
    s = s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
    return '"' + _ESCAPE.sub(lambda m: _SHORT.get(m[0]) or f"\\u{ord(m[0]):04x}", s) + '"'


def number(v: int | float) -> str:
    """ECMAScript spelling of a number. An integer that a double cannot hold exactly is refused, not rounded."""
    if isinstance(v, int):
        if abs(v) > MAX_SAFE:
            raise TypeError("canonical: integer outside the interoperable range")
        return str(v)
    if not math.isfinite(v):
        raise TypeError("canonical: non-finite number")
    if v == 0:
        return "0"
    sign, digits, exp = "-" if v < 0 else "", *_shortest(abs(v))
    k, n = len(digits), exp
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return f"{sign}{digits[:n]}.{digits[n:]}"
    if -6 < n <= 0:
        return f"{sign}0.{'0' * -n}{digits}"
    e = f"e{'+' if n > 0 else '-'}{abs(n - 1)}"
    return f"{sign}{digits[0]}{'.' + digits[1:] if k > 1 else ''}{e}"


def _shortest(v: float) -> tuple[str, int]:
    """Shortest digits that read back as v, and the position of the decimal point."""
    mantissa, _, exp = repr(v).partition("e")
    whole, _, frac = mantissa.partition(".")
    digits, point = whole + frac, len(whole) + int(exp or 0)
    stripped = digits.lstrip("0")
    point -= len(digits) - len(stripped)
    return stripped.rstrip("0") or "0", point


def canonical(value: Any) -> str:
    """Deterministic JSON: sorted keys, no whitespace. Raises on values that JSON would silently drop or change."""
    out: list[str] = []
    _write(value, out)
    return "".join(out)


def _write(v: Any, out: list[str]) -> None:
    if v is None:
        out.append("null")
    elif v is True:
        out.append("true")
    elif v is False:
        out.append("false")
    elif isinstance(v, str):
        out.append(quote(v))
    elif isinstance(v, int | float):
        out.append(number(v))
    elif isinstance(v, list | tuple):
        out.append("[")
        for i, x in enumerate(v):
            if i:
                out.append(",")
            _write(x, out)
        out.append("]")
    elif isinstance(v, Mapping):
        out.append("{")
        for i, k in enumerate(_keys(v)):
            out.append(f"{',' if i else ''}{quote(k)}:")
            _write(v[k], out)
        out.append("}")
    else:
        raise TypeError(f"canonical: unsupported {type(v).__name__}")


def _keys(v: Mapping[str, Any]) -> list[str]:
    if not all(isinstance(k, str) for k in v):
        raise TypeError("canonical: only text keys")
    return sorted(v, key=u16)


def digest(value: Any) -> str:
    return sha256(canonical(value))


def pretty(value: Any) -> str:
    """Key-sorted, indented JSON for files that people review in Git."""
    return _indent(value, "") + "\n"


def _index_first(keys: list[str]) -> list[str]:
    """The legacy form lists keys that look like an array index first, in numeric order."""
    index = [k for k in keys if k.isascii() and k.isdigit() and str(int(k)) == k and int(k) < 2**32 - 1]
    return sorted(index, key=int) + [k for k in keys if k not in index] if index else keys


def _indent(v: Any, pad: str) -> str:
    more = pad + "  "
    if isinstance(v, Mapping) and v:
        return "{\n" + ",\n".join(f"{more}{quote(k)}: {_indent(v[k], more)}" for k in _index_first(_keys(v))) + f"\n{pad}}}"
    if isinstance(v, list | tuple) and v:
        return "[\n" + ",\n".join(more + _indent(x, more) for x in v) + f"\n{pad}]"
    return canonical(v)


def loads(text: str | bytes) -> Any:
    """Reads a stored document as the legacy implementation did: every number is a double, and 1.0 is the integer 1.

    NaN and Infinity are refused. New documents go through `strict.parse`, which refuses what two languages read differently.
    """

    def real(s: str) -> int | float:
        f = float(s)
        return int(f) if f.is_integer() and abs(f) <= MAX_SAFE else f

    def constant(_: str) -> Any:
        raise ValueError("not JSON")

    try:
        return json.loads(text, parse_float=real, parse_int=real, parse_constant=constant)
    except RecursionError:
        raise ValueError("nested too deep") from None
