"""Canonical JSON and digests, byte for byte as in the frozen JavaScript reference (`src/lib/canonical.mjs`).

`loads()` reads new documents by the rules of `migration/contracts/README.md` and refuses everything that two languages could
read in different ways. `canonical()` is wider, because old digests have to stay the same: it still writes a lone surrogate and a
large double. A message between processes gets the strict rules on both ways (`wire/`).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

MAX_SAFE = 2**53 - 1
MAX_DEPTH = 64
_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
_SPECIAL = re.compile('["\\\\\x00-\x1f\ud800-\udfff]')
_INDEX = re.compile(r"(?:0|[1-9][0-9]*)\Z", re.ASCII)


class CanonicalError(TypeError):
    """The value has no canonical form. The message holds a stable code and never the value."""


def well_joined(text: str) -> str:
    """Joins surrogate pairs that stand apart, because the reference works on UTF-16 units."""
    if not any("\ud800" <= c <= "\udfff" for c in text):
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def order(text: str) -> bytes:
    """Sort key for UTF-16 code-unit order. Python's own order differs above U+FFFF."""
    return text.encode("utf-16-be", "surrogatepass")


def quote(text: str) -> str:
    return '"' + _SPECIAL.sub(lambda m: _ESCAPES.get(m[0]) or f"\\u{ord(m[0]):04x}", well_joined(text)) + '"'


def number(value: int | float) -> str:
    """The shortest text that reads back as the same double, in the notation of ECMAScript."""
    if isinstance(value, int):
        if abs(value) > MAX_SAFE:
            raise CanonicalError("unsafe_integer")
        return str(value)
    if not math.isfinite(value):
        raise CanonicalError("non_finite_number")
    if value == 0:
        return "0"
    sign, mantissa = ("-" if value < 0 else ""), repr(abs(value))
    body, _, exponent = mantissa.partition("e")
    whole, _, fraction = body.partition(".")
    digits = (whole + fraction).lstrip("0")
    point = len(whole) + int(exponent or 0) - (len(whole + fraction) - len(digits))
    digits = digits.rstrip("0")
    n = len(digits)
    if n <= point <= 21:
        return sign + digits + "0" * (point - n)
    if 0 < point <= 21:
        return sign + digits[:point] + "." + digits[point:]
    if -6 < point <= 0:
        return sign + "0." + "0" * -point + digits
    e = point - 1
    return f"{sign}{digits[0]}{'.' + digits[1:] if n > 1 else ''}e{'+' if e >= 0 else '-'}{abs(e)}"


def _scalar(value: Any) -> str | None:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, int | float):
        return number(value)
    return None


def _keys(value: Mapping[Any, Any]) -> list[str]:
    keys = list(value)
    if not all(isinstance(k, str) for k in keys):
        raise CanonicalError("key_is_not_text")
    if len({well_joined(k) for k in keys}) != len(keys):
        raise CanonicalError("duplicate_key")
    return keys


def canonical(value: Any) -> str:
    """Deterministic JSON: sorted keys and no white space. It raises on everything JSON cannot hold."""
    text = _scalar(value)
    if text is not None:
        return text
    if isinstance(value, list | tuple):
        return "[" + ",".join(map(canonical, value)) + "]"
    if isinstance(value, Mapping):
        return "{" + ",".join(f"{quote(k)}:{canonical(value[k])}" for k in sorted(_keys(value), key=order)) + "}"
    raise CanonicalError("unsupported_type")


def sha256(data: bytes | str) -> str:
    """SHA-256 as hexadecimal text. Text is read as UTF-8; a lone surrogate becomes U+FFFD, as in the reference."""
    if isinstance(data, str):
        data = re.sub("[\ud800-\udfff]", "\ufffd", well_joined(data)).encode()
    return hashlib.sha256(data).hexdigest()


def digest(value: Any) -> str:
    return sha256(canonical(value))


def same(a: Any, b: Any) -> bool:
    """Equality of JSON values. `==` is not enough, because Python says that True == 1."""
    return canonical(a) == canonical(b)


def _object_order(value: Mapping[str, Any]) -> list[str]:
    """Order in which the reference lists an object's keys: array indexes first, then insertion order."""
    keys = _keys(value)
    index = [k for k in keys if _INDEX.match(k) and int(k) < 2**32 - 1]
    known = set(index)
    return sorted(index, key=int) + [k for k in keys if k not in known]


def _indented(value: Any, step: int, depth: int) -> str:
    text = _scalar(value)
    if text is not None:
        return text
    inner, outer = "\n" + " " * (step * (depth + 1)), "\n" + " " * (step * depth)
    if isinstance(value, list | tuple):
        return "[" + inner + ("," + inner).join(_indented(v, step, depth + 1) for v in value) + outer + "]" if value else "[]"
    if isinstance(value, Mapping):
        rows = [f"{quote(k)}: {_indented(value[k], step, depth + 1)}" for k in _object_order(value)]
        return "{" + inner + ("," + inner).join(rows) + outer + "}" if rows else "{}"
    raise CanonicalError("unsupported_type")


def indented(value: Any, step: int = 1) -> str:
    """Indented JSON that keeps the order of the keys, as `JSON.stringify(value, null, step)` does."""
    return _indented(value, step, 0)


def _sorted(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _sorted(value[k]) for k in sorted(_keys(value), key=order)}
    return [_sorted(v) for v in value] if isinstance(value, list | tuple) else value


def pretty(value: Any) -> str:
    """Key-sorted, indented JSON for files that people review in Git."""
    return indented(_sorted(value), 2) + "\n"


def _pairs(pairs: Iterable[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise CanonicalError("duplicate_name")
        out[key] = value
    return out


def _number(text: str) -> int | float:
    digits = re.split("[eE]", text)[0].replace("-", "").replace(".", "").strip("0")
    value = float(text)
    if not math.isfinite(value) or (value == 0 and digits):
        raise CanonicalError("number_out_of_range")
    if value.is_integer():
        if abs(value) > MAX_SAFE:
            raise CanonicalError("unsafe_integer")
        if len(digits) > 17:
            raise CanonicalError("inexact_number")
        return int(value)
    if len(digits) > 17:
        raise CanonicalError("inexact_number")
    return value


def _constant(_: str) -> Any:
    raise CanonicalError("malformed_json")


def _look(value: Any) -> None:
    """Depth and lone surrogates, without recursion."""
    level, rest = 0, [value]
    while rest:
        inner: list[Any] = []
        for v in rest:
            if isinstance(v, str) and any("\ud800" <= c <= "\udfff" for c in v):
                raise CanonicalError("lone_surrogate")
            if isinstance(v, dict):
                inner += [*v, *v.values()]
            elif isinstance(v, list):
                inner += v
            else:
                continue
            if level >= MAX_DEPTH:
                raise CanonicalError("nested_too_deep")
        level, rest = level + 1, inner


def loads(data: bytes | str, *, max_bytes: int = 64 * 1024 * 1024) -> Any:
    """Reads one JSON document strictly. Every failure is a CanonicalError with a stable code."""
    if len(data) > max_bytes:
        raise CanonicalError("document_too_large")
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        if text.startswith("\ufeff"):
            raise CanonicalError("byte_order_mark")
        value = json.loads(text, object_pairs_hook=_pairs, parse_int=_number, parse_float=_number, parse_constant=_constant)
    except UnicodeDecodeError:
        raise CanonicalError("invalid_utf8") from None
    except RecursionError:
        raise CanonicalError("nested_too_deep") from None
    except json.JSONDecodeError:
        raise CanonicalError("malformed_json") from None
    _look(value)
    return value


def is_digest(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def seal(body: Mapping[str, Any]) -> dict[str, Any]:
    """Adds `digest` over every other field. It shows that nothing changed since. It is not a signature."""
    rest = {k: v for k, v in body.items() if k != "digest"}
    return {**rest, "digest": digest(rest)}


def sealed(value: Any) -> bool:
    if not isinstance(value, Mapping) or not is_digest(value.get("digest")):
        return False
    try:
        return digest({k: v for k, v in value.items() if k != "digest"}) == value["digest"]
    except CanonicalError:
        return False
