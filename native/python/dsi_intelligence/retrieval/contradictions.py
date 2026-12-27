"""Points at passages that may contradict each other.

It compares wording only and decides nothing: a hint is no evidence, and the absence of a hint does not mean that two
passages agree.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.canonical import u16
from ..core.jsre import js
from ..core.kit import trim
from .rank import words
from .text import ignoring_case

_NOT = frozenset(("not", "never", "no", "cannot", "without"))
_NUMBER = js(r"(?<![\p{L}\p{N}_.-])\d[\d,]*(?:\.\d+)?(?:\s?%|\p{L}{1,5})?(?![\p{L}\p{N}_-])", "u")
_SENTENCE_END, _CONTRACTION = js(r"(?<=[.!?])\s+|\n+"), ignoring_case(r"n['\u2019]t\b")
_COMMA_OR_SPACE, _RAW_WORD = js(r"[,\s]"), js(r"[\p{L}]+", "u")
_MOST_SENTENCES, _FEWEST_WORDS = 200, 4


@dataclass(slots=True, frozen=True)
class _Sentence:
    numbers: tuple[str, ...]
    negated: bool
    bag: frozenset[str]


def _features(text: str) -> list[_Sentence]:
    out = []
    parts = [s for s in _SENTENCE_END.split(_CONTRACTION.sub(" not", text)) if trim(s)]
    for s in parts[:_MOST_SENTENCES]:
        bag = frozenset(w for w in words(_NUMBER.sub(" ", s)) if w not in _NOT)
        if len(bag) >= _FEWEST_WORDS:
            numbers = tuple(_COMMA_OR_SPACE.sub("", n) for n in _NUMBER.findall(s))
            out.append(_Sentence(numbers, any(w in _NOT for w in _RAW_WORD.findall(s.lower())), bag))
    return out


def _alike(a: frozenset[str], b: frozenset[str], similarity: float) -> bool:
    small, both = min(len(a), len(b)), len(a) + len(b)
    # Even if every word of the shorter sentence were shared, it would not be enough. This saves most comparisons.
    if small / (both - small) < similarity:
        return False
    n = len(a & b)
    return n / (both - n) >= similarity


def _kinds(one: Sequence[_Sentence], other: Sequence[_Sentence], similarity: float) -> set[str]:
    kinds: set[str] = set()
    for a in one:
        for b in other:
            if a.negated != b.negated:
                kind = "negation"
            elif a.numbers and b.numbers and " ".join(a.numbers) != " ".join(b.numbers):
                kind = "number"
            else:
                continue
            if kind not in kinds and _alike(a.bag, b.bag, similarity):
                kinds.add(kind)
        if len(kinds) == 2:
            break
    return kinds


def possible_conflicts(passages: Sequence[Mapping[str, Any]], *, similarity: float = 0.7) -> list[dict[str, Any]]:
    """Two sentences about the same thing with other numbers, or with and without a negation.

    passages: [{id, text}]. Returns [{ids, kind}], at most one entry for each pair and kind.
    """
    every = [(p["id"], _features(p["text"])) for p in passages]
    out = []
    for i, (a, one) in enumerate(every):
        for b, other in every[i + 1 :]:
            out += [{"ids": sorted((a, b), key=u16), "kind": kind} for kind in sorted(_kinds(one, other, similarity))]
    return out
