"""Small value rules that the dossier and the graph share."""

from __future__ import annotations

import math
from collections.abc import Container, Iterable

from ..core.canonical import u16, u16len
from ..core.jsre import js
from ..core.times import utc_ms

ID = js(r"^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$")
NETWORK = js(r"^[-a-z0-9]{3,8}:[-_a-zA-Z0-9]{1,32}$")


def ms(value: object) -> float:
    """Milliseconds of a timestamp, or NaN. Every comparison with NaN is false, so a bad date never passes a check."""
    t = utc_ms(value)
    return math.nan if t is None else t


def is_id(x: object) -> bool:
    return isinstance(x, str) and len(x) <= 128 and ID.search(x) is not None


def is_network(x: object) -> bool:
    return isinstance(x, str) and NETWORK.search(x) is not None


def is_label(x: object) -> bool:
    return isinstance(x, str) and 0 < u16len(x) <= 200


def is_scalar(x: object) -> bool:
    return isinstance(x, str | int | float)


def known(ids: Container[str], x: object) -> bool:
    """Whether x is one of these IDs. Input that is not checked yet can hold a list where an ID belongs."""
    return isinstance(x, str) and x in ids


def sorted_ids(ids: Iterable[str]) -> list[str]:
    """Each ID once, in code-unit order."""
    return sorted(set(ids), key=u16)
