"""Keep whole admitted evidence groups when the inference planner measures a prompt."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from ..inference.errors import InferenceError

Json = dict[str, Any]


def fit_evidence(items: Sequence[Json], fits: Callable[[list[Json]], bool]) -> list[Json] | None:
    """Trim whole optional groups, dropping duplicate prose first and retaining the original labels."""
    by_id = {x["evidence"]["id"]: {"label": f"E{n}", **x} for n, x in enumerate(items, 1)}
    if not items or len(by_id) != len(items) or len({x["label"] for x in by_id.values()}) != len(items):
        return None
    neighbors: dict[str, set[str]] = {i: set() for i in by_id}
    mandatory = {next(iter(by_id))}
    for i, x in by_id.items():
        conflicts = set(x.get("conflicts_with", ()))
        links = set(x.get("support_needs") or ())
        packing_links = set(x.get("packing_links") or ())
        if (conflicts | packing_links) - by_id.keys() or (links and not links & by_id.keys()):
            return None
        if conflicts or x.get("required") is True:
            mandatory.add(i)
        for related in (conflicts | links | packing_links | set(x["evidence"].get("parents", ()))) & by_id.keys():
            neighbors[related].add(i)
            neighbors[i].add(related)
    groups: list[set[str]] = []
    seen: set[str] = set()
    required_text: set[str] = set()
    for root in by_id:
        if root in seen:
            continue
        group, pending = {root}, [root]
        while pending:
            more = neighbors[pending.pop()] - group
            group.update(more)
            pending.extend(more)
        seen.update(group)
        if group & mandatory:
            required_text.update(by_id[i]["text"] for i in group)
        else:
            groups.append(group)
    optional, duplicate = [], []
    for group in groups:
        texts = {by_id[i]["text"] for i in group}
        (duplicate if texts <= required_text else optional).append(group)
        required_text.update(texts)
    drop = optional + duplicate
    included = set(by_id)
    while True:
        kept = [v for i, v in by_id.items() if i in included]
        try:
            if fits(kept):
                return kept
        except InferenceError:
            return None
        if not drop:
            return None
        included.difference_update(drop.pop())
