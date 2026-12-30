"""The graph and its views. Translated from the legacy tests."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from protocols.protocols_support import GraphEdit, code, day, edit_graph, graph_view

from dsi_intelligence.protocols.graph import KINDS, PREDICATES, check_graph, graph_digest
from dsi_intelligence.protocols.graph_synthetic import scaled_graph, synthetic_graph
from dsi_intelligence.protocols.graph_view import (
    as_of_graph,
    audit_scope,
    dependencies_of,
    dependents_of,
    find_entities,
    graph_entities,
    incident_history,
    invalidated,
    parts_of,
)

LATE = "2026-08-01T00:00:00Z"


def names(r: dict[str, Any]) -> list[str]:
    return sorted(x["entity"] for x in r.get("dependencies", r.get("dependents")))


def impl_of(v: Any) -> list[str]:
    return [r["object"] for r in v["relations"] if r["subject"] == "pool-one" and r["predicate"] == "implemented_by"]


def test_every_kind_is_used_and_every_relation_shows_its_source_locator_and_evidence_status() -> None:
    g, v = synthetic_graph(), graph_view(25)
    assert sorted({e["kind"] for e in g["entities"]}) == sorted(KINDS)
    assert [p for p in PREDICATES if all(r["predicate"] != p for r in g["relations"])] == ["wraps"]
    for r in v["relations"]:
        assert r["evidence_status"] and r["independent_groups"]
        assert all(s["locator"] and s["revision"] and re.fullmatch(r"[0-9a-f]{64}", s["digest"]) for s in r["sources"])
    assert [r["id"] for r in v["hypotheses"]] == ["r-guess"] and graph_digest(g) == graph_digest(synthetic_graph())


def test_effective_time_and_first_known_time_are_separate_and_nothing_from_the_future_shows() -> None:
    v = graph_view(11)
    assert not re.search("impl-one-2|audit-2|impl-next", json.dumps([list(v["entities"].values()), v["relations"], v["scheduled"], v["excluded"]]))
    v = graph_view(13)
    assert [(x["relation_id"], x["from"]) for x in v["scheduled"]] == [("r-gov-what", day(15)), ("r-impl-next", day(15))]
    assert impl_of(v) == ["impl-one-1"] and impl_of(graph_view(17)) == ["impl-one-2"]
    assert impl_of(graph_view(10, 17)) == ["impl-one-1"], "what held on day 10, as known on day 17"
    assert "impl-one-2" not in graph_view(17, 11)["entities"]


def test_an_overlap_of_announcement_and_observation_is_a_conflict_until_it_is_corrected() -> None:
    v = graph_view(15)
    assert v["conflicts"] == [{"slot": "pool-one implemented_by", "relation_ids": ["r-impl-next", "r-impl-one"]}]
    assert audit_scope(v, "pool-one") == {"status": "abstained", "code": "conflicting_implementation"}
    assert next(d for d in dependencies_of(v, "market-one")["dependencies"] if d["entity"] == "impl-one-2")["disputed"]
    assert graph_view(17)["conflicts"] == []


def test_one_name_can_stand_for_several_contracts_and_none_is_chosen() -> None:
    hits = find_entities(graph_view(20), "lend pool")
    assert [(h["id"], h["network"]) for h in hits] == [("pool-l2", "eip155:8453"), ("pool-one", "eip155:1")]
    assert find_entities(graph_view(20), "Lend") == []


def test_two_sources_with_one_upstream_count_once() -> None:
    up = next(r for r in graph_view(20)["relations"] if r["id"] == "r-up-a")
    assert len(up["sources"]) == 2 and up["independent_groups"] == ["lend-docs"]


def test_dependencies_include_parts_network_and_governance_and_not_the_sibling_deployment() -> None:
    v = graph_view(20)
    of = set(names(dependencies_of(v, "vault")))
    assert {"market-one", "pool-one", "impl-one-2", "feed-up", "net-one", "dao", "usd", "lp"} <= of
    assert not {"dep-l2", "market-l2", "net-l2", "bridge"} & of
    assert "market-l2" in names(dependents_of(v, "bridge")) and "vault" in names(dependents_of(v, "dao"))
    assert dependencies_of(v, "nobody") == {"status": "abstained", "code": "unknown_entity"}


def test_dependents_are_exactly_the_reverse_of_dependencies_for_every_pair() -> None:
    v = graph_view(20)
    down = {(a, b) for a in v["entities"] for b in names(dependencies_of(v, a))}
    up = {(b, a) for a in v["entities"] for b in names(dependents_of(v, a))}
    assert down == up and len(down) >= 150


def test_an_audit_of_the_earlier_code_does_not_cover_the_upgraded_proxy() -> None:
    assert audit_scope(graph_view(10), "pool-one")["coverage"] == "covered"
    s = audit_scope(graph_view(17), "pool-one")
    assert s["coverage"] == "outdated" and s["audits"][0]["scope"] == "earlier_code"
    v = graph_view(25)
    assert audit_scope(v, "pool-one")["coverage"] == "covered" and audit_scope(v, "pool-l2")["coverage"] == "unknown"
    assert audit_scope(v, "lend")["code"] == "not_a_contract"


def test_an_incident_keeps_its_corrections_and_never_states_a_current_exposure() -> None:
    want = {"incident": "incident", "relation_id": "r-incident", "corrections": ["fix"], "current_exposure": "unknown"}
    assert incident_history(graph_view(25), "oracle-one")["incidents"] == [want]
    assert incident_history(graph_view(20), "oracle-one")["incidents"][0]["corrections"] == []


def test_a_withdrawn_source_or_record_removes_the_relations_that_rest_on_it_alone() -> None:
    for withdrawn in (["s-docs"], ["doc.s-docs"]):
        v = graph_view(20, withdrawn=withdrawn)
        held = {r["id"] for r in v["relations"]}
        assert "r-on-one" in held and "r-gov" not in held
        assert any(x["relation_id"] == "r-gov" and x["reason"] == "source_withdrawn" for x in v["excluded"])
    lost = invalidated(synthetic_graph(), withdrawn=["doc.s-swap"], cause="revoked", at=day(20))
    assert any(x["relation_id"] == "r-lp-holds" for x in lost) and lost[0]["source_ids"] == ["s-swap"]


def test_a_review_that_expired_ends_the_relation() -> None:
    v = as_of_graph(synthetic_graph(), at=LATE, known_at=LATE)
    assert v["relations"] == [] and len(v["entities"]) == 0 and any(x["reason"] == "review_expired" for x in v["excluded"])


BROKEN: dict[str, Callable[[GraphEdit], Any]] = {
    "no source": lambda x: x.r("gov").update(sources=[]), "blank locator": lambda x: x.r("gov")["sources"][0].update(locator=" "),
    "unknown source": lambda x: x.r("gov")["sources"][0].update(source_id="nobody"), "known too early": lambda x: x.r("gov").update(known_at=day(1)),
    "wrong kind": lambda x: x.r("gov").update(object="usd"), "inherited name": lambda x: x.r("gov").update(predicate="constructor"),
    "other network": lambda x: x.r("impl-l2").update(object="impl-one-1"), "replaces itself": lambda x: x.r("fix").update(replaces="r-fix"),
    "replaces another slot": lambda x: x.r("impl-one-end").update(replaces="r-gov"),
    "withdraws nothing": lambda x: x.r("gov").update(withdraws=True), "supersedes another kind": lambda x: x.r("v3-new").update(object="method-1"),
    "invented status": lambda x: x.r("gov").update(evidence_status="verified"),
    "real address": lambda x: x.e("usd").update(address={"value": f"0x{'1' * 40}", "source_id": "s-docs"}),
    "no network": lambda x: x.e("pool-one").update(network=None), "a network too many": lambda x: x.e("lend").update(network="eip155:1"),
    "no version": lambda x: x.e("lend-v3").update(version=None), "one network twice": lambda x: x.e("net-l2").update(network="eip155:1"),
    "not synthetic": lambda x: x.graph.update(synthetic=False),
}


@pytest.mark.parametrize("name", BROKEN)
def test_malformed_graphs_are_refused(name: str) -> None:
    assert code(lambda: check_graph(edit_graph(BROKEN[name]))) == "graph_malformed"


def test_the_entity_port_finds_the_longest_name_reports_a_shared_one_and_follows_a_revocation() -> None:
    gone: list[str] = []
    p = graph_entities(synthetic_graph(), withdrawn=lambda: gone)
    assert p.match("Who governs Example Lend V3?", day(20))["entities"] == ["lend-v3"]
    assert p.match("the Lend Pool", day(20))["ambiguous"] == ["lend pool"]
    assert p.match("nothing here", day(20)) == {"entities": [], "ambiguous": [], "records": []}
    assert "doc.s-swap" in p.records("swap", day(20)) and p.records("audit-2", day(10)) is None
    gone.append("doc.s-swap")
    assert p.records("swap", day(20)) is None
    assert sorted(parts_of(graph_view(20), "swap")) == ["dep-swap", "lp", "swap", "swap-v1"]


def test_copies_in_one_graph_keep_their_own_identity() -> None:
    x = scaled_graph(3)
    check_graph(x)
    assert len(find_entities(graph_view(20, graph=x), "Lend Pool c1")) == 2


def test_an_audit_of_a_proxy_says_nothing_when_the_code_behind_it_is_unknown_and_a_chain_of_proxies_is_followed() -> None:
    def scope(change: Callable[[GraphEdit], Any] = lambda _: None, **o: Any) -> dict[str, Any]:
        def audited(x: GraphEdit) -> None:
            x.copy("relations", x.r("audit-1"), id="r-audit-proxy", object="pool-one")
            change(x)

        return audit_scope(graph_view(10, graph=edit_graph(audited), **o), "pool-one")

    s = scope()
    assert s["coverage"] == "covered" and next(a for a in s["audits"] if a["relation_id"] == "r-audit-proxy")["scope"] == "proxy_only"
    unknown = {"status": "abstained", "code": "implementation_unknown"}
    assert scope(withdrawn=["s-chain"]) == unknown
    assert scope(lambda x: x.r("impl-one").update(evidence_status="unverified")) == unknown
    assert scope(lambda x: x.r("impl-one").update(review_expires_at=day(9))) == unknown
    nested = scope(lambda x: x.copy("relations", x.r("impl-l2"), id="r-nested", subject="impl-one-1", object="impl-one-2"))
    assert (nested["code"], nested["coverage"]) == ("impl-one-2", "unknown")
    assert scope(lambda x: x.copy("relations", x.r("impl-l2"), id="r-loop", subject="impl-one-1", object="pool-one")) == unknown


def test_the_entity_port_names_nothing_that_only_an_unavailable_record_mentions() -> None:
    p = graph_entities(synthetic_graph())
    assert p.match("Example Swap V1", day(20), {"doc.s-docs"})["entities"] == []
    assert p.match("Example Swap V1", day(20), {"doc.s-swap"})["entities"] == ["swap-v1"]
    assert p.records("swap", day(20), set()) is None
