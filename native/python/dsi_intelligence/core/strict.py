"""The reader for new documents and messages. It refuses everything that two languages could read in different ways.

`canonical.loads` stays for stored documents of the legacy implementation, which wrote some of these forms.
"""

from __future__ import annotations

import json
import re
from typing import Any, NoReturn

from .canonical import MAX_SAFE
from .errors import DsiError, fail

MAX_DEPTH = 64
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_BRACKET = re.compile(r"[\[\]{}]")


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        fail("usage", "duplicate_name")
    return out


def _number(text: str) -> int | float:
    digits = re.sub("[^0-9]", "", re.split("[eE]", text)[0]).strip("0")
    value = float(text)
    if value in (float("inf"), float("-inf")) or (value == 0 and digits):
        fail("usage", "number_out_of_range")
    if value.is_integer() and abs(value) > MAX_SAFE:
        fail("usage", "unsafe_integer")
    if len(digits) > 17:
        fail("usage", "inexact_number")
    return int(value) if value.is_integer() else value


def _constant(_: str) -> NoReturn:
    fail("usage", "malformed_json")


def _depth(text: str) -> int:
    deepest = level = 0
    for m in _BRACKET.finditer(_STRING.sub("", text)):
        level += 1 if m[0] in "[{" else -1
        deepest = max(deepest, level)
    return deepest


def parse(data: bytes) -> Any:
    if data.startswith(b"\xef\xbb\xbf"):
        fail("usage", "byte_order_mark")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise DsiError("usage", "invalid_utf8") from None
    # Checked before parsing, because the parser recurses.
    if _depth(text) > MAX_DEPTH:
        fail("usage", "nested_too_deep")
    try:
        value = json.loads(text, object_pairs_hook=_object, parse_int=_number, parse_float=_number, parse_constant=_constant)
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise DsiError("usage", "lone_surrogate") from None
    except json.JSONDecodeError:
        raise DsiError("usage", "malformed_json") from None
    return value
