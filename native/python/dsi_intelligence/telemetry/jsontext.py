"""JSON text read with the number rules of the legacy implementation.

`core.canonical.loads` keeps a long integer exact. The legacy one reads every number as a double, writes 1e20 as
100000000000000000000, and takes a digest over that. A stored line has to give the same value here.
"""

from __future__ import annotations

import json
from typing import Any

from ..core.canonical import MAX_SAFE


def _whole(s: str) -> int | float:
    if len(s) < 18 and abs(n := int(s)) <= MAX_SAFE:
        return n
    return float(s)


def _real(s: str) -> int | float:
    f = float(s)
    return int(f) if f.is_integer() and abs(f) <= MAX_SAFE else f


def _constant(_: str) -> Any:
    raise ValueError("not JSON")


_DECODER = json.JSONDecoder(parse_int=_whole, parse_float=_real, parse_constant=_constant)


def parse_json(text: str) -> Any:
    """Raises ValueError for text that is not JSON, also when it is nested too deeply to read."""
    try:
        return _DECODER.decode(text)
    except RecursionError:
        raise ValueError("nested too deeply") from None
