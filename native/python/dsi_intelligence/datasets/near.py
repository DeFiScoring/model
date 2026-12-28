"""Finds texts that are nearly the same, so that copies do not end up on both sides of a split.

Two texts are near duplicates when most five-word runs of the shorter one also stand in the longer one. An excerpt of a long
document counts too. Numbers are compared as "a number", because a copied template with other figures still gives an answer away.
The search is exact: it uses an index only to skip pairs that cannot reach the limit.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from itertools import pairwise

from ..core.canonical import u16
from ..core.errors import refuse
from ..core.kit import is_int, normalize_text

RUN = 5
#: Share of the runs of the shorter text, in percent. Chosen on the synthetic fixtures of the tests, and not on real research.
LIMIT = 60
_WORD, _NUMBER = re.compile(r"\w+"), re.compile(r"\d[\d_]*")


def _words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKC", normalize_text(text)).casefold()
    return ["#" if w[0].isdigit() else _NUMBER.sub("#", w) for w in _WORD.findall(plain)]


def runs_of(text: str) -> frozenset[str]:
    """The five-word runs of a text. A shorter text is one run, so it only matches its own words."""
    ws = _words(text)
    if len(ws) <= RUN:
        return frozenset([" ".join(ws)]) if ws else frozenset()
    return frozenset(" ".join(ws[i : i + RUN]) for i in range(len(ws) - RUN + 1))


def near_duplicates(texts: Mapping[str, str], *, limit: int = LIMIT) -> list[tuple[str, str, int]]:
    """[(ID, ID, shared runs in percent of the shorter text)], in a fixed order. The chain of all texts with the same runs is one row."""
    if not is_int(limit, 1) or limit > 100:
        refuse("near_limit", "1 to 100 percent")
    of: dict[frozenset[str], list[str]] = {}
    for i in sorted(texts, key=u16):
        if runs := runs_of(texts[i]):
            of.setdefault(runs, []).append(i)
    out = [(a, b, 100) for ids in of.values() for a, b in pairwise(ids)]
    df = Counter(r for runs in of for r in runs)
    sets = sorted(of, key=lambda runs: (len(runs), u16(of[runs][0])))
    holders: dict[str, list[int]] = {}
    for n, runs in enumerate(sets):
        for r in runs:
            holders.setdefault(r, []).append(n)
    for n, small in enumerate(sets):
        need = -(-limit * len(small) // 100)
        # A longer text that shares `need` runs has to hold one of these. The rarest come first, so the lists are short.
        rarest = sorted(small, key=lambda r: (df[r], r))[: len(small) - need + 1]
        for m in sorted({m for r in rarest for m in holders[r] if m > n}):
            if (shared := len(small & sets[m])) >= need:
                a, b = sorted((of[small][0], of[sets[m]][0]), key=u16)
                out.append((a, b, 100 * shared // len(small)))
    return sorted(out, key=lambda x: (u16(x[0]), u16(x[1])))
