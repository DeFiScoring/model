"""Independent references for a replaced chain and for revised observations."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import order

Header = Mapping[str, Any]


def fork_state(*, stored: Sequence[Header], source: Callable[[int], Header | None], head: int, finalized: int) -> dict[str, Any]:
    """Compares the headers that we hold with the chain that a source serves now, height by height.

    A height that the source no longer has also counts: then its head moved down.
    """
    first: int | None = None
    ancestor: int | None = None
    for held in stored:
        height = held["number"]
        now = None if height > head else source(height)
        if height <= head and now is None:
            return {"kind": "unknown", "reason": "source_has_no_header", "at": height}
        if now is not None and now["hash"] == held["hash"]:
            if first is not None:
                return {"kind": "unknown", "reason": "source_contradicts_itself", "at": height}
            ancestor = height
        elif first is None:
            first = height
    if first is None:
        return {"kind": "same", "ancestor": ancestor}
    if ancestor is None:
        return {"kind": "unknown", "reason": "older_than_held", "at": stored[0]["number"]}
    return {"kind": "finalized_replaced" if first <= finalized else "replaced", "ancestor": ancestor, "first_replaced": first}


def _by_revision(seen: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    top = max(d["revision"] for d in seen)
    values = {d["value"] for d in seen if d["revision"] == top}
    return {"status": "conflict"} if len(values) > 1 else {"status": "known", "value": values.pop()}


def current(deliveries: Sequence[Mapping[str, Any]], by: int) -> dict[str, Any]:
    """The value in force at a time, from deliveries with `value`, `known` and, where the source has one, `revision`.

    With a revision the answer does not depend on the order of delivery. Without one, some histories have two readings:
    a value that comes back after a change (a real reversal, or an old page that arrived late), and two values that
    became known at the same time.
    """
    seen = [d for d in deliveries if d["known"] <= by]
    if not seen:
        return {"status": "missing"}
    numbered = [d for d in seen if d.get("revision") is not None]
    if len(numbered) == len(seen):
        return _by_revision(seen)
    readings = sorted({d["value"] for d in seen}, key=order)
    if len(readings) == 1:
        return {"status": "known", "value": readings[0]}
    at: dict[int, set[str]] = {}
    for d in seen:
        at.setdefault(d["known"], set()).add(d["value"])
    if numbered or any(len(values) > 1 for values in at.values()):  # numbered and other deliveries have no common order
        return {"status": "ambiguous", "readings": readings}
    steps = [next(iter(at[known])) for known in sorted(at)]
    changes = [value for i, value in enumerate(steps) if i == 0 or value != steps[i - 1]]
    if len(set(changes)) != len(changes):
        return {"status": "ambiguous", "readings": readings}
    return {"status": "known", "value": changes[-1]}
