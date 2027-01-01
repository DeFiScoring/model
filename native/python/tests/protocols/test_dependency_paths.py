"""A replayable shared dependency explains every hop or abstains."""

from dataclasses import replace
from typing import Any

import pytest
from knowledge.knowledge_support import USE, Channel
from protocols.protocols_support import entity

from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.protocols.dependency_paths import explain_shared
from dsi_intelligence.protocols.evidence import Deployment, EvidenceResolver, Observation, ReplayPoint
from dsi_intelligence.protocols.graph import GRAPH_V1, GRAPH_V2, check_graph
from dsi_intelligence.protocols.graph_build import must_build_graph

ETH, L2 = "eip155:1", "eip155:10"
START = "2026-02-01T00:00:00Z"
THEN = "2026-03-01T00:00:00Z"
UPGRADE = "2026-04-01T00:00:00Z"

EDGES = [
    ("collateral-a", "pool-a", "accepts_collateral", "token-a"),
    ("collateral-b", "pool-b", "accepts_collateral", "token-b"),
    ("price-a", "token-a", "priced_by", "oracle-a"),
    ("price-b", "token-b", "priced_by", "oracle-b"),
    ("feed-link-a", "oracle-a", "reads_from", "feed-a"),
    ("feed-link-b", "oracle-b", "reads_from", "feed-b"),
    ("service-a", "feed-a", "relies_on_service", "provider-a"),
    ("service-b", "feed-b", "relies_on_service", "provider-a"),
    ("bridge-a", "token-a", "bridged_through", "bridge"),
    ("bridge-b", "token-b", "bridged_through", "bridge"),
    ("new-service-b", "feed-b", "relies_on_service", "provider-b"),
    ("back-link-a", "provider-a", "relies_on_service", "provider-b"),
    ("back-link-b", "provider-b", "relies_on_service", "provider-a"),
    ("wrap-first", "token-a", "wraps", "wrapped-first"),
    ("wrap-other", "token-a", "wraps", "wrapped-other"),
    ("wrap-provider", "wrapped-first", "relies_on_service", "provider-a"),
]


def _quote(id: str) -> str:
    return f"The dated fixture states dependency {id}."


def _entity(id: str, kind: str, name: str, chain: str | None) -> dict[str, Any]:
    return entity(id, kind, name, network=chain, address={"unknown": "synthetic"} if kind == "token" else None)


class Network:
    def __init__(self, path):
        self.channel = Channel(path)
        self.store, _ = self.channel.ready([{"path": f"{id}.txt", "data": _quote(id), "source_state": "verified", "access_class": "public"}
                                            for id, *_ in EDGES])
        view = self.store.view(**USE)
        self.release = release_id(view["release"])
        self.passages = {p["text"].strip(): p for p in view["passages"]}
        self.entities = [
            *(_entity(f"pool-{suffix}", "lending_market", "Twin pool", chain) for suffix, chain in (("a", ETH), ("b", L2))),
            *(_entity(f"token-{suffix}", "token", "SameUSD", chain) for suffix, chain in (("a", ETH), ("b", L2))),
            *(_entity(f"oracle-{suffix}", "oracle", "Oracle", chain) for suffix, chain in (("a", ETH), ("b", L2))),
            *(_entity(f"feed-{suffix}", "price_feed", "Feed", chain) for suffix, chain in (("a", ETH), ("b", L2))),
            _entity("wrapped-first", "token", "Wrapped", ETH), _entity("wrapped-other", "token", "Wrapped", ETH),
            _entity("bridge", "bridge", "Bridge venue", None), _entity("provider-a", "service_provider", "Upstream", None),
            _entity("provider-b", "service_provider", "Alternative", None),
        ]
        self.readings: dict = {}
        self.hashes: dict = {}
        assertions = []
        for id, subject, predicate, object_ in EDGES:
            record = self.passages[_quote(id)]
            latest = id == "new-service-b"
            assertions.append({"id": id, "subject": subject, "predicate": predicate, "object": object_, "evidence_status": "documented",
                               "support": [{"record_id": record["id"], "quote": _quote(id)}],
                               "known_at": UPGRADE if latest else START, "effective": {"from": UPGRADE if latest else START, "to": None},
                               "review_expires_at": "2026-06-01T00:00:00Z", "replaces": "service-b" if latest else None})
        self.lookups = {p["id"]: p for p in view["passages"]}
        self.graph = must_build_graph(graph_id="dated-test", schema=GRAPH_V2, passages=view["passages"], entities=self.entities, assertions=assertions, synthetic=True)
        for relation in self.graph["relations"]:
            source, = relation["sources"]
            record = self.lookups[source["source_id"]]
            chain = L2 if relation["subject"].endswith("-b") else ETH
            self.hashes[chain] = "block-a"
            self.readings[record["id"]] = Observation(
                self.release, record["id"], record["digest"], Deployment(chain, "fictional", "1.1", "dep-b" if chain == L2 else "dep-a"),
                START, relation["known_at"], digest(["admitted", record["id"]]), (120, "block-a"), digest(relation), source["locator"],
            )
        self.graph["relations"] = [r for r in self.graph["relations"] if not r["id"].startswith(("back-link-", "wrap-"))]
        self.all_relations = assertions
        self.resolver = self.open()

    def open(self, eligible=None):
        def replay(chain, position, cutoff):
            return ReplayPoint(chain, position, self.hashes[chain], "parent", START, START, "finalized", digest(self.hashes[chain]), cutoff)

        def observations(_release, record, _claim):
            if record in self.readings and (eligible is None or record in eligible):
                return [self.readings[record]]
            return []

        return EvidenceResolver(store=self.store, release=self.release, **USE, observations=observations,
                                replay=replay, provider=lambda source, _at: "shared-review-provider" if source.startswith("src_") else None)

    def explain(self, *, graph=None, at=THEN, subjects=("pool-a", "pool-b"), **options):
        return explain_shared(graph or self.graph, subjects, at=at, known_at=at, resolver=self.resolver, **options)


@pytest.fixture
def network(tmp_path):
    return Network(tmp_path / "channel")


def test_a_shared_oracle_provider_has_four_dated_hops_from_each_market(network):
    result = network.explain()
    assert result["meaning"] == "shared_dependency"
    providers = {d["dependency"]["id"]: d for d in result["shared"]}
    assert set(providers) == {"provider-a", "bridge"}
    for path in providers["provider-a"]["paths"]:
        assert [x["relationship"] for x in path["hops"]] == ["accepts_collateral", "priced_by", "reads_from", "relies_on_service"]
        for hop in path["hops"]:
            assert hop["known_at"] == START and hop["effective"]["from"] == START
            assert len(hop["evidence"]) == hop["independent_origins"] == 1
            assert hop["evidence"][0]["block_digest"] and hop["evidence"][0]["locator"].startswith("characters ")


def test_later_supplier_change_does_not_change_a_past_result(network):
    old_graph = {**network.graph, "relations": [x for x in network.graph["relations"] if x["id"] != "new-service-b"]}
    assert network.explain() == network.explain(graph=old_graph)
    assert [x["dependency"]["id"] for x in network.explain(at=UPGRADE)["shared"]] == ["bridge"]


def test_distinct_service_providers_share_an_upstream_only_with_a_dated_link(network):
    assertions = [r for r in network.all_relations if r["id"] == "back-link-b"]
    upstream = must_build_graph(graph_id="dated-test", previous=network.graph, passages=list(network.passages.values()),
                                entities=[], assertions=assertions, synthetic=True)
    report = network.explain(graph=upstream, at=UPGRADE)
    shared = {r["dependency"]["id"]: r["paths"] for r in report["shared"]}
    assert set(shared) == {"bridge", "provider-a"}
    hop = shared["provider-a"][1]["hops"][-1]
    assert (hop["from"]["id"], hop["to"]["id"], hop["relationship"]) == ("provider-b", "provider-a", "relies_on_service")
    assert hop["evidence"][0]["proof"]


def test_an_announced_upgrade_keeps_the_existing_dependency_until_effective(network):
    update = next(r for r in network.graph["relations"] if r["id"] == "new-service-b")
    update["known_at"] = THEN
    record = network.passages[_quote(update["id"])]["id"]
    network.readings[record] = replace(network.readings[record], known_at=THEN, relation_digest=digest(update))
    assert {x["dependency"]["id"] for x in network.explain()["shared"]} == {"bridge", "provider-a"}
    assert [x["dependency"]["id"] for x in network.explain(at=UPGRADE)["shared"]] == ["bridge"]


def test_same_chain_sources_must_match_dated_deployment_and_version_scope(network):
    deployment = _entity("dep-b", "deployment", "Deployment", L2)
    version = {**_entity("fixture-version", "protocol_version", "Fixture version", None), "version": "1.1"}
    protocol = _entity("fictional", "protocol", "Fictional protocol", None)
    assertions = [r for r in network.all_relations if r["id"] == "price-b"]
    source = assertions[0]
    for i, subject, predicate, target in (
        ("membership", "pool-b", "part_of", "dep-b"),
        ("deployment-version", "dep-b", "deployment_of", "fixture-version"),
        ("version-protocol", "fixture-version", "version_of", "fictional"),
    ):
        assertions.append({**source, "id": i, "subject": subject, "predicate": predicate, "object": target})
    scoped = must_build_graph(graph_id="dated-test", schema=GRAPH_V2, passages=list(network.passages.values()),
                              entities=[*network.entities, deployment, version, protocol], assertions=assertions, synthetic=True)
    graph = {**network.graph, "entities": scoped["entities"], "relations": [*network.graph["relations"], *[r for r in scoped["relations"] if r["id"] != "price-b"]]}
    assert {x["dependency"]["id"] for x in network.explain(graph=graph)["shared"]} == {"bridge", "provider-a"}
    record = network.passages[_quote("collateral-b")]["id"]
    original = network.readings[record]
    for mismatch in ({"deployment": "other-deployment"}, {"version": "9.0"}, {"protocol": "other-protocol"}):
        network.readings[record] = replace(original, identity=replace(original.identity, **mismatch))
        result = network.explain(graph=graph)
        assert result["status"] == "abstained"
        assert result["gaps"]["deployment_identity_mismatch"] == 1


def test_a_source_withdrawn_or_reorged_cannot_hold_up_a_path(network):
    record = network.passages[_quote("feed-link-b")]["id"]
    network.channel.revoke(network.store, {"records": [{"record_id": record, "reason_code": "incorrect"}]})
    with pytest.raises(DsiError, match="release_changed"):
        network.explain()
    network.resolver = network.open()
    assert [x["dependency"]["id"] for x in network.explain()["shared"]] == ["bridge"]
    network.hashes[L2] = "block-b"
    r = network.explain()
    assert r["reason"] == "no_supported_shared_path" and r["gaps"]["reorged"]


def test_ambiguous_names_resource_limits_stale_proofs_and_private_ids(network):
    assert network.explain(subjects=("SameUSD", "pool-a"))["reason"] == "ambiguous_entity"
    assert network.explain(max_steps=1)["reason"] == "dependency_step_budget"
    assert network.explain(max_sources=1)["reason"] == "dependency_source_budget"
    assert network.explain(max_age_seconds=1)["gaps"]["stale_observation"]
    result = network.explain(graph={**network.graph, "synthetic": False})
    assert result["status"] == "ok" and "pool-a" not in repr(result) and "provider-a" not in repr(result)
    assert not any(key in repr(result) for key in network.lookups)


def test_forged_or_unverified_statement_never_creates_a_shared_path(network):
    graph = {**network.graph, "relations": [{**r, "object": "provider-b"} if r["id"] == "service-a" else r for r in network.graph["relations"]]}
    report = network.explain(graph=graph)
    assert report["gaps"]["observation_not_admitted"] == 1
    assert [x["dependency"]["id"] for x in report["shared"]] == ["bridge"]
    suspect = network.passages[_quote("price-b")]["id"]
    network.readings[suspect] = replace(network.readings[suspect], identity=Deployment(ETH, "fictional", "1.1", "dep-a"))
    assert network.explain()["gaps"]["other_chain"] == 1


def test_service_cycles_terminate_and_unverified_backup_cannot_restore_a_path(network):
    with_cycle = [r for r in network.all_relations if not r["id"].startswith("wrap-")]
    complete = must_build_graph(graph_id="dated-test", schema=GRAPH_V2, passages=list(network.passages.values()),
                                entities=network.entities, assertions=with_cycle, synthetic=True)
    by_id = {r["id"]: r for r in complete["relations"]}
    for id in ("back-link-a", "back-link-b"):
        relation = by_id[id]
        record = network.passages[_quote(id)]["id"]
        assert network.readings[record].relation_digest == digest(relation)
    shared = {row["dependency"]["id"]: row for row in network.explain(graph=complete)["shared"]}
    assert set(shared) == {"bridge", "provider-a", "provider-b"}
    assert all(len(p["hops"]) == 5 for p in shared["provider-b"]["paths"])

    # Exclude an otherwise well-formed bound statement whose evidentiary status cannot support a hop.
    unverified = {**by_id["service-b"], "evidence_status": "reported"}
    view = {**network.graph, "relations": [unverified if r["id"] == unverified["id"] else r for r in network.graph["relations"]]}
    report = network.explain(graph=view)
    assert [r["dependency"]["id"] for r in report["shared"]] == ["bridge"]
    assert report["gaps"]["unverified_edge"] == 1


def test_conflicting_active_wrappers_cannot_support_a_path(network, monkeypatch):
    statements = [r for r in network.all_relations if not r["id"].startswith("back-link-") and r["id"] != "feed-link-a"]
    graph = must_build_graph(graph_id="dated-test", schema=GRAPH_V2, passages=list(network.passages.values()), entities=network.entities,
                             assertions=statements, synthetic=True)
    conflict = network.explain(graph=graph)
    assert [row["dependency"]["id"] for row in conflict["shared"]] == ["bridge"]
    assert conflict["gaps"]["disputed_edge"] == 2
    assert {row["to"]["id"] for row in conflict["counterevidence"]} == {"wrapped-first", "wrapped-other"}
    assert all(row["evidence"][0]["locator"] for row in conflict["counterevidence"])

    record = network.passages[_quote("wrap-other")]["id"]
    resolve = network.resolver.resolve
    reads = 0

    def changing_proof(record_id, *args, **kwargs):
        nonlocal reads
        proof = resolve(record_id, *args, **kwargs)
        if record_id == record:
            reads += 1
            if reads == 2:
                return replace(proof, provenance_digest=digest("changed counterevidence"))
        return proof

    with monkeypatch.context() as patch:
        patch.setattr(network.resolver, "resolve", changing_proof)
        changed = network.explain(graph=graph)
    assert changed["reason"] == "provenance_changed" and "counterevidence" not in changed

    network.readings.pop(record)
    partial = network.explain(graph=graph)
    assert [row["to"]["id"] for row in partial["counterevidence"]] == ["wrapped-first"]
    assert [row["dependency"]["id"] for row in partial["shared"]] == ["bridge"]

    only_supported = {**graph, "relations": [r for r in graph["relations"] if r["id"] != "wrap-other"]}
    shared = {row["dependency"]["id"] for row in network.explain(graph=only_supported)["shared"]}
    assert shared == {"bridge", "provider-a"}


def test_edge_reports_when_admitted_evidence_first_supported_it(network):
    record = network.passages[_quote("collateral-a")]["id"]
    later = "2026-02-20T00:00:00Z"
    network.readings[record] = replace(network.readings[record], known_at=later)
    assert network.explain(at="2026-02-19T00:00:00Z")["status"] == "abstained"
    report = network.explain()
    assert all(r["paths"][0]["hops"][0]["known_at"] == later for r in report["shared"])


def test_service_relationships_require_version_two(network):
    assert check_graph(network.graph)["schema"] == GRAPH_V2
    with pytest.raises(DsiError, match="graph_malformed"):
        check_graph({**network.graph, "schema": GRAPH_V1})
    extended = must_build_graph(graph_id="dated-test", previous=network.graph, passages=list(network.passages.values()),
                                entities=[], assertions=[], synthetic=True)
    assert extended == network.graph
