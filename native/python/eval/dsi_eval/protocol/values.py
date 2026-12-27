"""Careful reading of untrusted JSON values.

Python says that True == 1, hides a missing key behind None, and rounds ties to even. The guards of this
package must not depend on any of the three.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, TypeGuard, cast

from ..core.canonical import MAX_SAFE, loads, order
from ..core.errors import ROOT
from ..core.exact import fixed, from_double

DATA: Final = ROOT / "evaluation" / "protocol"  # the committed data files stay where they are


class _Missing:
    def __repr__(self) -> str:
        return "undefined"

    def __bool__(self) -> bool:
        return False


MISSING: Final = _Missing()


def own(value: Any, key: Any) -> Any:
    """The field of an object, or MISSING. A field that holds null gives None."""
    return value.get(key, MISSING) if isinstance(value, Mapping) and isinstance(key, str) else MISSING


def get(value: Any, *path: str | int) -> Any:
    """The value behind this path, or None when any part is absent."""
    for key in path:
        if isinstance(key, int):
            value = value[key] if is_list(value) and -len(value) <= key < len(value) else None
        else:
            value = value.get(key) if isinstance(value, Mapping) else None
    return value


def is_list(value: Any) -> TypeGuard[Sequence[Any]]:
    return isinstance(value, list | tuple)


def is_number(value: Any) -> TypeGuard[float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def is_count(value: Any, least: int = 0) -> TypeGuard[int]:
    """A whole number from `least` up to 2**53 - 1. A truth value is not a count."""
    return isinstance(value, int) and not isinstance(value, bool) and least <= value <= MAX_SAFE


def equal(a: Any, b: Any) -> bool:
    """Equality of two scalars that keeps true and 1 apart. Lists and objects are equal only to themselves."""
    if a is b:
        return True
    if is_number(a) and is_number(b):
        return bool(a == b)
    return isinstance(a, str) and isinstance(b, str) and a == b


def among(value: Any, options: Iterable[Any]) -> bool:
    return any(equal(value, o) for o in options)


def exactly(value: Any, keys: Iterable[str]) -> bool:
    """An object with these fields and no other."""
    return isinstance(value, Mapping) and set(value) == set(keys)


def text(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and value != ""


def show(value: Any) -> str:
    """A label inside a problem code. A value that is not a scalar is not repeated."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value) if isinstance(value, str | int | float | _Missing) else "[object Object]"


def in_order(items: Iterable[str]) -> list[str]:
    return sorted(items, key=order)


def decimals(value: float, places: int) -> float:
    """Rounds the exact value of a double, ties up. Python's round() sends ties to the even neighbour."""
    return float(fixed(from_double(value), places)) if math.isfinite(value) else value


def units(value: str) -> int:
    """Length in UTF-16 units, in which every limit of the protocol is written."""
    return len(value) if value.isascii() else len(order(value)) // 2


def read(name: str) -> dict[str, Any]:
    """One committed data file of the protocol."""
    path: Path = DATA / name
    return cast(dict[str, Any], loads(path.read_bytes()))
