"""A stored word index over the code passages of one revision, so that a question does not split the repository again.

It holds words, counts and positions. It holds no passage text. For each question it picks the passages that can reach the
first ranks, and code_pool() cuts exactly those again from Git. So the text, its digest and its citation always come from the
pinned commit. A damaged file is found by its digest and built again. The digest is no signature: whoever can write to
DSI_HOME can change the order of the passages or hide some, as with the code index itself, but cannot alter their text.

The result is the same as that of the retriever over the whole pool. tests/assistant/test_search_cache.py compares them.
"""

from __future__ import annotations

import json
import os
import sys
import unicodedata
from array import array
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from itertools import accumulate
from pathlib import Path
from typing import Any

from ..core import canonical as _canonical
from ..core import jsre as _jsre
from ..core import kit as _kit
from ..core.canonical import digest, sha256, u16
from ..core.errors import fail
from ..core.jsre import js
from ..knowledge.release import exclusion as _exclusion
from ..retrieval import code_pool as _code_pool
from ..retrieval import numbers as _numbers
from ..retrieval import rank as _rank
from ..retrieval.numbers import log

_FORMAT, _ARMS = 1, ("exact", "lexical")
_COLUMNS = ("file", "start", "length", "at", "doc", "count")
#: The rules that decide what a passage is and how it is split. Another version of any of them makes another index.
_RULES = (_rank, _code_pool, _numbers, _kit, _exclusion, _canonical, _jsre)
#: An identifier that words() splits.
_PARTS = js(r"[_$]|[\p{Ll}\p{N}]\p{Lu}|\p{Lu}\p{Lu}\p{Ll}", "u")
_TOKEN = js(r"[\p{L}\p{N}_$]+", "u")
Read = Callable[[list[str]], Mapping[str, bytes]]
Ranked = list[dict[str, Any]]


@cache
def _rules_digest() -> str:
    files = [__file__, *(m.__file__ for m in _RULES), _kit.EVALUATION_RULES]
    return digest(["python", unicodedata.unidata_version, *(sha256(Path(f).read_bytes()) for f in files if f)])


def cache_key(*, index: Mapping[str, Any], index_digest: str, exclusion: Any) -> str:
    """What the stored index depends on. The commit fixes every file. index_digest is the one that came with the code index."""
    return digest({
        "format": _FORMAT, "repo": index["repo"], "commit": index["commit"], "index": index_digest, "exclusion": exclusion.digest, "rules": _rules_digest(),
    })


@dataclass(frozen=True)
class WordIndex:
    """head: {repo, commit, left_out, ids, odd, files, terms}. columns: whole numbers below 2**32.

    The passages of term t are doc[at[t]:at[t + 1]], each with its count.
    """

    head: dict[str, Any]
    columns: dict[str, array[int]]


def _column(values: Iterable[int] = ()) -> array[int]:
    return array("I", values)


def build_cache(*, index: Mapping[str, Any], chunks: Iterable[Mapping[str, Any]], exclusion: Any) -> WordIndex:
    """Splits every passage once. A passage of the evaluation is left out before anything is counted."""
    postings: dict[str, tuple[array[int], array[int]]] = {}
    files: dict[str, int] = {}
    ids, odd, left_out = [], [], 0
    file, start, length = _column(), _column(), _column()
    for c in chunks:
        if _exclusion.excluded(exclusion, c):
            left_out += 1
            continue
        i, text, path = len(ids), _rank.searchable(c), c["citation"]["path"]
        found = _rank.words(text)
        for w, n in Counter(found).items():
            held = postings.get(w)
            if held is None:
                held = postings[w] = (_column(), _column())
            held[0].append(i)
            held[1].append(n)
        ids.append(c["id"])
        file.append(files.setdefault(path, len(files)))
        start.append(c["citation"]["start_byte"])
        length.append(len(found))
        # Splitting works on normalized text and an exact match on the original, so these passages are always compared.
        if not text.isascii() and unicodedata.normalize("NFKC", text) != text:
            odd.append(i)
    terms = sorted(postings, key=u16)
    doc, count = _column(), _column()
    for w in terms:
        doc.extend(postings[w][0])
        count.extend(postings[w][1])
    at = _column(accumulate((len(postings[w][0]) for w in terms), initial=0))
    head = {"repo": index["repo"], "commit": index["commit"], "left_out": left_out, "ids": ids, "odd": odd, "files": list(files), "terms": terms}
    return WordIndex(head, {"file": file, "start": start, "length": length, "at": at, "doc": doc, "count": count})


def _folder(dir: str | Path, repo: str) -> Path:
    return Path(dir) / f"{repo.replace('/', '__')}.search"


def _little(column: array[int]) -> bytes:
    if sys.byteorder == "big":
        column = column[:]
        column.byteswap()
    return column.tobytes()


def save_cache(dir: str | Path, key: str, built: WordIndex) -> Path:
    """Written whole or not at all. An index of the same commit under another key is removed, for example after a change of the exclusions."""
    where, commit = _folder(dir, built.head["repo"]), built.head["commit"]
    head = json.dumps(
        {**built.head, "key": key, "columns": [len(built.columns[c]) for c in _COLUMNS]}, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8", "replace")
    head += b" " * (-len(head) % 4)
    body = b"".join([len(head).to_bytes(4, "little"), head, *(_little(built.columns[c]) for c in _COLUMNS)])
    where.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = where / f"{commit}.{key[:32]}.bin"
    tmp = file.with_name(f"{file.name}.{os.getpid()}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(bytes.fromhex(sha256(body)))
            f.write(body)
        tmp.replace(file)
    finally:
        tmp.unlink(missing_ok=True)
    for other in where.glob(f"{commit}.*.bin"):
        if other != file:
            other.unlink(missing_ok=True)
    return file


def load_cache(dir: str | Path, key: str, index: Mapping[str, Any]) -> WordIndex | None:
    """None when there is no index for this key or when its bytes are not the ones that were written."""
    try:
        raw = (_folder(dir, index["repo"]) / f"{index['commit']}.{key[:32]}.bin").read_bytes()
        body = memoryview(raw)[32:]
        if bytes.fromhex(sha256(body)) != raw[:32]:
            return None
        at = 4 + int.from_bytes(body[:4], "little")
        head = json.loads(bytes(body[4:at]))
        if head["key"] != key or head["commit"] != index["commit"] or head["repo"] != index["repo"]:
            return None
        columns = {}
        for name, n in zip(_COLUMNS, head["columns"], strict=True):
            column = _column()
            column.frombytes(body[at : at + n * 4])
            if sys.byteorder == "big":
                column.byteswap()
            if len(column) != n:
                return None
            columns[name], at = column, at + n * 4
        return WordIndex(head, columns) if at == len(body) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class QuestionPort:
    """The code port of create_retriever() for one question.

    ranker() replaces the two methods of the pool index that use statistics of the whole pool.
    """

    def __init__(self, *, cache: WordIndex, index: Mapping[str, Any], read: Read, query: str, depth: int, exclusion: Any = None) -> None:
        self.revision: str = index["commit"]
        self._exclusion = exclusion
        self._index, self._read, self._head, self._columns = index, read, cache.head, cache.columns
        self._n = len(cache.head["ids"])
        self._mean = sum(cache.columns["length"]) / (self._n or 1) or 1
        self._idfs: dict[str, float] = {}
        chosen = {x["i"] for x in (*self._exact(query)[:depth], *self._lexical(query)[:depth])}
        # One passage stays, so that "nothing matches" is not mistaken for "there is no code".
        if not chosen and self._n:
            chosen.add(0)
        self._chunks = self._cut(sorted(chosen))

    def chunks(self) -> list[dict[str, Any]]:
        return self._chunks

    # --- statistics of the whole pool ---

    def _find(self, w: str) -> int:
        terms = self._head["terms"]
        i = bisect_left(terms, u16(w), key=u16)
        return i if i < len(terms) and terms[i] == w else -1

    def _held(self, t: int) -> range:
        """Where the passages of a term stand in the columns doc and count."""
        at = self._columns["at"]
        return range(at[t], at[t + 1]) if t >= 0 else range(0)

    def _idf(self, w: str) -> float:
        """The formula of build_index(), with the counts of the whole pool."""
        x = self._idfs.get(w)
        if x is None:
            d = len(self._held(self._find(w)))
            x = self._idfs[w] = log(1 + (self._n - d + 0.5) / (d + 0.5))
        return x

    def _weight(self, w: str, count: int, length: int) -> float:
        return self._idf(w) * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * length / self._mean))

    def _best(self, scores: Mapping[int, float]) -> Ranked:
        ids = self._head["ids"]
        return [{"i": i, "score": s} for i, s in sorted(((i, s) for i, s in scores.items() if s > 0), key=lambda x: (-x[1], u16(ids[x[0]])))]

    # --- choosing passages ---

    def _cut(self, chosen: Sequence[int]) -> list[dict[str, Any]]:
        """Cuts the files of these passages again and returns the passages themselves."""
        head, file, start = self._head, self._columns["file"], self._columns["start"]
        paths = list(dict.fromkeys(head["files"][file[i]] for i in chosen))
        if any(p not in self._index["files"] for p in paths):
            fail("drift", "search_cache_differs")
        part = {k: self._index[k] for k in ("schema", "repo", "commit")}
        part["files"], wanted = {p: self._index["files"][p] for p in paths}, set(paths)
        part["symbols"] = [s for s in self._index["symbols"] if s["path"] in wanted]
        got = {c["id"]: c for c in _code_pool.code_pool(index=part, read=self._read, exclusion=self._exclusion).chunks()}
        out = []
        for i in chosen:
            c = got.get(head["ids"][i])
            if c is None or c["citation"]["start_byte"] != start[i]:
                fail("drift", "search_cache_differs")
            out.append(c)
        return out

    def _lexical(self, q: str) -> Ranked:
        scores: dict[int, float] = {}
        doc, count, length = (self._columns[c] for c in ("doc", "count", "length"))
        for w in _rank.unique_words(q):
            for p in self._held(self._find(w)):
                i = doc[p]
                scores[i] = scores.get(i, 0) + self._weight(w, count[p], length[i])
        return self._best(scores)

    def _exact(self, q: str) -> Ranked:
        """Passages that contain a literal as written. The word index only narrows down which files are read."""
        literals = _rank.literals(q)
        if not literals:
            return []
        chosen = sorted(self._may_hold(literals))
        texts = map(_rank.searchable, self._cut(chosen))
        return self._best({i: sum(_rank.bounded(t, x) for x in literals) / len(literals) for i, t in zip(chosen, texts, strict=True)})

    def _may_hold(self, literals: Iterable[str]) -> set[int]:
        maybe, doc = set(self._head["odd"]), self._columns["doc"]
        for x in literals:
            plain = unicodedata.normalize("NFKC", x)
            need = {self._find(w) for token in _TOKEN.findall(plain) for w in _parts(token)}
            if plain != x or not need:
                return set(range(self._n))
            if -1 in need:
                continue
            terms = sorted(need, key=lambda t: len(self._held(t)))
            maybe |= set.intersection(*({doc[p] for p in self._held(t)} for t in terms))
        return maybe

    # --- the statistics for the retriever ---

    def ranker(self, docs: Sequence[Mapping[str, Any]]) -> dict[str, Callable[..., Any]]:
        bags = [(Counter(found), len(found)) for found in (_rank.words(_rank.searchable(d)) for d in docs)]

        def lexical(q: str) -> Ranked:
            scores: dict[int, float] = {}
            for w in _rank.unique_words(q):
                for i, (bag, n) in enumerate(bags):
                    if held := bag.get(w):
                        scores[i] = scores.get(i, 0) + self._weight(w, held, n)
            return [{"i": i, "score": s} for i, s in sorted(((i, s) for i, s in scores.items() if s > 0), key=lambda x: (-x[1], u16(docs[x[0]]["id"])))]

        def coverage(q: str, i: int, absent: float = 1) -> float:
            total: float = 0
            held: float = 0
            for w in _rank.unique_words(q):
                total += self._idf(w) * (absent if self._find(w) < 0 else 1)
                if w in bags[i][0]:
                    held += self._idf(w)
            return held / total if total else 0

        return {"lexical": lexical, "coverage": coverage}


def _parts(token: str) -> list[str]:
    """Words that a text with this token has to have. The first word of an identifier is its whole name, which can be longer in the text."""
    found = _rank.words(token)
    if len(found) > 1:
        return found[1:]
    return [] if _PARTS.search(token) else found


def question_port(*, cache: WordIndex, index: Mapping[str, Any], read: Read, query: str, depth: int | None = None, exclusion: Any = None) -> QuestionPort:
    """read(paths) returns {path: the bytes of that blob}, as for code_pool()."""
    return QuestionPort(cache=cache, index=index, read=read, query=query, depth=50 if depth is None else depth, exclusion=exclusion)


def cache_serves(config: Mapping[str, Any] | None = None) -> bool:
    """Whether the stored index can serve these settings. Other arms need every passage."""
    return all(a in _ARMS for a in (config or {}).get("arms", _ARMS))
