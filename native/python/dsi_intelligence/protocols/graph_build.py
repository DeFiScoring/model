"""Builds a graph from released records. Every relation needs words that stand in its record.

It checks that the words are there, and not that they mean the relation. A person writes the relations down.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..core.canonical import digest, u16, u16len
from ..core.errors import DsiError, refuse
from ..core.jsre import js
from ..core.kit import trim
from ._values import known, ms, sorted_ids
from .graph import GRAPH_V1, check_graph

_SPACES = js(r"\s+")
_NEEDED = ("id", "subject", "predicate", "object", "evidence_status", "support", "effective", "known_at", "review_expires_at")
_OTHER = ("detail", "replaces", "withdraws")
#: Shorter words than this fit almost anywhere.
MIN_QUOTE = 12
_ADDRESS = re.compile(r"0[xX][0-9a-fA-F]{40}")
Problem = dict[str, str]


def _flat(s: str) -> str:
    return trim(_SPACES.sub(" ", s))


def _get(x: object, key: str) -> Any:
    return x.get(key) if isinstance(x, Mapping) else None


def _name(x: object) -> str:
    """The ID for a list of problems. Something that is no ID is not repeated."""
    return x if isinstance(x, str) else "undefined" if x is None else "[not an id]"


def _groups(passages: Sequence[Mapping[str, Any]], before: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Record ID -> its upstream group. Records with a common ancestor or the same text are one origin.

    before: sources of the previous graph. They keep what was known about their origin, also when their record is gone,
    so that a withdrawal never makes two origins out of one.
    """
    old = {s["id"]: s for s in before}
    keys = {s["id"]: [s["digest"], s["upstream_group"]] for s in old.values()}
    for p in passages:
        lineage = [p["citation"].get("source_id")] if p.get("lineage") is None else p["lineage"]
        keys[p["id"]] = [*lineage, p["digest"], *keys.get(p["id"], ())]
    # Union-find over the keys: what shares one key is one group, however long the chain between two records is.
    up: dict[Any, Any] = {}

    def root(k: Any) -> Any:
        while up.setdefault(k, k) != k:
            up[k] = up[up[k]]
            k = up[k]
        return k

    for own in keys.values():
        for k in own[1:]:
            up[root(k)] = root(own[0])
    members: dict[Any, list[str]] = {}
    for i, own in keys.items():
        members.setdefault(root(own[0]), []).append(i)
    out = {}
    for ids in members.values():
        # An old name stays. A new group is named after its records.
        names = sorted_ids(old[i]["upstream_group"] for i in ids if i in old)
        out.update(dict.fromkeys(ids, names[0] if names else f"origin.{digest(sorted_ids(ids))[:16]}"))
    return out


class _Builder:
    def __init__(self, passages: Sequence[Mapping[str, Any]]) -> None:
        self.records = {p["id"]: p for p in passages}
        self.problems: list[Problem] = []
        self.used: dict[str, None] = {}
        # A record can say that something was replaced, and another record can replace it. Neither is evidence that it still holds.
        self._replaced = {i for p in passages for i in p.get("supersedes") or ()}

    def no(self, id: object, reason: str) -> None:
        self.problems.append({"id": _name(id), "reason": reason})

    def record(self, id: object) -> Mapping[str, Any] | None:
        return self.records.get(id) if isinstance(id, str) else None

    def past(self, p: Mapping[str, Any]) -> bool:
        return p["id"] in self._replaced or p.get("source_state") in ("rejected", "superseded")

    def locate(self, id: object, support: object) -> dict[str, str] | None:
        p, quote = self.record(_get(support, "record_id")), _get(support, "quote")
        if p is None:
            return self.no(id, "record_not_released")
        if not isinstance(quote, str) or u16len(_flat(quote)) < MIN_QUOTE:
            return self.no(id, "quote_too_short")
        at = p["text"].find(quote)
        if at < 0:
            return self.no(id, "quote_not_in_record")
        self.used[p["id"]] = None
        # Offsets count UTF-16 units, as everywhere in stored records.
        start = u16len(p["text"][:at])
        return {"source_id": p["id"], "locator": f"characters {start} to {start + u16len(quote)}"}

    def relation(self, a: Any) -> dict[str, Any] | None:
        if (
            not isinstance(a, dict) or not all(k in a for k in _NEEDED) or not all(k in _NEEDED or k in _OTHER for k in a)
            or not isinstance(a["support"], list)
        ):
            return self.no(_get(a, "id"), "assertion_malformed")
        cited = [p for p in (self.record(_get(s, "record_id")) for s in a["support"]) if p is not None]
        if a["evidence_status"] != "unverified" and any(self.past(p) for p in cited):
            self.no(a["id"], "source_state_not_usable")
        if a["evidence_status"] == "observed" and not any(p.get("source_state") == "verified" for p in cited):
            self.no(a["id"], "observation_not_verified")
        until = [p.get("review_expires_at") for p in cited]
        if until and all(t is not None and ms(t) < ms(a["review_expires_at"]) for t in until):
            self.no(a["id"], "review_outlasts_its_sources")
        found = [self.locate(a["id"], s) for s in a["support"]]
        rest = {k: v for k, v in a.items() if k != "support"}
        return {"detail": None, "replaces": None, "withdraws": False, **rest, "sources": [x for x in found if x]}

    def address(self, e: Any) -> None:
        """An address has to stand in its record."""
        a = _get(e, "address")
        if not isinstance(a, Mapping) or "value" not in a:
            return
        p, value = self.record(a.get("source_id")), a["value"]
        if p is None:
            self.no(e.get("id"), "record_not_released")
        elif self.past(p):
            self.no(e.get("id"), "source_state_not_usable")
        elif not isinstance(value, str) or not _ADDRESS.fullmatch(value) or not _stands_in(value, p["text"]):
            self.no(e.get("id"), "address_not_in_record")
        else:
            self.used[p["id"]] = None

    def carry(self, old: Sequence[Any], fresh: Iterable[Any]) -> list[Any]:
        """Adds what is new. The same ID with another content would rewrite what the graph said before."""
        out = {x["id"]: x for x in old}
        unnamed = []
        for x in fresh:
            i = _get(x, "id")
            if not isinstance(i, str):
                unnamed.append(x)  # refused by check_graph()
            elif i not in out:
                out[i] = x
            elif digest(out[i]) != digest(x):
                self.no(i, "history_rewritten")
        return [*out.values(), *unnamed]


def _stands_in(address: str, text: str) -> bool:
    """Forty digits inside a longer number, such as a transaction hash, are no address."""
    digits = "".join(f"[{c.lower()}{c.upper()}]" for c in address)
    return re.search(f"(?<![0-9a-zA-Z]){digits}(?![0-9a-zA-Z])", text) is not None


def _source(p: Mapping[str, Any], group: str) -> dict[str, Any]:
    c = p["citation"]
    revision = c["commit"] if c.get("revision") is None else c["revision"]
    return {
        "id": p["id"], "upstream_group": group, "revision": revision, "digest": p["digest"], "first_known_at": p["valid_from"], "citation": c,
        "record_id": p["id"],
    }


def build_graph(
    *, graph_id: str, passages: Sequence[Mapping[str, Any]], entities: Sequence[Any], assertions: Sequence[Any],
    previous: Mapping[str, Any] | None = None, synthetic: bool = False, schema: str | None = None,
) -> dict[str, Any]:
    """{graph, problems, weakened}. With one problem there is no graph.

    passages: view()["passages"] of the release store. assertions: [{id, subject, predicate, object, evidence_status,
    support: [{record_id, quote}], effective, known_at, review_expires_at, detail?, replaces?, withdraws?}].
    previous: the last graph. Its entities and relations are carried over unchanged, also when a source was withdrawn
    since then, because a view leaves those out by itself. A correction is a new relation. entities and assertions are
    then only what is new. weakened lists carried relations with a source that is no longer released, or that another
    record replaced. Supply schema explicitly to opt in to a new graph version.
    """
    b = _Builder(passages)
    made = [r for r in map(b.relation, assertions) if r is not None]
    for e in entities:
        b.address(e)
    seen: set[str] = set()
    for r in made:
        if known(seen, r["id"]):
            b.no(r["id"], "assertion_listed_twice")
        elif isinstance(r["id"], str):
            seen.add(r["id"])
    before = previous or {"sources": [], "entities": [], "relations": []}
    relations, every = b.carry(before["relations"], made), b.carry(before["entities"], entities)
    # A record ID stands for one text. Another text under it is no source for what was quoted before.
    for s in before["sources"]:
        if s["id"] in b.records and b.records[s["id"]]["digest"] != s["digest"]:
            b.no(s["id"], "record_text_changed")
    if b.problems:
        return {"graph": None, "problems": b.problems, "weakened": []}
    origins, had = _groups(passages, before["sources"]), {s["id"] for s in before["sources"]}
    sources = [{**s, "upstream_group": origins[s["id"]]} for s in before["sources"]]
    sources += [_source(b.records[i], origins[i]) for i in b.used if i not in had]
    graph = {
        "schema": schema if schema is not None else before.get("schema", GRAPH_V1), "graph_id": graph_id, "synthetic": synthetic,
        "sources": sorted(sources, key=lambda s: u16(s["id"])), "entities": every, "relations": relations,
    }
    try:
        check_graph(graph)
    except DsiError as e:
        return {"graph": None, "problems": [{"id": graph_id, "reason": str(e)}], "weakened": []}
    return {"graph": graph, "problems": [], "weakened": [w for r in before["relations"] for w in _weak(r, b)]}


def _weak(r: Mapping[str, Any], b: _Builder) -> list[dict[str, str]]:
    out = []
    for i in (x["source_id"] for x in r["sources"]):
        p = b.records.get(i)
        reason = "not_released" if p is None else "replaced" if b.past(p) else None
        if reason:
            out.append({"relation_id": r["id"], "source_id": i, "reason": reason})
    return out


def must_build_graph(**arguments: Any) -> dict[str, Any]:
    """Like build_graph(), for code that cannot continue without a graph."""
    r = build_graph(**arguments)
    problems = r["problems"]
    return r["graph"] or refuse("graph_not_supported", f"{len(problems)} problems, first: {problems[0]['reason']}")
