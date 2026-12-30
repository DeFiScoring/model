"""Finds texts that are nearly the same, so that copies do not end up on both sides of a split.

Two texts are near duplicates when most five-word runs of the shorter one also stand in the longer one. An excerpt of a long
document counts too. Numbers are compared as "a number", because a copied template with other figures still gives an answer away.
The search is exact: it uses an index only to skip pairs that cannot reach the limit.
"""

from __future__ import annotations

import re
import unicodedata
from array import array
from bisect import bisect_right
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from heapq import merge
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


_CHUNK = 2048
Match = tuple[str, str, int]


@dataclass(frozen=True)
class ScanLimits:
    max_rows: int = 20_000
    max_text_chars: int = 65_536
    max_chars: int = 8_000_000
    max_runs: int = 500_000
    max_index_chars: int = 8_000_000
    max_work: int = 4_000_000
    max_matches: int = 50_000


DEFAULT_LIMITS = ScanLimits()


@dataclass
class ScanStats:
    indexed_runs: int = 0
    indexed_chars: int = 0
    posting_visits: int = 0
    comparisons: int = 0
    compared_runs: int = 0
    matches: int = 0


def _match_key(match: Match) -> tuple[bytes, bytes]:
    return u16(match[0]), u16(match[1])


def _candidates(texts: Mapping[str, str], limit: int, cap: ScanLimits, stats: ScanStats, check: Callable[[], None]) -> Iterator[Match]:
    if len(texts) > cap.max_rows:
        refuse("near_scan_incomplete", "rows")
    of: dict[frozenset[str], list[str]] = {}
    by_text: dict[str, list[str] | None] = {}
    chars = 0
    for key in sorted(texts, key=u16):
        check()
        text = texts[key]
        chars += len(text)
        if len(text) > cap.max_text_chars or chars > cap.max_chars:
            refuse("near_scan_incomplete", "text")
        if text in by_text:
            if (previous_ids := by_text[text]) is not None:
                previous_ids.append(key)
            continue
        if runs := runs_of(text):
            ids = of.get(runs)
            if ids is None:
                stats.indexed_runs += len(runs)
                stats.indexed_chars += sum(map(len, runs))
                if stats.indexed_runs > cap.max_runs or stats.indexed_chars > cap.max_index_chars:
                    refuse("near_scan_incomplete", "index")
                of[runs] = ids = []
            ids.append(key)
            by_text[text] = ids
        else:
            by_text[text] = None
    by_text.clear()
    for ids in of.values():
        for a, b in pairwise(ids):
            yield a, b, 100

    sets = sorted(of, key=lambda runs: (len(runs), u16(of[runs][0])))
    holders: dict[str, array[int]] = {}
    for n, runs in enumerate(sets):
        check()
        for term in runs:
            posting = holders.get(term)
            if posting is None:
                holders[term] = posting = array("I")
            posting.append(n)
    seen = array("I", [0]) * len(sets)
    for n, small in enumerate(sets):
        check()
        need = -(-limit * len(small) // 100)
        # Any match must contain a run in this prefix. Its order does not affect the threshold or the reported percentage.
        rare = sorted(small, key=lambda term: (len(holders[term]), term))[: len(small) - need + 1]
        for term in rare:
            posting = holders[term]
            start = bisect_right(posting, n)
            stats.posting_visits += len(posting) - start
            if stats.posting_visits + stats.compared_runs > cap.max_work:
                refuse("near_scan_incomplete", "work")
            for pos in range(start, len(posting)):
                m = posting[pos]
                if seen[m] == n + 1:
                    continue
                check()
                seen[m] = n + 1
                stats.compared_runs += len(small)
                if stats.posting_visits + stats.compared_runs > cap.max_work:
                    refuse("near_scan_incomplete", "work")
                stats.comparisons += 1
                if (shared := len(small & sets[m])) >= need:
                    a, b = sorted((of[small][0], of[sets[m]][0]), key=u16)
                    yield a, b, 100 * shared // len(small)


def near_duplicates(
    texts: Mapping[str, str], *, limit: int = LIMIT, limits: ScanLimits = DEFAULT_LIMITS,
    cancelled: Callable[[], bool] = lambda: False, stats: ScanStats | None = None,
) -> list[Match]:
    """The canonical exact chain and inter-group matches, or a refusal with no partial result."""
    if not is_int(limit, 1) or limit > 100:
        refuse("near_limit", "1 to 100 percent")

    def check() -> None:
        if cancelled():
            refuse("near_scan_incomplete", "cancelled")

    if stats is None:
        stats = ScanStats()
    else:
        stats.indexed_runs = stats.indexed_chars = 0
        stats.posting_visits = stats.comparisons = stats.compared_runs = stats.matches = 0
    chunks: list[list[Match]] = []
    chunk: list[Match] = []
    for match in _candidates(texts, limit, limits, stats, check):
        check()
        if stats.matches >= limits.max_matches:
            refuse("near_scan_incomplete", "matches")
        stats.matches += 1
        chunk.append(match)
        if len(chunk) == _CHUNK:
            chunk.sort(key=_match_key)
            chunks.append(chunk)
            chunk = []
    chunk.sort(key=_match_key)
    out = list(merge(*chunks, chunk, key=_match_key))
    check()
    return out
