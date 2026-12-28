"""One family of role cases: how to make an input, and two answers to it that are written with different methods."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ...core.prng import Rng
from ..figures import ordered

Data = dict[str, Any]
Edge = tuple[str, str]


@dataclass(frozen=True)
class RoleFamily:
    """`make(rng, i)` gives input i. `reference` and `check` must agree on every input."""

    family: str
    role: str
    prompt: str
    format: Mapping[str, str]
    make: Callable[[Rng, int], Data]
    reference: Callable[[Data], Data]
    check: Callable[[Data], Data]


def some(r: Rng, xs: Sequence[str], count: int) -> list[str]:
    """This many of them, in text order."""
    return ordered(r.shuffle(xs)[:count])


def closure(start: Iterable[str], edges: Sequence[Sequence[str]]) -> set[str]:
    """Nodes reachable from the start, by repeated relaxation."""
    seen = set(start)
    grew = True
    while grew:
        grew = False
        for a, b in edges:
            if a in seen and b not in seen:
                seen.add(b)
                grew = True
    return seen


def matrix(nodes: Sequence[str], edges: Sequence[Sequence[str]]) -> dict[str, set[str]]:
    """The same, by a path matrix."""
    paths = {a: {b for x, b in edges if x == a} for a in nodes}
    for k in nodes:
        for a in nodes:
            if k in paths[a]:
                paths[a] |= paths[k]
    return paths
