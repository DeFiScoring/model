"""Filters that a question can set. They run before ranking and can only narrow what the reader may see anyway."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from ..core.canonical import u16len
from ..core.contracts import in_scope
from ..core.times import utc_ms

Passage = Mapping[str, Any]
Test = Callable[[Passage, Any, Collection[str]], bool]


def _texts(x: object) -> bool:
    return isinstance(x, list | tuple) and 0 < len(x) <= 64 and all(isinstance(s, str) and 0 < u16len(s) <= 200 for s in x)


def _time(x: object) -> bool:
    return utc_ms(x) is not None


def _one_of(name: str) -> Test:
    return lambda p, v, _records: p.get(name) in v


def _source(p: Passage, v: Any, _records: Collection[str]) -> bool:
    return p["citation"].get("source_id") in v or any(s in v for s in p.get("lineage") or ())


def _revision(p: Passage, v: Any, _records: Collection[str]) -> bool:
    c = p["citation"]
    return (c.get("commit") if c.get("revision") is None else c["revision"]) in v


def _path(p: Passage, v: Any, _records: Collection[str]) -> bool:
    return p["citation"].get("kind") == "git" and in_scope(p["citation"].get("path"), v)


def _valid_from(ok: Callable[[int, int], bool]) -> Test:
    def test(p: Passage, v: Any, _records: Collection[str]) -> bool:
        start, limit = utc_ms(p.get("valid_from")), utc_ms(v)
        return start is not None and limit is not None and ok(start, limit)

    return test


def _in_graph_scope(p: Passage, _v: Any, records: Collection[str]) -> bool:
    return p.get("pool") == "documents" and p["id"] in records


#: name -> (check of the value, test of a passage). A passage without the field does not match, because its value is unknown.
_FILTERS: dict[str, tuple[Callable[[Any], bool], Test]] = {
    "pool": (lambda x: isinstance(x, str) and x in ("documents", "code"), lambda p, v, _records: p.get("pool") == v),
    "topics": (_texts, _one_of("topic")),
    "states": (_texts, _one_of("state")),
    "confidence": (_texts, _one_of("confidence")),
    "access_classes": (_texts, _one_of("access_class")),
    "source_ids": (_texts, _source),
    # The exact revision of a document, or the commit of a file. "The policy in revision 3" is then no other revision.
    "revisions": (_texts, _revision),
    # Like a permission scope: "src/lib/" is a directory and "src/a.mjs" one file.
    "paths": (_texts, _path),
    "valid_from_after": (_time, _valid_from(lambda start, limit: start >= limit)),
    "valid_from_before": (_time, _valid_from(lambda start, limit: start < limit)),
    # Entity IDs of the protocol graph. The retriever looks up their records.
    "entities": (_texts, _in_graph_scope),
    "all_entities": (_texts, _in_graph_scope),
}
FILTER_NAMES = tuple(_FILTERS)


def filter_problem(f: object) -> str | None:
    """Why these filters cannot be used, or None. An unknown name is refused, because ignoring it would answer another question."""
    ok = isinstance(f, Mapping) and all(k in _FILTERS and _FILTERS[k][0](v) for k, v in f.items())
    return None if ok else "invalid_filter"


def matches(p: Passage, f: Mapping[str, Any], records: Collection[str]) -> bool:
    return all(_FILTERS[k][1](p, v, records) for k, v in f.items())
