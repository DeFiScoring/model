"""The two forms of a case family. The families themselves hold answers and live in `eval-answers/`."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.prng import Rng

Json = dict[str, Any]


@dataclass(frozen=True, kw_only=True)
class Family:
    """Cases with one root cause.

    `reference` and `check` compute the answer in two separately written ways. Do not let one call the other, and do
    not move a calculation that both need into a shared helper: their agreement is the evidence for the answer.
    """

    family: str
    root_cause: str
    count: int
    difficulty: Sequence[int]
    as_of: str
    prompt: str
    format: Mapping[str, str]
    make: Callable[[Rng, int], Json]
    reference: Callable[[Json], Json]
    check: Callable[[Json], Json]
    mandatory: bool = False
    kind: str | None = None


@dataclass(frozen=True, kw_only=True)
class Repair:
    """A code repair case. The files and tests are JavaScript text: task data, executed only by `exec`."""

    kind: str
    family: str
    root_cause: str
    difficulty: int
    issue: str
    files: Mapping[str, str]
    reference: Mapping[str, str]
    imports: str
    f2p: Mapping[str, str]
    p2p: Mapping[str, str]
