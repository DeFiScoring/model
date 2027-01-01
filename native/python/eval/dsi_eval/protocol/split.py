"""Assigns candidate cases to development or heldout BEFORE any retrieval index is built.

Cases that resemble each other, or share a family, root cause or lineage, form one component and always move
together. A component that spans the time cutoff is excluded rather than cut in two.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import order
from ..core.times import utc_ms
from .contamination import features, resemblance, scan
from .values import own, text

Case = Mapping[str, Any]


def components(cases: Sequence[Case]) -> list[list[Case]]:
    """Groups of linked cases, in the order of their ids."""
    parent = list(range(len(cases)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    known = [features(c) for c in cases]
    for i in range(len(cases)):
        for j in range(i + 1, len(cases)):
            if find(i) != find(j) and resemblance(known[i], known[j]):
                parent[find(i)] = find(j)
    groups: dict[int, list[Case]] = {}
    for i, case in enumerate(cases):
        groups.setdefault(find(i), []).append(case)
    ordered = [sorted(group, key=lambda c: order(c["id"])) for group in groups.values()]
    return sorted(ordered, key=lambda group: order(group[0]["id"]))


def _side(group: Sequence[Case], cutoff: int) -> str:
    times = [utc_ms(own(c, "as_of")) for c in group]
    known = [t for t in times if t is not None]
    if len(known) != len(times):
        return "excluded"
    if all(t > cutoff for t in known):
        return "heldout"
    return "development" if all(t <= cutoff for t in known) else "excluded"


def assign_splits(cases: Sequence[Case], *, cutoff: str) -> dict[str, Any]:
    """Everything after `cutoff` is heldout, everything at or before it development. Returns the assignment and a scan of it."""
    at = utc_ms(cutoff)
    if at is None:
        raise TypeError("cutoff must be a UTC timestamp")
    if not all(text(own(c, k)) for c in cases for k in ("id", "family", "root_cause", "lineage", "text")):
        raise TypeError("a case is incomplete")
    if len({c["id"] for c in cases}) != len(cases):
        raise TypeError("duplicate case id")
    assignment = {c["id"]: _side(group, at) for group in components(cases) for c in group}
    kept = [{**c, "split": assignment[c["id"]]} for c in cases if assignment[c["id"]] != "excluded"]
    return {"assignment": assignment, "scan": scan(cases=kept)}
