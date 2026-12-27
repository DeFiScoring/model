"""Small readers for JSON values that are shared by the modules of this folder."""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from ..core.canonical import MAX_SAFE, digest, number
from ..core.exact import exact

MISSING: Any = type("Missing", (), {"__repr__": lambda _: "MISSING", "__bool__": lambda _: False})()
ZERO, ONE = Fraction(0), Fraction(1)


def get(value: Any, *path: str) -> Any:
    """The value under a path of keys, or MISSING. A null value stays None, because it says something else."""
    for key in path:
        if not isinstance(value, Mapping) or key not in value:
            return MISSING
        value = value[key]
    return value


def known(value: Any, *path: str) -> Any:
    """As `get`, for the cases in which an absent value and null mean the same."""
    found = get(value, *path)
    return None if found is MISSING else found


def whole(value: Any, least: int = 0) -> bool:
    """A whole number that JSON can hold. True is not 1 here."""
    return isinstance(value, int | float) and not isinstance(value, bool) and value == value // 1 and least <= value <= MAX_SAFE


def keys(value: Any) -> list[str]:
    """Keys in the order of the JavaScript reference: whole numbers first. Reports that list problems depend on it. Other values have none."""
    if not isinstance(value, Mapping):
        return []
    index = [k for k in value if k.isascii() and k.isdigit() and str(int(k)) == k and int(k) < 2**32 - 1]
    return sorted(index, key=int) + [k for k in value if k not in set(index)]


def total(values: Any) -> Fraction:
    return sum((exact(v) for v in values), ZERO)


def digest_or_none(value: Any) -> str | None:
    return None if value is MISSING else digest(value)


def shown(value: Any) -> str:
    """A scalar as text for a counterexample, as the reference writes it. Other values are only named."""
    if isinstance(value, str):
        return value
    if value is None or value is MISSING:
        return "undefined" if value is MISSING else "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return number(value) if isinstance(value, int | float) else "[object Object]"
