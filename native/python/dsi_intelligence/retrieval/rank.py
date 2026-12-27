"""Ranking arms over one pool.

An arm sees only passages that already passed every filter, so a filtered passage cannot influence term statistics,
neighbours or scores.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import reduce
from math import sqrt
from operator import add, mul
from typing import Any

from ..core.canonical import u16, u16len
from ..core.jsre import js
from .numbers import log

Passage = Mapping[str, Any]
#: One hit: {"i": position in the pool, "score": number}, best first.
Ranked = list[dict[str, Any]]

#: Words that carry the grammar of a question and not its subject.
_STOP = frozenset(
    "a about am an and any are as at be been being but by can could did do does each either for from had has have having he her here his how i if in "
    "into is it its just me my no not now of on one or our out she should so some such than that the their them then there these they this those to "
    "today us was we were what when where whether which who whom whose why will with would you your".split(" ")
)
_TOKEN, _WORD_CHARACTER, _NUMBER = js(r"[\p{L}\p{N}_$]+", "u"), js(r"[\p{L}\p{N}_]", "u"), js(r"\p{N}", "u")
_LOWER_UPPER, _UPPER_WORD, _SEPARATOR = js(r"(\p{Ll}|\p{N})(\p{Lu})", "u"), js(r"(\p{Lu})(\p{Lu}\p{Ll})", "u"), js(r"[\s_$]+", "u")
_LONG_LOWER = js(r"^\p{Ll}{5,}$", "u")
_ENDINGS = ("ing", "ed", "es", "s")


def stem(w: str) -> str:
    """Drops a plural or verb ending, so that "reorganizations" meets "reorganization". It is deliberately small."""
    if not _LONG_LOWER.search(w):
        return w
    if w.endswith("ies"):
        return w[:-3] + "y"
    ending = next((e for e in _ENDINGS if w.endswith(e)), None)
    short = w[: -len(ending)] if ending and u16len(w) - len(ending) >= 4 and not w.endswith("ss") else w
    return short.removesuffix("e")


# Source code repeats its names, so most words were split before. Long tokens are data, and the limit bounds the memory.
_SPLIT: dict[str, tuple[str, ...]] = {}
_SPLIT_LIMIT, _LONGEST_KEPT = 200_000, 64


def _split(w: str) -> tuple[str, ...]:
    spaced = _UPPER_WORD.sub(r"\1 \2", _LOWER_UPPER.sub(r"\1 \2", w))
    parts = [p.lower() for p in _SEPARATOR.split(spaced) if p]
    if len(parts) > 1:
        parts.insert(0, w.lower())
    out = tuple(stem(p) for p in parts if p not in _STOP and (u16len(p) > 1 or _NUMBER.search(p)))
    if u16len(w) <= _LONGEST_KEPT:
        if len(_SPLIT) >= _SPLIT_LIMIT:
            _SPLIT.clear()
        _SPLIT[w] = out
    return out


def words(text: str) -> list[str]:
    """Lower-case words. An identifier also gives its parts: `reserveFactor_bps` -> reservefactor_bps, reserve, factor, bps."""
    out: list[str] = []
    for w in _TOKEN.findall(text if text.isascii() else unicodedata.normalize("NFKC", text)):
        known = _SPLIT.get(w)
        out.extend(_split(w) if known is None else known)
    return out


def unique_words(text: str) -> list[str]:
    return list(dict.fromkeys(words(text)))


_NAME = js(r"[\p{L}\p{N}_$]+(?:-[\p{L}\p{N}]+)*", "u")
_INNER_CAPITAL, _LETTER = js(r"\p{Ll}\p{Lu}|_|\$", "u"), js(r"\p{L}", "u")
_QUOTED = js(r'["`]([^"`]{1,200})["`]')


def _quoted(query: str) -> tuple[list[str], str]:
    """Texts of 2 to 200 UTF-16 units between quotation marks, and the query with a space in their place."""
    found, rest, at = [], [], 0
    while m := _QUOTED.search(query, at):
        fits = 2 <= u16len(m[1]) <= 200
        # A text with another length does not count, and its last mark can open the next one.
        end = m.end() if fits else m.end() - 1
        rest.append(query[at : m.start()] + " " if fits else query[at:end])
        if fits:
            found.append(m[1])
        at = end
    return found, "".join(rest) + query[at:]


def literals(query: str) -> list[str]:
    """Words that must match as written: quoted text, and names or IDs with a digit, inner capital, underscore or hyphenated number."""
    quoted, rest = _quoted(query)
    bare = [
        w for w in _NAME.findall(rest)
        if u16len(w) > 2 and (_INNER_CAPITAL.search(w) or (_NUMBER.search(w) and _LETTER.search(w)))
    ]
    return list(dict.fromkeys([*quoted, *bare]))


#: Words that ask where something is or what it says. They describe the question, so a passage does not have to contain them.
_LOOKUP = frozenset(map(stem, (
    "show", "say", "find", "defined", "definition", "function", "located", "implemented", "mention", "describe", "explain", "list", "tell", "happen",
    "current", "currently",
)))


def _order(docs: Sequence[Passage], scores: Mapping[int, float]) -> Ranked:
    hits = [(-s, u16(docs[i]["id"]), i) for i, s in scores.items() if s > 0]
    hits.sort()
    return [{"i": i, "score": -s} for s, _, i in hits]


def searchable(d: Passage) -> str:
    """The text of a passage that ranking reads."""
    path = d["citation"].get("path")
    head = (d.get("title"), d.get("topic"), path, " ".join(d.get("original_ids") or []))
    return "\n".join("" if x is None else x for x in head) + "\n" + d["text"]


def _inside_word(text: str, at: int) -> bool:
    # Characters above U+FFFF never joined a word here, because the rule looks at single UTF-16 units.
    return 0 <= at < len(text) and text[at] <= "\uffff" and _WORD_CHARACTER.match(text[at]) is not None


def bounded(hay: str, needle: str) -> bool:
    """True when needle stands in hay and is not a part of a longer word."""
    at = hay.find(needle)
    while at >= 0:
        if not _inside_word(hay, at - 1) and not _inside_word(hay, at + len(needle)):
            return True
        at = hay.find(needle, at + 1)
    return False


def _fnv(units: Sequence[int]) -> int:
    h = 0x811C9DC5
    for u in units:
        h = (h ^ u) * 0x01000193 & 0xFFFFFFFF
    return h


def _trigrams(text: str, dim: int) -> dict[int, float]:
    """Unit vector of hashed character trigrams, as {dimension: value} in ascending order. The rest is zero."""
    v: Counter[int] = Counter()
    for w, n in Counter(words(text)).items():
        raw = u16(f"\x02{w}\x03")
        units = [raw[i] << 8 | raw[i + 1] for i in range(0, len(raw), 2)]
        for i in range(len(units) - 2):
            v[_fnv(units[i : i + 3]) % dim] += n
    keys = sorted(v)
    return dict(zip(keys, unit([v[k] for k in keys]), strict=True))


def unit(v: Sequence[float]) -> list[float]:
    n = sqrt(reduce(add, map(mul, v, v), 0.0))
    return [x / n for x in v] if n > 0 else list(v)


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    """Added from left to right. sum() would give another last digit, see numbers.py."""
    return reduce(add, map(mul, a, b), 0.0)


@dataclass(slots=True)
class Bag:
    """The analysis of one searchable text."""

    text: str
    list: list[str]
    m: dict[str, int]
    n: int
    grams: dict[int, float] | None = None


def _analyse(text: str) -> Bag:
    found = words(text)
    return Bag(text, found, dict(Counter(found)), len(found))


@dataclass
class PoolIndex:
    """Term statistics of one pool. A code port with its own statistics can replace single methods, see Retriever."""

    docs: Sequence[Passage]
    dim: int
    analysed: dict[str, Bag]
    reused: int
    _bags: list[Bag]
    _mean: float
    #: word -> passages that hold it, in order.
    _postings: dict[str, list[int]]
    _idfs: dict[str, float] = field(default_factory=dict)
    _asked: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)

    def _idf(self, w: str) -> float:
        x = self._idfs.get(w)
        if x is None:
            df = len(self._postings.get(w, ()))
            x = self._idfs[w] = log(1 + (len(self.docs) - df + 0.5) / (df + 0.5))
        return x

    def _of(self, q: str) -> tuple[list[str], list[str]]:
        """Words and literals of a question. The same few questions are asked again for every passage."""
        known = self._asked.get(q)
        if known is None:
            if len(self._asked) >= 64:
                self._asked.clear()
            known = self._asked[q] = (unique_words(q), literals(q))
        return known

    def exact(self, q: str) -> Ranked:
        ls = literals(q)
        if not ls:
            return []
        return _order(self.docs, {i: sum(bounded(b.text, x) for x in ls) / len(ls) for i, b in enumerate(self._bags)})

    def lexical(self, q: str) -> Ranked:
        """BM25. Only passages that hold a word are visited, and each score is still added in the order of the question."""
        scores: dict[int, float] = {}
        bags, mean = self._bags, self._mean
        for w in self._of(q)[0]:
            idf = self._idf(w)
            for i in self._postings.get(w, ()):
                b = bags[i]
                f = b.m[w]
                scores[i] = scores.get(i, 0) + idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * b.n / mean))
        return _order(self.docs, scores)

    def hashed(self, q: str) -> Ranked:
        v = _trigrams(q, self.dim)
        scores: dict[int, float] = {}
        for i, b in enumerate(self._bags):
            if b.grams is None:
                b.grams = _trigrams(b.text, self.dim)
            # A dimension that one side does not have adds zero.
            shared = [k for k in v if k in b.grams]
            scores[i] = reduce(add, (b.grams[k] * v[k] for k in shared), 0.0)
        return _order(self.docs, scores)

    def symbol(self, q: str) -> Ranked:
        """Code that defines a named symbol, and not only mentions it."""
        names = set(literals(q) or _IDENTIFIER.findall(q))
        return _order(self.docs, {i: sum(s in names for s in d.get("symbols") or ()) for i, d in enumerate(self.docs)}) if names else []

    def coverage(self, q: str, i: int, absent: float = 1) -> float:
        """Share of the query's informative words that the passage holds, weighted by rarity.

        A word absent from the pool counts as missing. absent lowers its weight, because a reader also uses words that
        no source has.
        """
        total: float = 0
        held: float = 0
        m = self._bags[i].m
        for w in self._of(q)[0]:
            idf = self._idf(w)
            total += idf * (1 if w in self._postings else absent)
            if w in m:
                held += idf
        return held / total if total else 0

    def holds(self, names: Sequence[Sequence[str]], i: int) -> bool:
        """True when the passage uses every one of these names. The words of a name have to stand side by side."""
        return all(self._side_by_side([x for w in n for x in words(w)[:1]], i) for n in names)

    def _side_by_side(self, ws: list[str], i: int) -> bool:
        b, n = self._bags[i], len(ws)
        if any(w not in b.m for w in ws):
            return False
        return n < 2 or any(w == ws[0] and b.list[at : at + n] == ws for at, w in enumerate(b.list))

    def about(self, q: str, i: int, absent: float = 1) -> float:
        """The same share for the words next to the named identifiers.

        Naming a function is no evidence for a question about its audit.
        """
        asked, ls = self._of(q)
        names = {w for x in ls for w in words(x)}
        rest = [w for w in asked if w not in names and w not in _LOOKUP] if names else []
        return self.coverage(" ".join(rest), i, absent) if rest else 1

    def related(self, q: str, i: int) -> bool:
        """True when the passage uses every part of a named identifier, side by side and in order.

        In full or as the start of a word: "ray multiplication" for rayMul.
        """
        found = self._bags[i].list
        for name in self._of(q)[1]:
            parts = words(name)[1:]
            if len(parts) > 1 and any(
                all(w == p or (u16len(p) > 2 and w.startswith(p)) for p, w in zip(parts, found[at : at + len(parts)], strict=True))
                for at in range(len(found) - len(parts) + 1)
            ):
                return True
        return False


_IDENTIFIER = js(r"[\p{L}_$][\p{L}\p{N}_$]{2,}", "u")


def build_index(docs: Sequence[Passage], *, dim: int = 1024, previous: PoolIndex | None = None) -> PoolIndex:
    """Term statistics of one pool, for exactly these passages.

    previous is an index with the same settings. Its analysis is reused for a passage whose searchable text did not change.
    Nothing else is taken over, so a passage that left the pool leaves no trace in the statistics.
    """
    old = previous.analysed if previous is not None and previous.dim == dim else {}
    analysed: dict[str, Bag] = {}
    bags: list[Bag] = []
    postings: dict[str, list[int]] = {}
    for i, d in enumerate(docs):
        t = searchable(d)
        bag = analysed.get(t) or old.get(t) or _analyse(t)
        analysed[t] = bag
        bags.append(bag)
        for w in bag.m:
            if (held := postings.get(w)) is None:
                postings[w] = [i]
            else:
                held.append(i)
    mean = sum(b.n for b in bags) / (len(bags) or 1) or 1
    return PoolIndex(docs, dim, analysed, sum(t in old for t in analysed), bags, mean, postings)


def fuse(docs: Sequence[Passage], lists: Mapping[str, Ranked], *, constant: int = 60, depth: int = 50) -> list[dict[str, Any]]:
    """Reciprocal rank fusion. Only ranks are combined, because the scores of two arms are not comparable."""
    out: dict[int, dict[str, Any]] = {}
    for arm, hits in lists.items():
        for r, hit in enumerate(hits[:depth]):
            e = out.setdefault(hit["i"], {"i": hit["i"], "score": 0, "ranks": {}})
            e["score"] += 1 / (constant + r + 1)
            e["ranks"][arm] = r + 1
    return sorted(out.values(), key=lambda e: (-e["score"], u16(docs[e["i"]]["id"])))
