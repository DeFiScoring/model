"""Keep whole admitted evidence groups when the inference planner measures a prompt."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from ..inference.errors import InferenceError

Json = dict[str, Any]


def fit_evidence(items: Sequence[Json], fits: Callable[[list[Json]], bool]) -> list[Json] | None:
    """Trim lower-ranked groups as a prefix and never split conflicts or their required links."""
    by_id = {x["evidence"]["id"]: x for x in items}
    if not items or len(by_id) != len(items):
        return None
    neighbors: dict[str, set[str]] = {i: set() for i in by_id}
    mandatory = {next(iter(by_id))}
    for i, x in by_id.items():
        conflicts = set(x.get("conflicts_with", ()))
        links = set(x.get("support_needs") or ())
        if conflicts - by_id.keys() or (links and not links & by_id.keys()):
            return None
        if conflicts or x.get("required") is True:
            mandatory.add(i)
        for related in (conflicts | links | set(x["evidence"].get("parents", ()))) & by_id.keys():
            neighbors[related].add(i)
            neighbors[i].add(related)
    groups: list[set[str]] = []
    seen: set[str] = set()
    for root in by_id:
        if root in seen:
            continue
        group, pending = {root}, [root]
        while pending:
            more = neighbors[pending.pop()] - group
            group.update(more)
            pending.extend(more)
        seen.update(group)
        if not group & mandatory:
            groups.append(group)
    included = set(by_id)
    while True:
        kept = [{**x, "label": f"E{n}"} for n, x in enumerate((v for i, v in by_id.items() if i in included), 1)]
        try:
            if fits(kept):
                return kept
        except InferenceError:
            return None
        if not groups:
            return None
        included.difference_update(groups.pop())
