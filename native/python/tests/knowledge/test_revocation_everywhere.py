"""Revoked lineage is invisible to every consumer. Random histories, checked against a plain calculation of what is gone."""

from __future__ import annotations

import asyncio
import json
import random
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from knowledge.knowledge_support import NONE, USE, Channel, admit_all, code, iso, key

from dsi_intelligence.knowledge.release.corpus import corpus_manifest, scan_input
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.protocols.asof import as_of
from dsi_intelligence.protocols.graph_build import must_build_graph
from dsi_intelligence.protocols.graph_view import as_of_graph, graph_entities
from dsi_intelligence.protocols.registry import create_registry
from dsi_intelligence.protocols.synthetic import synthetic_aave_v3_core
from dsi_intelligence.retrieval.retriever import create_retriever

WORDS = ("amber", "birch", "cedar", "dune", "ember", "fjord", "grove", "heath")


class History:
    def __init__(self, base: Path, seed: int) -> None:
        self.r = random.Random(seed)
        self.n = self.r.randint(4, len(WORDS))
        self.ch = Channel(base)
        names = [f"{w}.md" for w in WORDS[: self.n]]
        self.source_parent = {i: self.r.randrange(i) for i in range(1, self.n) if self.r.random() < 0.3}
        members = [
            {"path": p, "data": f"Synthetic passage {WORDS[i]}word about bridges.", **({"parent_key": key(names[self.source_parent[i]])} if i in self.source_parent else {})}
            for i, p in enumerate(names)
        ]
        found = {WORDS.index(r["data"]["text"].split()[2][:-4]): r for r in admit_all(self.ch.intake, members)}
        self.records = [found[i] for i in range(self.n)]
        self.depends = {i: set(self.r.sample(range(i), self.r.randint(0, min(2, i)))) for i in range(self.n)}
        for i, above in self.depends.items():
            self.records[i]["depends_on"] = sorted(self.records[a]["record_id"] for a in above)
        self.named: set[int] = set()

    def gone(self) -> set[int]:
        """Everything that was named, or that depends on something that is gone. In plain rounds, and not as the store does it."""
        out = set(self.named)
        while True:
            more = {i for i, above in self.depends.items() if above & out} | out
            if more == out:
                return out
            out = more

    def revoke(self, store: Any) -> None:
        i = self.r.randrange(self.n)
        if self.r.random() < 0.6:
            add: dict[str, Any] = {"records": [{"record_id": self.records[i]["record_id"], "reason_code": "poisoned"}]}
            self.named.add(i)
        else:
            add = {"sources": [{"source_id": key(f"{WORDS[i]}.md"), "reason_code": "rights-withdrawn"}]}
            below = {i}
            for child in range(self.n):  # parents come first
                if self.source_parent.get(child) in below:
                    below.add(child)
            self.named |= below
        self.ch.revoke(store, add, records=self.records)

    def ids(self, which: Any) -> set[str]:
        return {self.records[i]["record_id"] for i in which}


def says_nothing_about(value: Any, h: History, gone: set[int]) -> None:
    text = json.dumps(value)
    assert not [i for i in gone if f"{WORDS[i]}word" in text]


@pytest.mark.parametrize("seed", range(25))
def test_no_consumer_shows_what_was_revoked_or_what_rests_on_it(tmp_path: Path, seed: int) -> None:
    h = History(tmp_path, seed)
    store = h.ch.start(h.records)
    before = store.view(**USE)
    every = h.ids(range(h.n))
    assert {p["id"] for p in before["passages"]} == every
    impact = create_impact_map()
    # Derived artifacts, registered from the last to the first, so that a child can come before its parent.
    kinds = ["answer", "memory", "embedding", "chunk"]
    for i in every:
        for depth, kind in enumerate(kinds):
            parent = i if depth == 3 else f"{kinds[depth + 1]}:{i}"
            impact.register(id=f"{kind}:{i}", kind=kind, parents=[parent])
    revoked: list[str] = []
    retriever = create_retriever(documents={"store": store, **USE}, exclusion=NONE, impact=impact)
    for _ in range(3):
        h.revoke(store)
        gone = h.gone()
        dead, live = h.ids(gone), every - h.ids(gone)
        revoked[:] = store.revoked()
        assert dead == set(revoked)
        view = store.view(**USE)
        assert {p["id"] for p in view["passages"]} == live
        assert {x["id"]: x["reason"] for x in view["excluded"]} == dict.fromkeys(dead, "revoked")
        assert all("text" not in x and "title" not in x for x in view["hidden"])
        assert set(store.recheck(before, [p["id"] for p in before["passages"]])["live"]) == live
        for x in (view, corpus_manifest(view=view), scan_input(view=view)):
            says_nothing_about(x, h, gone)
        assert {e["id"] for e in corpus_manifest(view=view)["entries"]} == live
        impact.withdraw(revoked)
        assert not [k for k in kinds for i in dead if impact.is_live(f"{k}:{i}")]
        assert all(impact.is_live(f"{k}:{i}") for k in kinds for i in live)
        for i in dead:
            assert impact.register(id=f"late:{i}:{len(revoked)}", kind="draft", parents=[f"memory:{i}"]) == "stale"
        for i in range(h.n):
            r = asyncio.run(retriever.search(query=f"{WORDS[i]}word bridges", as_of=iso(h.ch.time)))
            says_nothing_about(r, h, gone)
            assert not dead & {p["id"] for p in r.get("passages", ())}
        # A release that still holds something revoked cannot be activated, and one with the rest can.
        if gone:
            assert code(lambda: store.activate(**h.ch.release(h.records))) == "release_contains_revoked"
    rest = [h.records[i] for i in range(h.n) if i not in h.gone()]
    if rest:
        store.activate(**h.ch.release(rest))
        assert {p["id"] for p in store.view(**USE)["passages"]} == h.ids(range(h.n)) - h.ids(h.gone()) and set(store.revoked()) == h.ids(h.gone())
    says_nothing_about(h.ch.open().view(**USE) if rest else {}, h, h.gone())


@pytest.mark.parametrize("seed", range(25))
def test_a_graph_and_a_dossier_lose_what_only_revoked_records_say(tmp_path: Path, seed: int) -> None:
    h = History(tmp_path, 100 + seed)
    store = h.ch.start(h.records)
    r, passages = h.r, store.view(**USE)["passages"]
    by_id = {p["id"]: p for p in passages}
    entities = [{"id": f"p{i}", "kind": "protocol", "label": f"Protocol {w}", "aliases": [], "network": None, "version": None, "address": None} for i, w in enumerate(WORDS)]
    entities += [{"id": f"v{i}", "kind": "protocol_version", "label": f"Version {w}", "aliases": [], "network": None, "version": "1", "address": None} for i, w in enumerate(WORDS)]
    cited = {f"r-{i}": r.sample(sorted(by_id), r.randint(1, min(3, h.n))) for i in range(len(WORDS))}
    graph = must_build_graph(graph_id="graph.fuzz", passages=passages, entities=entities, assertions=[
        {
            "id": name, "subject": f"v{name[2:]}", "predicate": "version_of", "object": f"p{name[2:]}", "evidence_status": "documented",
            "support": [{"record_id": i, "quote": by_id[i]["text"]} for i in ids], "effective": {"from": "2026-01-01T00:00:00Z", "to": None},
            "known_at": "2026-01-02T00:00:00Z", "review_expires_at": "2026-09-01T00:00:00Z",
        }
        for name, ids in cited.items()
    ])
    dossier = deepcopy(synthetic_aave_v3_core())
    of_source = {s["id"]: r.choice(sorted(by_id)) for s in dossier["sources"]}
    for s in dossier["sources"]:
        s["record_id"] = of_source[s["id"]]
    impact, registry = create_impact_map(), create_registry([dossier])
    registry.register(impact)
    revoked: list[str] = []
    port, when = graph_entities(graph, withdrawn=lambda: revoked), "2026-02-01T00:00:00Z"
    for _ in range(3):
        h.revoke(store)
        revoked[:] = store.revoked()
        dead = set(revoked)
        lost = {name for name, ids in cited.items() if dead.issuperset(ids)}
        v = as_of_graph(graph, at=when, known_at=when, withdrawn=revoked)
        assert {x["id"] for x in v["relations"]} == set(cited) - lost
        assert not dead & {s["record_id"] for x in v["relations"] for s in x["sources"]}
        assert not {e for n in lost for e in (f"p{n[2:]}", f"v{n[2:]}")} & set(v["entities"])
        for i, w in enumerate(WORDS):
            m = port.match(f"Protocol {w}", when)
            assert not dead & set(m["records"]) and m["entities"] == ([] if f"r-{i}" in lost else [f"p{i}"])
        d = as_of(dossier, block=300, known_at=when, withdrawn=revoked)
        claims = {c["id"]: c for c in dossier["claims"]}
        for c in d["claims"]:
            assert not dead & {s["record_id"] for s in c["sources"]}
            assert not c["source_ids"] or any(of_source[s] not in dead for s in c["source_ids"])
            assert all(any(x["id"] == p for x in d["claims"]) for p in claims[c["id"]]["derived_from"])
        named = {e["claim_id"] for e in registry.invalidate(record_ids=revoked, cause="notice", effective_at=when, known_at=when)}
        # An event names a claim that lost every source of its own, and everything below it.
        assert not named & {c["id"] for c in d["claims"]}
        impact.withdraw(revoked)
        assert impact.is_live("dossier:dossier.synthetic-aave-v3-core") == (not dead & set(of_source.values()))
