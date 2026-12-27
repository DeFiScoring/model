"""Shared helpers of the protocol tests. All data is synthetic."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from dsi_intelligence.core.canonical import sha256, u16len
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.protocols.graph import check_graph
from dsi_intelligence.protocols.graph_synthetic import synthetic_graph
from dsi_intelligence.protocols.graph_view import as_of_graph
from dsi_intelligence.protocols.synthetic import synthetic_aave_v3_core

Record = dict[str, Any]
KEY = {"protocol_id": "aave-v3", "network": "eip155:1", "market": "core"}
REAL = f"0x{'ab' * 20}"


def day(n: int) -> str:
    return f"2026-01-{n:02d}T00:00:00Z"


def code(run: Callable[[], Any]) -> str | None:
    """The code of the refusal, or None. Any other error reaches the test."""
    try:
        run()
        return None
    except DsiError as e:
        return e.code


def edit_dossier(change: Callable[[Record, dict[str, Record]], Any]) -> Record:
    """change(dossier, claims by short ID)."""
    d = synthetic_aave_v3_core()
    change(d, {c["id"][6:]: c for c in d["claims"]})
    return d


class GraphEdit:
    def __init__(self) -> None:
        self.graph = synthetic_graph()

    def _find(self, field: str, id: str) -> Record:
        return next(x for x in self.graph[field] if x["id"] == id)

    def r(self, id: str) -> Record:
        return self._find("relations", f"r-{id}")

    def e(self, id: str) -> Record:
        return self._find("entities", id)

    def s(self, id: str) -> Record:
        return self._find("sources", id)

    def copy(self, field: str, base: Record, **over: Any) -> None:
        self.graph[field].append({**base, **over})


def edit_graph(change: Callable[[GraphEdit], Any]) -> Record:
    x = GraphEdit()
    change(x)
    return x.graph


def checked(change: Callable[[GraphEdit], Any]) -> Record:
    return check_graph(edit_graph(change))


def graph_view(n: int, known: int | None = None, graph: Record | None = None, **o: Any) -> Record:
    return as_of_graph(graph or synthetic_graph(), at=day(n), known_at=day(known or n), **o)


def passage(id: str, text: str, **over: Any) -> Record:
    """A released passage as the release store returns it."""
    h = sha256(text)
    return {
        "id": id, "kind": "doc", "topic": "protocol-architecture", "title": id, "text": text, "digest": h, "source_state": "verified", "confidence": "medium",
        "original_ids": [], "supersedes": [], "valid_from": day(2), "review_expires_at": "2027-01-01T00:00:00Z", "injection_suspect": False, "depends_on": [],
        "citation": {
            "schema": "dsi.citation.v1", "kind": "document", "source_id": f"src_{sha256(id)[:32]}", "revision": "rev_1", "object_digest": h, "text_digest": h,
            "locator": {"start_char": 0, "end_char": u16len(text)},
        },
        **over,
    }


def entity(id: str, kind: str, label: str, **over: Any) -> Record:
    return {"id": id, "kind": kind, "label": label, "aliases": [], "network": None, "version": None, "address": None, **over}


def says(**over: Any) -> Record:
    return {
        "id": "r-one", "subject": "alpha-v1", "predicate": "version_of", "object": "alpha", "evidence_status": "documented",
        "support": [{"record_id": "doc.one", "quote": "first version of Alpha"}], "effective": {"from": day(1), "to": None}, "known_at": day(3),
        "review_expires_at": "2026-09-01T00:00:00Z", **over,
    }


ENTITIES = [entity("alpha", "protocol", "Alpha"), entity("alpha-v1", "protocol_version", "Alpha V1", version="1")]
PASSAGES = [passage("doc.one", "Alpha V1 is the first version of Alpha."), passage("doc.two", "The registry lists Alpha V1 as a version of Alpha.")]
