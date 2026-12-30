"""Opens what `dsi-intelligence ask` reads: the code index, released research and the retriever over both."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import loads, u16len
from ..core.errors import DsiError, fail
from ..core.git import read_blobs
from ..core.state import store_dir
from ..core.times import utc_ms
from ..knowledge.release.exclusion import ExclusionList, exclusion_list
from ..knowledge.release.store import open_release_store
from ..retrieval.code_pool import code_pool
from ..retrieval.retriever import create_retriever
from .code_index import load_index
from .facts import ExtractFacts, create_repository_facts
from .retrieval import RetrievalEvidence, create_retrieval_evidence, release_id
from .search import SearchPorts
from .search_cache import WordIndex, build_cache, cache_key, cache_serves, load_cache, question_port, save_cache

_KNOWLEDGE = ("dir", "watermark", "keyring", "channel", "purpose", "audience")
_LISTS = ("ids", "digests", "families")


def read_json(file: str | Path, code: str) -> Any:
    """A JSON file that a person named. What is wrong with it is not repeated, because it can hold private paths."""
    try:
        return loads(Path(file).read_bytes().decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):
        fail("usage", code)


def _is_list(v: object) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and u16len(x) <= 200 for x in v)


def read_exclusion(file: str | Path) -> ExclusionList:
    """The list of the evaluation owner: {version, ids, digests, families}. An empty list is allowed, but someone has to have written it."""
    if not Path(file).exists():
        fail("unavailable", "exclusion_list_required", "the evaluation owner supplies it")
    x = read_json(file, "bad_exclusion_list")
    if not isinstance(x, dict) or not isinstance(x.get("version"), str) or not x["version"] or set(x) - {"version", *_LISTS}:
        fail("usage", "bad_exclusion_list")
    lists = {k: [] if x.get(k) is None else x[k] for k in _LISTS}
    if not all(map(_is_list, lists.values())):
        fail("usage", "bad_exclusion_list")
    return exclusion_list(version=x["version"], **lists)


def exclusion_for(file: str | Path | None, env: Mapping[str, str] | None) -> ExclusionList:
    return read_exclusion(store_dir("research", env) / "exclusion.v1.json" if file is None else file)


def _open_knowledge(file: str | Path, exclusion: Any, clock: Callable[[], float]) -> dict[str, Any]:
    """file: {dir, watermark, keyring, channel, purpose, audience}, as for open_release_store()."""
    k = read_json(file, "bad_knowledge_file")
    if not isinstance(k, dict) or not all(k.get(f) for f in _KNOWLEDGE) or set(k) - set(_KNOWLEDGE):
        fail("usage", "bad_knowledge_file", ", ".join(_KNOWLEDGE))
    return open_knowledge(k, exclusion, clock)


def open_knowledge(k: Mapping[str, Any], exclusion: Any, clock: Callable[[], float]) -> dict[str, Any]:
    """The documents port of the retriever."""
    store = open_release_store(dir=k["dir"], watermark=k["watermark"], keyring=k["keyring"], channel=k["channel"], exclusion=exclusion, now=clock)
    return {"store": store, "purpose": k["purpose"], "audience": k["audience"]}


class Sources:
    """facts: the port that answers without a model. source: the evidence port of ask(). timing: milliseconds by step."""

    def __init__(
        self, *, clone: str | Path, dir: Path, built: Mapping[str, Any], documents: Any, exclusion: ExclusionList, now: str, limit: int | None,
        config: Mapping[str, Any] | None, use_cache: bool, tick: Callable[[], float], timing: dict[str, float], extract_facts: ExtractFacts | None,
        learned: SearchPorts | None = None,
    ) -> None:
        self.timing, self.source = timing, self
        self._clone, self._dir, self._index, self._index_digest = clone, dir, built["index"], built["digest"]
        self._documents, self._exclusion, self._now, self._limit, self._config = documents, exclusion, now, limit, config
        self._learned = learned
        self._cached, self._tick = use_cache and cache_serves(config), tick
        self._stored: WordIndex | None = None
        self._whole: Any = None
        self._port: RetrievalEvidence | None = None
        self._retriever: Any = None
        self._last: Any = None
        self.facts = create_repository_facts(index=self._index, clone=clone, exclusion=exclusion, now=now, extract_facts=extract_facts)

    def size(self) -> dict[str, int | None]:
        passages = len(self._stored.head["ids"]) if self._stored else len(self._whole.chunks()) if self._whole else None
        return {"files": len(self._index["files"]), "passages": passages}

    async def search(self, *, question: str, revision: str, release: str, as_of: str | None = None, pack_groups: bool = False) -> dict[str, Any]:
        port, t = self._evidence(question), self._tick()
        try:
            found = await port.search(question=question, revision=revision, release=release, as_of=as_of, pack_groups=pack_groups)
            if self._learned is not None:
                self._learned.degraded.update(gap for gap in found["gaps"] if gap.startswith("retrieval_degraded_"))
                for kind, reason in self._learned.unavailable.items():
                    found["gaps"].append(f"retrieval_{kind}_{reason}")
                found["gaps"] = sorted(set(found["gaps"]))
            return found
        finally:
            self._add("rank", t)

    async def search_for_prompt(self, **query: Any) -> dict[str, Any]:
        return await self.search(**query, pack_groups=True)

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        return self._timed("verify", lambda: (self._port or self._evidence("")).verify(citation, text, as_of=as_of))

    def verify_pinned(self, citation: Mapping[str, Any], text: str, *, release: str, as_of: str | None = None) -> str | None:
        if citation["kind"] == "git":
            return self.verify(citation, text, as_of=as_of)
        try:
            retriever = self._retriever
            if retriever is None:
                self._evidence("")
                retriever = self._retriever
            current = self._timed("verify", lambda: retriever.current([citation], as_of=utc_ms(as_of or self._now)))
        except DsiError as error:
            return error.code
        if current["release"] is None or release_id(current["release"]) != release:
            return "release_not_pinned"
        [passage] = current["passages"]
        if passage is None:
            return "citation_not_released"
        return None if passage["text"] == text else "text_differs_from_source"

    # --- timing ---

    def _add(self, name: str, since: float) -> None:
        self.timing[name] = self.timing.get(name, 0) + self._tick() - since

    def _timed[T](self, name: str, work: Callable[[], T]) -> T:
        t = self._tick()
        try:
            return work()
        finally:
            self._add(name, t)

    # --- code passages ---

    def _read(self, paths: Sequence[str]) -> dict[str, bytes]:
        blob = {p: self._index["files"][p]["blob"] for p in paths}
        blobs = read_blobs(self._clone, blob.values())
        return {p: blobs[oid] for p, oid in blob.items()}

    def _all(self) -> Any:
        if self._whole is None:
            self._whole = self._timed("cut_all_passages", lambda: code_pool(index=self._index, read=self._read))
        return self._whole

    def _build(self, key: str) -> WordIndex:
        chunks = self._all().chunks()
        built = self._timed("build_word_index", lambda: build_cache(index=self._index, chunks=chunks, exclusion=self._exclusion))
        # A full disk or a read-only store costs time on the next question. This one can still be answered.
        try:
            save_cache(self._dir, key, built)
        except OSError:
            self.timing["word_index_not_saved"] = 1
        self._whole = None
        return built

    def _code(self, query: str) -> Any:
        if not self._cached:
            return self._all()
        key = cache_key(index=self._index, index_digest=self._index_digest, exclusion=self._exclusion)
        if self._stored is None:
            self._stored = self._timed("load_word_index", lambda: load_cache(self._dir, key, self._index)) or self._build(key)

        def choose() -> Any:
            depth = (self._config or {}).get("depth")
            return self._timed("choose_passages", lambda: question_port(cache=self._stored, index=self._index, read=self._read, query=query, depth=depth))

        try:
            return choose()
        except DsiError as e:
            if e.code != "search_cache_differs":
                raise
        self._stored = self._build(key)
        return choose()

    def _over(self, pool: Any) -> Any:
        learned = self._learned
        settings = self._config if learned is None else {**(self._config or {}), **learned.settings()}
        return create_retriever(
            documents=self._documents, code=pool, exclusion=self._exclusion, config=settings,
            **(learned.options() if learned is not None else {}),
        )

    async def passages(self, *, query: str, as_of: str, release: Mapping[str, Any] | None, k: int) -> dict[str, Any]:
        """The result of the retriever as it is, for a caller that applies its own rules."""
        self._evidence(query)
        return await self._retriever.search(query=query, revision=self._index["commit"], release=release, as_of=as_of, k=k)

    def current(self, citations: Sequence[Mapping[str, Any]], *, as_of: str) -> dict[str, Any]:
        """See Retriever.current(). Only the cited files are cut into passages again."""
        paths = {c["path"] for c in citations if c["kind"] == "git"}
        pool = code_pool(index=self._index, read=self._read, include=lambda p, _: p in paths)
        return self._over(pool).current(citations, as_of=utc_ms(as_of))

    def _evidence(self, query: str) -> RetrievalEvidence:
        pool = self._code(query)
        if self._port is None or pool is not self._last:
            self._retriever = self._over(pool)
            self._port = create_retrieval_evidence(
                retriever=self._retriever, clone=self._clone, now=self._now, **({"limit": self._limit} if self._limit else {}))
        self._last = pool
        return self._port


def open_sources(
    *, clone: str | Path, repo: str, revision: str, release: str, exclusion_file: str | Path | None = None, knowledge_file: str | Path | None = None,
    env: Mapping[str, str] | None = None, clock: Callable[[], float], now: str, limit: int | None = None, config: Mapping[str, Any] | None = None,
    use_cache: bool = True, documents: Any = None, tick: Callable[[], float] = lambda: time.perf_counter() * 1000, extract_facts: ExtractFacts | None = None,
    learned: SearchPorts | None = None,
) -> Sources:
    """Code is searched with the stored word index of search_cache.py, which is made on the first search of a revision.

    Research is never stored here: each search opens the signed release again and checks its revocations.
    extract_facts: see create_repository_facts(). documents: from open_knowledge(), in place of knowledge_file.
    """
    timing: dict[str, float] = {}
    exclusion = exclusion_for(exclusion_file, env)
    if release != "none" and not knowledge_file and documents is None:
        fail("unavailable", "release_store_required", "pass --knowledge FILE")
    dir, t = store_dir("code-index", env), tick()
    built = load_index(dir, repo, revision)
    timing["load_index"] = tick() - t
    if release != "none" and knowledge_file:
        documents = _open_knowledge(knowledge_file, exclusion, clock)
    return Sources(
        clone=clone, dir=dir, built=built, documents=documents, exclusion=exclusion, now=now, limit=limit, config=config, use_cache=use_cache, tick=tick,
        timing=timing, extract_facts=extract_facts, learned=learned,
    )
