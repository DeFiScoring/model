"""Which sources are one origin? Copies must not count as independent support."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from ..core.canonical import u16


def _origins(sources: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Source ID -> name of its origin.

    Sources of one upstream group are one origin. So are sources with the same bytes, whatever group somebody wrote down
    for them, and everything that such a copy connects.
    """
    up: dict[str, str] = {}
    first: dict[str, str] = {}

    def root(x: str) -> str:
        while x in up:
            x = up[x]
        return x

    sources = list(sources)
    for s in sources:
        group = s["upstream_group"]
        a, b = root(group), root(first.get(s["digest"], group))
        first[s["digest"]] = group
        # The smaller name wins, so the order of the sources does not matter.
        if a != b:
            small, large = sorted((a, b), key=u16)
            up[large] = small
    return {s["id"]: root(s["upstream_group"]) for s in sources}


def visible_origins(sources: Iterable[Mapping[str, Any]], shown: Collection[str]) -> dict[str, str]:
    """The same groups, each named after one that the reader can see. A copy that is gone still connects its groups.

    shown: the IDs of the sources that the reader can see.
    """
    sources = list(sources)
    every, name = _origins(sources), {}
    for s in sources:
        if s["id"] in shown:
            origin, group = every[s["id"]], s["upstream_group"]
            if origin not in name or u16(group) < u16(name[origin]):
                name[origin] = group
    return {i: name[every[i]] for i in shown}
