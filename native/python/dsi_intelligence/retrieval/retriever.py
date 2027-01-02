"""Retrieval over two separate pools: released documents and code at one revision.

    filters -> arms -> fusion per pool -> optional rerank -> bounded merge -> support check -> recheck

Filters run before ranking, after every cache read, and once more before the result is returned.
"""

from __future__ import annotations

import errno
import json
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import ceil
from types import MappingProxyType
from typing import Any

from ..core.cancel import CancelToken, guarded
from ..core.canonical import canonical, digest, sha256, u16, u16len
from ..core.errors import DsiError, fail
from ..core.kit import is_int, trim
from ..core.times import utc_ms
from ..knowledge.release.exclusion import excluded
from .contradictions import possible_conflicts
from .demands import demands_of
from .filters import filter_problem, matches
from .identity import profile_of, vector_rights, view_rights
from .interface import HISTORICAL
from .numbers import fixed
from .question import answer_form, parts_of_question, with_subject
from .rank import PoolIndex, build_index, fuse, literals
from .top_vectors import QueryEmbeddings, VectorSelection, select_vectors
from .vectors import finite_number, pin_of, rank_all, stop_if_cancelled, vector_problem, verified_index

Record = dict[str, Any]

ARMS = ("exact", "lexical", "hashed", "learned", "symbol", "entity")
#: min_rerank sets the support threshold on the reranker. With None it only reorders. max_opposing is per claim and
#: stance. The values were chosen on the synthetic development queries. They are not validated on real research.
DEFAULTS: Mapping[str, Any] = MappingProxyType({
    "arms": ["exact", "lexical"], "depth": 50, "rrf": 60, "rerank_depth": 20, "max_per_source": 3, "max_pool_share": 0.7, "min_coverage": 0.45,
    "min_similarity": 0.6, "min_rerank": None, "max_opposing": 2, "absent_weight": 0.5, "names": True, "answer_form": True, "parts": True,
    "demands": False, "demand_coverage": 0.35, "cache_size": 256,
})
_NOW: Any = object()
_NO_FILTERS: Mapping[str, Any] = MappingProxyType({})
_NO_FLAGS: Mapping[str, bool] = MappingProxyType({"supported": False, "named": False, "explains": False})
#: What a code port can replace in the index of its pool.
_INDEX_METHODS = ("exact", "lexical", "hashed", "symbol", "coverage", "holds", "about", "related")


_ENTITY_FILTERS = {"entities": set.union, "all_entities": set.intersection}


def _get(port: Any, name: str) -> Any:
    """A field of a port, which is a dict or an object. None when it has no such field."""
    return port.get(name) if isinstance(port, Mapping) else getattr(port, name, None)


def _code_of(e: Exception, default: str) -> str:
    """The reason of a failure for the result. The message is not repeated, because it can hold a private path."""
    code = errno.errorcode.get(e.errno or 0) if isinstance(e, OSError) else getattr(e, "code", None)
    return code if isinstance(code, str) else default


def _source_of(c: Mapping[str, Any]) -> str:
    return f"{c['repo']}:{c['path']}" if c["kind"] == "git" else c["source_id"]


def _trust_of(p: Record) -> str:
    if p["pool"] == "code":
        return "deterministic"
    return "reviewed" if p.get("decision_checked") is True else "simulated"


def _searched(d: Record) -> list[Any]:
    """Everything of a passage that ranking reads. A new title alone changes what is found."""
    return [d["digest"], d.get("title"), d.get("topic"), d.get("original_ids") or [], d.get("symbols") or [], d["citation"].get("path")]


_encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode


def _plain_json(value: Any) -> str:
    """canonical() for lists of texts, whole numbers, True, False and None, by the C encoder. There can be thousands for one question."""
    out = _encode(value)
    if out.isascii():
        return out
    try:
        out.encode()
    except UnicodeEncodeError:
        # Only canonical() writes half a character as an escape. Two different ones would otherwise have the same digest.
        return canonical(value)
    return out


def _copy_key(p: Record) -> str:
    """Two passages are copies only when the reader has to treat them alike."""
    parts = [p["pool"], p["state"], p["digest"], p.get("confidence"), p.get("access_class"), p.get("injection_suspect") is True, p.get("supersedes") or []]
    return sha256(_plain_json(parts))


def _flags(x: Mapping[str, Any]) -> dict[str, bool]:
    return {k: x[k] for k in _NO_FLAGS}


def _best_first(x: Record) -> tuple[float, bytes]:
    return -x["score"], u16(x["id"])


@dataclass
class _Eligible:
    """The passages that a question may use, and a reason for every one that was left out."""

    view: Any
    documents: list[Record]
    code: list[Record]
    out: list[Record]
    hidden: list[Record]


@dataclass
class _Found:
    """What ranking found. It holds no decision about rights, so it can be kept, and it is checked again each time."""

    taken: list[Record]
    cut: list[str]
    #: For every part of the question, whether a current passage supports it.
    answered: list[bool]
    #: For every part, what the passages that it was otherwise supported by did not say.
    unmet: list[list[str]]
    node: str


@dataclass
class _Claim:
    shown: set[Any]
    hidden: bool = False


class Retriever:
    """See create_retriever()."""

    def __init__(
        self, *, documents: Any, code: Any, exclusion: Any, embedder: Any, vectors: Mapping[str, Any], reranker: Any, entities: Any,
        config: Mapping[str, Any], impact: Any,
    ) -> None:
        cfg = {**DEFAULTS, **config}
        arms = cfg["arms"]
        if not arms or any(a not in ARMS for a in arms) or ("learned" in arms and embedder is None) or ("entity" in arms and entities is None):
            fail("usage", "retrieval_arms")
        if not is_int(cfg["depth"], 1):
            fail("usage", "retrieval_depth")
        if cfg["min_rerank"] is not None and reranker is None:
            fail("usage", "reranker_required", "min_rerank needs one")
        self.config: Mapping[str, Any] = MappingProxyType(cfg)
        self._documents, self._code, self._exclusion, self._impact = documents, code, exclusion, impact
        self._embedder, self._reranker, self._entities = embedder, reranker, entities
        self._vectors = {name: verified_index(index) for name, index in vectors.items()}
        self._revision: str | None = None if code is None else _get(code, "revision")
        self._cache: dict[str, _Found] = {}
        self._indexes: dict[str, tuple[str, PoolIndex]] = {}
        self._intact: dict[str, str] = {}

    # What may be used

    def _pinned(self) -> str:
        """Digest of everything besides the passages that decides an order."""
        r, e = self._reranker, self._embedder
        # A rule that is off leaves no trace, so the keys stay those of the reference.
        cfg = {k: v for k, v in self.config.items() if self.config["demands"] or not k.startswith("demand")}
        pin = {
            "cfg": cfg, "reranker": None if r is None else {"name": r.name, "version": r.version}, "embedder": None if e is None else pin_of(e),
            "vectors": [[k, v.get("model"), v.get("scope")] for k, v in self._vectors.items()], "exclusion": _get(self._exclusion, "digest"),
        }
        for kind, port in (("embedder", e), ("reranker", r)):
            if port is not None and (identity := {k: v for k in ("query_prefix", "preprocessing", "retrieval_profile") if (v := _get(port, k))}):
                pin[f"{kind}_settings"] = identity
        if r is not None and (artifact := _get(r, "model_digest")) is not None:
            pin["reranker_artifact"] = artifact
        return digest(pin)

    async def _check_ports(self, signal: CancelToken | None) -> str | None:
        """A cached order is still a use of the registered models' output."""
        for arm, port in (("learned", self._embedder if "learned" in self.config["arms"] else None), ("reranker", self._reranker)):
            try:
                profile_of(port)
                if (check := _get(port, "check_standing")) is not None:
                    await guarded(check(), signal)
            except DsiError as error:
                return f"{arm}:{error.code}"
        return None

    def _eligible(self, as_of: int | None) -> _Eligible:
        """Eligible passages of both pools for one question time, with a reason for every passage left out."""
        e = _Eligible(None, [], [], [], [])
        # Passages share their dates, and one question looks at each of them.
        times: dict[str, int | None] = {}

        def reached(when: Any) -> bool:
            if as_of is None or not isinstance(when, str):
                return False
            if when not in times:
                times[when] = utc_ms(when)
            ms = times[when]
            return ms is not None and ms <= as_of

        if self._documents is not None:
            self._eligible_documents(e, reached)
        if self._code is not None:
            self._eligible_code(e, reached)
        return e

    def _eligible_documents(self, e: _Eligible, reached: Callable[[Any], bool]) -> None:
        d = self._documents
        e.view = view = _get(d, "store").view(use="rag", purpose=_get(d, "purpose"), audience=_get(d, "audience"))
        e.out += view["excluded"]
        e.hidden += [p for p in view.get("hidden") or () if reached(p.get("valid_from"))]
        # Evaluation material is removed first, so that it cannot replace or dispute anything.
        visible = []
        for p in view["passages"]:
            if not reached(p.get("valid_from")):
                e.out.append({"id": p["id"], "reason": "not_yet_valid"})
            elif excluded(self._exclusion, p):
                e.out.append({"id": p["id"], "reason": "evaluation_material"})
            else:
                visible.append(p)
        # A successor that was withdrawn or has expired does not make the old text right again.
        replaced = {x for p in (*visible, *e.hidden) for x in p.get("supersedes") or ()}
        for p in visible:
            if reached(p.get("review_expires_at")):
                e.out.append({"id": p["id"], "reason": "review_expired"})
                e.hidden.append({"id": p["id"], "reason": "review_expired", "claim": p.get("claim"), "stance": p.get("stance")})
            else:
                e.documents.append({**p, "pool": "documents", "state": "superseded" if p["id"] in replaced else p["source_state"]})

    def _eligible_code(self, e: _Eligible, reached: Callable[[Any], bool]) -> None:
        intact: dict[str, str] = {}
        for c in self._code["chunks"]() if isinstance(self._code, Mapping) else self._code.chunks():
            citation = c.get("citation") or {}
            if citation.get("kind") != "git" or citation.get("commit") != self._revision:
                reason = "wrong_revision"
            elif "valid_from" in c and not reached(c["valid_from"]):
                reason = "not_yet_valid"
            elif not self._chunk_intact(c, intact):
                reason = "text_changed"
            elif excluded(self._exclusion, c):
                reason = "evaluation_material"
            else:
                e.code.append({**c, "pool": "code", "state": "current"})
                continue
            e.out.append({"id": c["id"], "reason": reason})
        self._intact = intact

    def _chunk_intact(self, c: Record, intact: dict[str, str]) -> bool:
        """Compares the text with its digest. A pair of the question before is not digested again."""
        text, want = c["text"], c["digest"]
        if self._intact.get(want) != text and sha256(text) != want:
            return False
        intact[want] = text
        return True

    # Ranking of one pool

    def _index_of(self, name: str, docs: list[Record]) -> PoolIndex:
        key, had = sha256(_plain_json([[d["id"], *_searched(d)] for d in docs])), self._indexes.get(name)
        if had is not None and had[0] == key:
            return had[1]
        index = build_index(docs, previous=None if had is None else had[1])
        self._indexes[name] = (key, index)
        ranker = _get(self._code, "ranker") if name == "code" else None
        if ranker is not None:
            # A code port that holds only the likely passages brings the word statistics of its whole pool.
            own = ranker(docs)
            for method in _INDEX_METHODS:
                if (f := _get(own, method)) is not None:
                    setattr(index, method, f)
        return index

    def _index_rights(self, name: str, view: Any = None) -> Any:
        index_rights = _get(self._vectors.get(name), "rights")
        bound = view_rights(view) is not None or _get(index_rights, "exclusion") is not None
        return vector_rights(view, _get(self._exclusion, "digest") if bound else None)

    async def _arms(
        self, name: str, index: PoolIndex, docs: list[Record], part: Record, scope: Any, degraded: set[str], signal: CancelToken | None,
        linked: Collection[str], queries: QueryEmbeddings, rights: Any = None,
    ) -> tuple[dict[str, list[Record]], VectorSelection | None]:
        lists: dict[str, list[Record]] = {}
        selected = None
        for arm in self.config["arms"]:
            if arm == "entity":
                # What the graph links to a named entity. This helps the order and never supports an answer by itself.
                hits = [i for i, d in enumerate(docs) if d["id"] in linked] if name == "documents" else []
                hits.sort(key=lambda i: (-index.coverage(part["text"], i), u16(docs[i]["id"])))
                lists[arm] = [{"i": i, "score": 1} for i in hits]
            elif arm != "learned":
                lists[arm] = getattr(index, arm)(part["search"])
            elif name in self.config.get("learned_pools", ("documents", "code")):
                if problem := vector_problem(self._vectors.get(name), self._embedder, scope, rights=rights):
                    degraded.add(f"{name}:{problem}")
                    continue
                vectors = self._vectors[name]
                allows = _get(self._embedder, "allows_passage")
                if allows is not None and not any(allows(d) for d in docs):
                    degraded.add(f"{name}:no_authorized_vectors")
                    continue
                try:
                    q = await queries.get(self._embedder, part["search"], signal)
                except DsiError as error:
                    if allows is None:
                        raise
                    degraded.add(f"{name}:embed_{error.code}")
                    continue
                if self.config.get("vector_reference"):
                    hits = rank_all(vectors, docs, q, signal, allows=allows)
                    selected = VectorSelection(vectors, docs, q, hits, {h["i"]: h["score"] for h in hits}, allows)
                else:
                    selected = await select_vectors(vectors, docs, q, self.config["depth"], signal, allows=allows)
                lists[arm] = selected.hits
        return lists, selected

    async def _rerank(
        self, name: str, ranked: list[Record], docs: list[Record], query: str, degraded: set[str], signal: CancelToken | None,
        live: Callable[[Iterable[str]], set[str]],
    ) -> list[Record]:
        depth, rrf = self.config["rerank_depth"], self.config["rrf"]
        allows = _get(self._reranker, "allows_passage")
        if allows is None:
            head, rest = ranked[:depth], ranked[depth:]
        else:
            eligible = [x for x in ranked if allows(docs[x["i"]])]
            current = live(docs[x["i"]]["id"] for x in eligible)
            head = [x for x in eligible if docs[x["i"]]["id"] in current][:depth]
            if not head:
                degraded.add(f"{name}:no_authorized_reranking")
                return ranked
            given = {x["i"] for x in head}
            rest = [x for x in ranked if x["i"] not in given]
        try:
            scores = await guarded(self._reranker.score(query, [docs[x["i"]]["text"] for x in head], signal=signal), signal)
        except DsiError as error:
            if allows is None:
                raise
            degraded.add(f"{name}:rerank_{error.code}")
            return ranked
        if not isinstance(scores, list | tuple) or len(scores) != len(head) or not all(map(finite_number, scores)):
            degraded.add(f"{name}:reranker_malformed")
            return ranked
        order = sorted(range(len(head)), key=lambda n: (-scores[n], -head[n]["score"]))
        return [
            *({**head[n], "rerank": scores[n], "score": 1 / (rrf + r + 1)} for r, n in enumerate(order)),
            *({**x, "score": 1 / (rrf + len(head) + r + 1)} for r, x in enumerate(rest)),
        ]

    async def _rank_pool(
        self, name: str, docs: list[Record], part: Record, scope: Any, degraded: set[str], signal: CancelToken | None, linked: Collection[str],
        queries: QueryEmbeddings, live: Callable[[Iterable[str]], set[str]], rights: Any = None,
    ) -> list[Record]:
        cfg, query = self.config, part["text"]
        index, names = self._index_of(name, docs), part["names"] if cfg["names"] else []
        form = answer_form(query) if cfg["answer_form"] else None
        demands = demands_of(query) if cfg["demands"] else []
        # With demands, words only have to show the subject. The demands decide about the rest.
        enough = cfg["demand_coverage"] if cfg["demands"] else cfg["min_coverage"]
        strict = cfg["names"] and "exact" in cfg["arms"] and len(literals(query)) > 0
        lists, selected = await self._arms(name, index, docs, part, scope, degraded, signal, linked, queries, rights)
        ranked = fuse(docs, lists, constant=cfg["rrf"], depth=cfg["depth"])
        if self._reranker is not None and ranked and name in cfg.get("rerank_pools", ("documents", "code")):
            ranked = await self._rerank(name, ranked, docs, part["search"], degraded, signal, live)
        exact = {x["i"]: x["score"] for x in lists.get("exact", ())}
        out = []
        for x in ranked[: cfg["depth"]]:
            i = x["i"]
            covered, match = index.coverage(query, i, cfg["absent_weight"]), exact.get(i, 0)
            close = selected.similarity(i) if selected is not None else 0
            about = index.about(query, i, cfg["absent_weight"]) >= enough
            # A passage about another version, or one without a number for "how many", does not answer, however many words it shares.
            holds = index.holds(names, i) and (form is None or form(docs[i]["text"]))
            if cfg["min_rerank"] is not None:
                supported = "rerank" in x and x["rerank"] >= cfg["min_rerank"]
                if cfg.get("independent_support") or cfg["demands"]:
                    supported = supported and holds and not (strict and match == 0)
            else:
                worded = (match == 1 or covered >= enough) and about
                supported = holds and not (strict and match == 0) and (worded or close >= cfg["min_similarity"])
            # Most passages fail before, and these tests read every sentence.
            unmet = [d.kind for d in demands if not d.met(docs[i]["text"])] if supported or (holds and about) else []
            missing, supported, holds = unmet if supported else [], supported and not unmet, holds and not unmet
            out.append({
                # A rank says nothing about the other pool. How much of the query a passage covers does, so the merge uses both.
                "id": docs[i]["id"], "score": x["score"] * (1 + max(covered, match, close)), "ranks": x["ranks"], "supported": supported,
                "named": match == 1, "explains": holds and about and index.related(query, i), **({"rerank": x["rerank"]} if "rerank" in x else {}),
                **({"unmet": missing} if missing else {}),
            })
        return out

    # From the lists of two pools and several parts to one result

    def _merge(self, lists: Mapping[str, list[Record]], by_id: Mapping[str, Record], keys: Mapping[str, str], k: int) -> list[Record]:
        """Best first, with a cap for each source and for each pool, so one long document or one pool cannot fill the result."""
        every = sorted(({**x, "pool": pool} for pool, xs in lists.items() for x in xs), key=_best_first)
        both = all(any(x["supported"] for x in xs) for xs in lists.values())
        cap = max(1, ceil(k * self.config["max_pool_share"])) if both else k
        sources: dict[str, int] = {}
        pools: dict[str, int] = {}
        taken: list[Record] = []
        texts: dict[str, Record] = {}
        for x in every:
            # The same text from another place is a second citation of one passage. A claim is left alone, because each side has to stay visible.
            p, key = by_id[x["id"]], keys[x["id"]]
            if not p.get("claim") and key in texts:
                texts[key].setdefault("copies", []).append(x["id"])
                continue
            s = _source_of(p["citation"])
            if len(taken) == k or sources.get(s, 0) >= self.config["max_per_source"] or pools.get(x["pool"], 0) >= cap:
                continue
            sources[s] = sources.get(s, 0) + 1
            pools[x["pool"]] = pools.get(x["pool"], 0) + 1
            taken.append(x)
            if not p.get("claim"):
                texts[key] = x
        return taken

    def _interleave(self, found: list[list[Record]], by_id: Mapping[str, Record], keys: Mapping[str, str], k: int) -> list[Record]:
        """The best of every part in turn, up to k.

        by[n] says what a passage does for part n, so support for one part is never taken for support of another. The cap for
        each source and the merging of copies hold for the whole result.
        """
        out: dict[str, Record] = {}
        texts: dict[str, str] = {}
        sources: dict[str, int] = {}

        def known(x: Record) -> Record | None:
            if x["id"] in out or by_id[x["id"]].get("claim"):
                return out.get(x["id"])
            return out.get(texts.get(keys[x["id"]], ""))

        def join(had: Record, x: Record, n: int) -> None:
            had["by"][n] = _flags(x)
            copies = [i for i in dict.fromkeys([*had.get("copies", ()), x["id"], *x.get("copies", ())]) if i != had["id"]]
            if copies:
                had["copies"] = copies

        for r in range(k):
            for n, xs in enumerate(found):
                if r >= len(xs):
                    continue
                x = xs[r]
                if had := known(x):
                    join(had, x, n)
                    continue
                p = by_id[x["id"]]
                s = _source_of(p["citation"])
                if len(out) == k or sources.get(s, 0) >= self.config["max_per_source"]:
                    continue
                sources[s] = sources.get(s, 0) + 1
                out[x["id"]] = {**x, "by": [_flags(x) if m == n else _NO_FLAGS for m in range(len(found))]}
                if not p.get("claim"):
                    texts[keys[x["id"]]] = x["id"]
        # A passage that was taken for one part can also say something about another, further down in its list.
        for n, xs in enumerate(found):
            for x in xs:
                if had := known(x):
                    join(had, x, n)
        return [{**x, "supported": any(b["supported"] for b in x["by"])} for x in out.values()]

    def _opposing(self, taken: list[Record], docs: list[Record], by_id: Mapping[str, Record], ranked: list[list[Record]]) -> tuple[list[Record], list[str]]:
        """The best passages of every stance that a claim in the result is missing, in addition to k.

        Under independent support, a disagreement supports a part only when the passage itself passed that part's checks.
        The second list names the ones above the limit.
        """
        stances: dict[str, set[Any]] = {}
        anchors: dict[str, list[Mapping[str, bool]]] = {}
        independent = self.config.get("independent_support")
        for x in taken:
            p = by_id[x["id"]]
            if claim := p.get("claim"):
                stances.setdefault(claim, set()).add(p.get("stance"))
                if not independent:
                    had = anchors.get(claim) or [_NO_FLAGS] * len(x["by"])
                    anchors[claim] = [{**_NO_FLAGS, "supported": True} if own["supported"] else b for b, own in zip(had, x["by"], strict=True)]
        score = {x["id"]: x["score"] for part in ranked for x in part}
        supported = [{x["id"] for x in part if x["supported"]} for part in ranked] if independent else []
        more, cut = [], []
        for claim, shown in stances.items():
            n: dict[Any, int] = {}
            others = [d for d in docs if d.get("claim") == claim and d.get("stance") not in shown]
            for d in sorted(others, key=lambda d: (-score.get(d["id"], 0), u16(d["id"]))):
                n[d.get("stance")] = n.get(d.get("stance"), 0) + 1
                if n[d.get("stance")] > self.config["max_opposing"]:
                    cut.append(d["id"])
                else:
                    by = [{**_NO_FLAGS, "supported": d["id"] in part} for part in supported] if independent else anchors[claim]
                    more.append({"id": d["id"], "score": 0, "ranks": {}, "supported": any(b["supported"] for b in by), "by": by, "pool": d["pool"]})
        return more, cut

    def _join_support(self, kept: list[Record], by_id: Mapping[str, Record]) -> list[Record]:
        """Code often only has the name, and a document has the explanation. Together they support an answer that neither supports alone.

        Only current passages of the final result count, so both halves reach the reader. Both halves have to belong to the
        same part of the question.
        """
        now = [x for x in kept if by_id[x["id"]]["state"] not in HISTORICAL]
        current = {x["id"] for x in now}

        def partners(x: Record, n: int) -> list[str]:
            if self.config["min_rerank"] is not None or x["id"] not in current:
                return []
            own = x["by"][n]
            if own["named"]:
                return [y["id"] for y in now if y["by"][n]["explains"]]
            return [y["id"] for y in now if y["by"][n]["named"]] if own["explains"] else []

        out = []
        for x in kept:
            alone = [b["supported"] for b in x["by"]]
            pairs = [[] if own else partners(x, n) for n, own in enumerate(alone)]
            needs = list(dict.fromkeys(i for pair in pairs for i in pair))
            joined = {**x, "supported": any(alone) or bool(needs), "parts": [n for n, own in enumerate(alone) if own or pairs[n]]}
            if needs and not any(alone):
                joined["needs"] = needs
            out.append(joined)
        return out

    # What the reader gets

    def _refused(self, code: str, base: Mapping[str, Any] = _NO_FILTERS) -> Record:
        return {"status": "refused", "code": code, "revision": self._revision, "release": None, "passages": [], "excluded": [], **base}

    async def _find(
        self, e: _Eligible, by_id: Mapping[str, Record], keys: Mapping[str, str], parts: list[Record], k: int, state: Any, linked: Collection[str],
        degraded: set[str], signal: CancelToken | None, key: str,
    ) -> _Found:
        found, ranked, queries = [], [], QueryEmbeddings()
        def live(ids: Iterable[str]) -> set[str]:
            try:
                return self._live(e.view, ids, by_id)
            except DsiError:
                return set()

        document_rights = self._index_rights("documents", e.view)
        code_rights = self._index_rights("code")
        for part in parts:
            lists = {}
            if e.documents:
                lists["documents"] = await self._rank_pool("documents", e.documents, part, state, degraded, signal, linked, queries, live, document_rights)
            if e.code:
                lists["code"] = await self._rank_pool("code", e.code, part, {"revision": self._revision}, degraded, signal, linked, queries, live, code_rights)
            stop_if_cancelled(signal)
            found.append(self._merge(lists, by_id, keys, k))
            ranked.append(lists.get("documents", []))
        best = self._interleave(found, by_id, keys, k) if len(parts) > 1 else [{**x, "by": [_flags(x)]} for x in found[0]]
        more, cut = self._opposing(best, e.documents, by_id, ranked)
        taken = [*best, *more]
        answered = [any(x["supported"] and by_id[x["id"]]["state"] not in HISTORICAL for x in xs) for xs in found]
        # A model can order equal candidates differently next time, so the node also names what was found.
        unmet = [[] if yes else sorted({m for x in xs for m in x.get("unmet", ())}) for xs, yes in zip(found, answered, strict=True)]
        return _Found(taken, cut, answered, unmet, f"cache:{key}:{digest([x['id'] for x in taken])[:16]}")

    def _keep(self, key: str, entry: _Found) -> None:
        if len(self._cache) >= self.config["cache_size"]:
            del self._cache[next(iter(self._cache))]
        self._cache[key] = entry
        if self._impact is not None:
            self._impact.register(id=entry.node, kind="cache", parents=[i for x in entry.taken for i in (x["id"], *x.get("copies", ()))])

    def _live(self, view: Any, ids: Iterable[str], by_id: Mapping[str, Record]) -> set[str]:
        """The passages that are still allowed. A revocation or an index change can land while ranking runs."""
        left: dict[str, list[str]] = {"documents": [], "code": []}
        for i in dict.fromkeys(ids):
            if i in by_id and not excluded(self._exclusion, by_id[i]):
                left[by_id[i]["pool"]].append(i)
        recheck = _get(self._code, "recheck")
        checked = _get(self._documents, "store").recheck(view, left["documents"]) if view is not None else {"live": []}
        if (self._reranker is not None or "learned" in self.config["arms"]) and view_rights(view) is not None and checked.get("same_state") is not True:
            fail("drift", "retrieval_release_changed")
        live = set(checked["live"])
        return live | set(recheck(left["code"]) if recheck is not None else left["code"])

    def _ranking_permissions(self, docs: Sequence[Record]) -> dict[str, list[str]]:
        allowed = {}
        for arm, port in (("learned", self._embedder if "learned" in self.config["arms"] else None), ("rerank", self._reranker)):
            if (allows := _get(port, "allows_passage")) is not None:
                pools = self.config.get(f"{arm}_pools", ("documents", "code"))
                allowed[arm] = [d["id"] for d in docs if d["pool"] in pools and allows(d)]
        return allowed

    async def search(
        self, *, query: Any = None, as_of: Any = None, revision: Any = None, release: Any = None, k: Any = 8, filters: Any = _NO_FILTERS,
        signal: CancelToken | None = None, include_ranking: bool = False,
    ) -> Record:
        """status "ok" means that at least one current passage supports the query.

        Otherwise the result is refused, for example with "insufficient_evidence". The caller must then abstain.
        """
        stop_if_cancelled(signal)
        if not isinstance(query, str) or not trim(query) or u16len(query) > 4000 or not is_int(k, 1) or k > 50:
            return self._refused("invalid_query")
        when = utc_ms(as_of)
        if when is None:
            return self._refused("as_of_required")
        if filter_problem(filters) or (self._entities is None and _ENTITY_FILTERS.keys() & filters.keys()):
            return self._refused("invalid_filter")
        if self._code is not None and revision != self._revision:
            return self._refused("revision_mismatch")
        try:
            e = self._eligible(when)
        except Exception as x:
            return self._refused(_code_of(x, "knowledge_unavailable"))
        state = None if e.view is None else {name: e.view["release"][name] for name in ("generation", "manifest_sha256")}
        base = {"revision": self._revision, "release": state}
        if release is not None and digest(release) != digest(state):
            return self._refused("release_mismatch", base)

        named: Record = {"entities": [], "ambiguous": [], "records": []}
        graph_state, graph_pin = None, None
        wanted: set[str] = set()
        if self._entities is not None:
            available = {p["id"] for p in e.documents}
            try:
                graph_state = self._entities.state()
                graph_pin = digest(graph_state)
                named = self._entities.match(query, as_of, available)
                wanted = self._entity_records(filters, as_of, available)
            except Exception as x:
                return self._refused(_code_of(x, "entities_unavailable"), base)
        filtered = self._filter(e, filters, wanted) if filters else 0
        docs = [*e.documents, *e.code]
        by_id = {d["id"]: d for d in docs}
        if len(by_id) != len(docs):
            return self._refused("duplicate_passage_id", base)

        if why := await self._check_ports(signal):
            return {**self._refused("retrieval_model_unavailable", base), "degraded": [why]}
        copy_keys = {d["id"]: _copy_key(d) for d in docs}
        pinned = self._pinned()
        key = self._cache_key(query, as_of, k, filters, base, named, graph_state, e, docs, copy_keys, pinned)
        permissions = self._ranking_permissions(docs)
        rights = view_rights(e.view, _get(self._exclusion, "digest")) if self._reranker is not None or "learned" in self.config["arms"] else None
        degraded: set[str] = set()
        parts = with_subject(parts_of_question(query) if self.config["parts"] else [query])
        vector_ids = [(name, idx.get("generation")) for name, idx in sorted(self._vectors.items())]
        saved_key = digest([key, vector_ids, rights, permissions]) if vector_ids or rights is not None or permissions else key
        entry = self._cache.get(saved_key)
        if entry is not None and self._impact is not None and not self._impact.is_live(entry.node):
            entry = None
        cached = entry is not None
        if entry is None:
            entry = await self._find(e, by_id, copy_keys, parts, k, state, set(named["records"]), degraded, signal, key)
            if why := await self._check_ports(signal):
                return {**self._refused("retrieval_model_unavailable", base), "degraded": [why]}

        out = e.out + [{"id": i, "reason": "dispute_truncated"} for i in entry.cut]
        shown = [i for x in entry.taken for i in (x["id"], *x.get("copies", ()))]
        try:
            live = self._live(e.view, shown, by_id)
        except Exception as x:
            return self._refused(_code_of(x, "knowledge_unavailable"), base)
        if self._entities is not None:
            try:
                if digest(self._entities.state()) != graph_pin:
                    return self._refused("retrieval_scope_changed", base)
            except Exception as x:
                return self._refused(_code_of(x, "entities_unavailable"), base)
        if (self._embedder is not None or self._reranker is not None) and self._pinned() != pinned:
            return self._refused("retrieval_model_changed", base)
        if permissions and permissions != self._ranking_permissions(docs):
            return self._refused("retrieval_permissions_changed", base)
        if not cached and self.config["cache_size"] > 0 and not degraded and entry.taken and all(i in live for i in shown):
            self._keep(saved_key, entry)
        out += [{"id": i, "reason": "withdrawn_during_query"} for i in shown if i not in live]
        kept = self._join_support([x for x in entry.taken if x["id"] in live], by_id)
        claims = _claims(kept, by_id, e.hidden)
        passages = [_present(x, by_id[x["id"]], claims, live, by_id) for x in kept]
        current = [p for p in passages if p["supported"] and p["state"] not in HISTORICAL]
        result: Record = {
            **base, "passages": passages,
            "evidence": {"passages": len(current), "origins": _origins([by_id[c["id"]] for p in current for c in (p, *p.get("copies", ()))])},
            "possible_conflicts": possible_conflicts([p for p in passages if p["state"] not in HISTORICAL]),
        }
        if include_ranking:
            result["ranking"] = [[p["id"], *(c["id"] for c in p.get("copies", ()))] for p in passages if p["ranks"]]
        if self._entities is not None:
            result["entities"] = {"matched": named["entities"], "ambiguous": named["ambiguous"]}
        if filters:
            result["filtered"] = filtered
        if len(parts) > 1:
            result["parts"] = _part_report(parts, kept, current, entry.answered)
        if gaps := [{"query": p["text"], "missing": m} for p, m in zip(parts, entry.unmet, strict=True) if m]:
            result["gaps"] = gaps
        result |= {"excluded": out, "cached": cached, "degraded": sorted(degraded)}
        if current:
            return {"status": "ok", **result}
        # A rejected or superseded finding is history. It cannot support an answer by itself.
        code = "insufficient_evidence" if docs else "no_eligible_evidence"
        return {**self._refused(code), **result, "passages": [], "possible_conflicts": [], "unsupported": [p["id"] for p in passages]}

    def _entity_records(self, filters: Mapping[str, Any], as_of: str, available: set[str]) -> set[str]:
        scopes = []
        for key, combine in _ENTITY_FILTERS.items():
            if ids := filters.get(key):
                choices = []
                for entity in ids:
                    records = self._entities.records(entity, as_of, available)
                    if records is None:
                        fail("refused", "unknown_entity")
                    choices.append(set(records))
                scopes.append(combine(*choices))
        return set.intersection(*scopes) if scopes else set()

    @staticmethod
    def _filter(e: _Eligible, filters: Mapping[str, Any], wanted: Collection[str]) -> int:
        """Applies the filters of the question. Returns how many passages they removed."""
        before = len(e.documents) + len(e.code)
        for pool in ("documents", "code"):
            left = []
            for p in getattr(e, pool):
                if matches(p, filters, wanted):
                    left.append(p)
                elif p.get("claim"):
                    # A filter must not make a dispute look settled.
                    e.hidden.append({"id": p["id"], "reason": "filtered", "claim": p["claim"], "stance": p.get("stance")})
            setattr(e, pool, left)
        return before - len(e.documents) - len(e.code)

    def _cache_key(
        self, query: str, as_of: str, k: int, filters: Mapping[str, Any], base: Record, named: Record, graph_state: Any, e: _Eligible, docs: Sequence[Record],
        copy_keys: Mapping[str, str], pinned: str,
    ) -> str:
        """Digest of all that a result depends on, so that a change of any of it asks again."""
        eligible = [[d["id"], d["state"], *_searched(d), d.get("claim"), d.get("stance"), copy_keys[d["id"]]] for d in docs]
        rest = {
            "pinned": pinned, "query": query, "k": k, "filters": dict(filters), "as_of": as_of, "base": base,
            "entities": None if self._entities is None else [graph_state, named], "notice": None if e.view is None else e.view.get("notice"),
        }
        # Without a digest the key stays that of the first implementation. Then only the version of the reranker tells of a change.
        if self._reranker is not None and (one := _get(self._reranker, "model_digest")) is not None:
            rest["reranker_digest"] = one
        # The canonical form of {**rest, "eligible": eligible}. The long list goes through the fast encoder.
        fields = {**{name: canonical(v) for name, v in rest.items()}, "eligible": _plain_json(eligible)}
        return sha256("{" + ",".join(f'"{name}":{fields[name]}' for name in sorted(fields)) + "}")

    def resolve(self, source: Any, *, as_of: Any = _NOW) -> Record:
        """The current text behind a citation, or a refusal. A citation that was not released cannot be resolved."""
        try:
            p = self.current([source], as_of=int(time.time() * 1000) if as_of is _NOW else utc_ms(as_of))["passages"][0]
        except Exception as x:
            return {"ok": False, "code": _code_of(x, "knowledge_unavailable")}
        if p is None:
            return {"ok": False, "code": "citation_not_available"}
        return {"ok": True, "id": p["id"], "digest": p["digest"], "text": p["text"], "state": p["state"]}

    def current(self, sources: Sequence[Any], *, as_of: int | None) -> Record:
        """{release, passages}: the passage behind each citation, or None, all from one reading of the stores. as_of: milliseconds."""
        e = self._eligible(as_of)
        out = []
        for source in sources:
            want = canonical(source)
            out.append(next((p for p in (*e.documents, *e.code) if _may_equal(p["citation"], source) and canonical(p["citation"]) == want), None))
        return {"release": None if e.view is None else {name: e.view["release"][name] for name in ("generation", "manifest_sha256")}, "passages": out}


def _may_equal(a: Mapping[str, Any], b: Any) -> bool:
    """A quick no for most citations: the digest of the text differs."""
    names = ("text_digest", "span_sha256")
    return isinstance(b, Mapping) and all(a.get(n) == b.get(n) for n in names)


def _claims(kept: list[Record], by_id: Mapping[str, Record], hidden: list[Record]) -> dict[str, _Claim]:
    claims: dict[str, _Claim] = {}
    for x in kept:
        p = by_id[x["id"]]
        if p.get("claim"):
            claims.setdefault(p["claim"], _Claim(set())).shown.add(p.get("stance"))
    # The other side can be out of reach for this reader. The answer still says that there is one.
    for h in hidden:
        c = claims.get(h["claim"]) if h.get("claim") else None
        if c is not None and h.get("reason") != "revoked" and c.shown - {h.get("stance")}:
            c.hidden = True
    return claims


def _origins(ps: list[Record]) -> int:
    """Groups of sources without a common ancestor.

    This is an upper limit for independent support: two sources can copy a third one that nobody recorded here.
    """
    groups: list[set[str]] = []
    for p in ps:
        c, lineage = p["citation"], p.get("lineage")
        own = {f"{c['repo']}@{c['commit']}"} if p["pool"] == "code" else set([c["source_id"]] if lineage is None else lineage)
        near = [g for g in groups if g & own]
        groups = [g for g in groups if not g & own] + [own.union(*near)]
    return len(groups)


def _part_report(parts: list[Record], kept: list[Record], current: list[Record], answered: list[bool]) -> list[Record]:
    of = {x["id"]: x["parts"] for x in kept}
    out = []
    for n, part in enumerate(parts):
        ids = [p["id"] for p in current if n in of[p["id"]]]
        status = "supported" if ids else "not_shown" if answered[n] else "insufficient_evidence"
        out.append({"query": part["text"], "status": status, "passages": ids})
    return out


def _access(p: Record) -> Record:
    """A code passage has no access class. A document without one says so, and the consumer treats it as restricted."""
    return {"access_class": p.get("access_class"), "decision_checked": p.get("decision_checked") is True} if p["pool"] == "documents" else {}


def _present(x: Record, p: Record, claims: Mapping[str, _Claim], live: Collection[str], by_id: Mapping[str, Record]) -> Record:
    kind = "code" if p["pool"] == "code" else "proposal" if p["state"] in ("proposed", "unclassified") else "doc"
    out = {
        "id": p["id"], "kind": kind, "source": p["citation"], "digest": p["digest"], "text": p["text"], "score": fixed(x["score"], 6), "ranks": x["ranks"],
        "supported": x["supported"], "trust": _trust_of(p), "state": p["state"], "title": p.get("title"), **_access(p), "confidence": p.get("confidence"),
        "valid_from": p.get("valid_from"), "review_expires_at": p.get("review_expires_at"), "original_ids": p.get("original_ids") or [],
        "injection_suspect": p.get("injection_suspect") is True,
    }
    if "needs" in x:
        out["support_needs"] = x["needs"]
    if copies := [c for c in x.get("copies", ()) if c in live]:
        out["copies"] = [
            {"id": c, "source": by_id[c]["citation"], "original_ids": by_id[c].get("original_ids") or [], **_access(by_id[c])} for c in copies
        ]
    if "rerank" in x:
        out["rerank"] = x["rerank"]
    if p.get("supersedes"):
        out["supersedes"] = p["supersedes"]
    if p.get("claim"):
        c = claims[p["claim"]]
        out |= {"claim": p["claim"], "stance": p.get("stance"), "disputed": len(c.shown) > 1 or c.hidden}
        if c.hidden and len(c.shown) == 1:
            out["other_side"] = "not_available"
    return out


def create_retriever(
    *, documents: Any = None, code: Any = None, exclusion: Any = None, embedder: Any = None, vectors: Mapping[str, Any] | None = None, reranker: Any = None,
    entities: Any = None, config: Mapping[str, Any] | None = None, impact: Any = None,
) -> Retriever:
    """Every port is a dict or an object with these names.

    documents: {store, purpose, audience} with a store from open_release_store().
    code: {revision, chunks(), recheck?(ids), ranker?(docs)} with chunks {id, text, digest, citation, title?, valid_from?}, or None.
    ranker(docs) returns {name of an index method: function} for the methods that it replaces.
    embedder, vectors, reranker: optional ports. await reranker.score(query, texts, signal=) returns one number per text.
    A reranker can have a model_digest that covers everything that changes a score. Without one, only its version tells the cache of a change.
    config.independent_support: require passage-specific support for disputed context and reranked hits.
    entities: optional port with match(query, as_of, available), records(id, as_of, available) and state(), from graph_entities().
    exclusion: the evaluation exclusion port. Without it, nothing is eligible.
    """
    return Retriever(
        documents=documents, code=code, exclusion=exclusion, embedder=embedder, vectors=vectors or {}, reranker=reranker, entities=entities,
        config=config or {}, impact=impact,
    )
