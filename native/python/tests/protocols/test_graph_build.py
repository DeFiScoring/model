"""Graphs from released records, support, history and shared dependencies. Translated from the legacy tests."""

from __future__ import annotations

from typing import Any

import pytest
from protocols.protocols_support import (
    ENTITIES,
    PASSAGES,
    REAL,
    GraphEdit,
    checked,
    code,
    day,
    entity,
    graph_view,
    passage,
    says,
)

from dsi_intelligence.protocols.graph_build import build_graph, must_build_graph
from dsi_intelligence.protocols.graph_synthetic import synthetic_graph
from dsi_intelligence.protocols.graph_view import dependencies_of, invalidated, shared_dependencies, support_for, timeline_of

CLAIM = {"subject": "swap-v1", "predicate": "version_of", "object": "swap"}
ALPHA = {"subject": "alpha-v1", "predicate": "version_of", "object": "alpha"}
ROOT = f"src_{'1' * 32}"
NOT_STATED = {"status": "abstained", "code": "not_stated"}


def second_source(x: GraphEdit) -> None:
    x.r("swap-v")["sources"].append({"source_id": "s-method", "locator": "line 1"})
    x.r("swap-v")["known_at"] = day(6)


def test_copies_with_the_same_bytes_are_one_origin_whatever_group_was_written_down_for_them() -> None:
    def same_bytes(x: GraphEdit) -> None:
        second_source(x)
        x.s("s-method")["digest"] = x.s("s-swap")["digest"]

    assert support_for(graph_view(25, graph=checked(second_source)), **CLAIM)["support"] == "corroborated"
    s = support_for(graph_view(25, graph=checked(same_bytes)), **CLAIM)
    assert (s["support"], s["sources"], len(s["origins"])) == ("single_origin", 2, 1)

    # Two groups that share one copy anywhere are connected everywhere.
    def chained(x: GraphEdit) -> None:
        second_source(x)
        x.copy("sources", x.s("s-method"), id="s-copy", digest=x.s("s-swap")["digest"], record_id="doc.s-copy")

    assert support_for(graph_view(25, graph=checked(chained)), **CLAIM)["support"] == "single_origin"
    assert support_for(graph_view(25), **{**CLAIM, "object": "lend"}) == NOT_STATED


def test_separate_relations_that_repeat_one_statement_do_not_add_an_origin() -> None:
    s = support_for(graph_view(25, graph=checked(lambda x: x.copy("relations", x.r("swap-v"), id="r-again"))), **CLAIM)
    assert len(s["relation_ids"]) == 2 and s["support"] == "single_origin"


def test_a_withdrawn_source_takes_its_copies_along_and_a_record_that_a_reader_cannot_see_does_not() -> None:
    def copy(x: GraphEdit) -> None:
        x.s("s-mirror")["digest"] = x.s("s-swap")["digest"]
        x.r("swap-v")["sources"].append({"source_id": "s-mirror", "locator": "line 1"})

    x = checked(copy)
    assert support_for(graph_view(25, graph=x, withdrawn=["s-swap"]), **CLAIM) == NOT_STATED
    assert support_for(graph_view(25, graph=x, hidden=["doc.s-swap"]), **CLAIM)["sources"] == 1
    assert any(r["relation_id"] == "r-swap-v" for r in invalidated(x, withdrawn=["doc.s-swap"], cause="notice.1", at=day(25)))


def test_contract_versions_and_governance_decisions_have_a_history_that_knows_nothing_from_later() -> None:
    def history(n: int, **o: Any) -> dict[str, Any]:
        return timeline_of(synthetic_graph(), subject="pool-one", predicate="implemented_by", known_at=day(n), **o)

    def steps(n: int) -> list[tuple[str, str]]:
        return [(s["object"], s["state"]) for s in history(n)["steps"]]

    assert steps(11) == [("impl-one-1", "current")]
    assert steps(13) == [("impl-one-1", "current"), ("impl-one-2", "scheduled")]
    assert steps(18) == [("impl-one-1", "ended"), ("impl-one-2", "current")]
    assert history(18, withdrawn=["s-chain", "s-chain-2"])["status"] == "abstained" and history(1)["status"] == "abstained"
    assert code(lambda: timeline_of(synthetic_graph(), subject="a", predicate="x", known_at=day(1))) == "unknown_predicate"
    assert sorted(r["object"] for r in graph_view(18)["from"]["gov-upgrade"]) == ["dao", "pool-one"]
    assert any(r["relation_id"] == "r-gov-what" for r in graph_view(13)["scheduled"])


def test_shared_infrastructure_is_what_can_reach_every_one_of_the_entities() -> None:
    v = graph_view(20)
    r = shared_dependencies(v, ["market-one", "market-l2"])
    assert "dao" in [x["entity"] for x in r["shared"]]
    for s in r["shared"]:
        for x in s["reaches"]:
            assert any(d["entity"] == s["entity"] for d in dependencies_of(v, x["of"])["dependencies"])
    assert shared_dependencies(v, ["market-one"])["code"] == "two_entities_needed"
    assert shared_dependencies(v, ["market-one", "none"])["code"] == "unknown_entity"


def build(**o: Any) -> dict[str, Any]:
    return build_graph(**{"graph_id": "graph.alpha", "passages": PASSAGES, "entities": ENTITIES, "assertions": [says()], **o})


def why(**o: Any) -> list[str]:
    r = build(**o)
    assert r["graph"] is None and r["weakened"] == []
    return [x["reason"] for x in r["problems"]]


def quoting(record_id: Any, quote: Any) -> dict[str, Any]:
    return {"assertions": [says(support=[{"record_id": record_id, "quote": quote}])]}


def with_address(text: str, value: Any = REAL, **o: Any) -> dict[str, Any]:
    c = entity("c", "contract", "C", network="eip155:1", address={"value": value, "source_id": "doc.one"})
    return {"passages": [passage("doc.one", f"{text} first version of Alpha", **o)], "entities": [*ENTITIES, c]}


def test_a_graph_from_released_records_takes_source_citation_and_place_from_the_record() -> None:
    r = build()
    g = r["graph"]
    assert r["problems"] == [] and g["relations"][0]["sources"] == [{"source_id": "doc.one", "locator": "characters 16 to 38"}]
    assert len(g["sources"]) == 1 and g["sources"][0]["citation"] == PASSAGES[0]["citation"] and g["sources"][0]["record_id"] == "doc.one"
    two = [{"record_id": "doc.one", "quote": "first version of Alpha"}, {"record_id": "doc.two", "quote": "lists Alpha V1 as a version"}]

    def support(passages: list[Any]) -> str:
        return support_for(graph_view(5, graph=build(passages=passages, assertions=[says(support=two)])["graph"]), **ALPHA)["support"]

    assert support(PASSAGES) == "corroborated"
    assert support([{**x, "lineage": [x["citation"]["source_id"], ROOT]} for x in PASSAGES]) == "single_origin"


def test_a_relation_without_its_words_with_a_dead_source_or_with_a_false_observation_makes_no_graph() -> None:
    assert why(**quoting("doc.none", "first version of Alpha")) == ["record_not_released"]
    assert why(**quoting("doc.one", "second version of Alpha")) == ["quote_not_in_record"]
    for short in ("Alpha", "is    \n   the", None, 1, ["first version of Alpha"]):
        assert why(**quoting("doc.one", short)) == ["quote_too_short"], short
    assert why(passages=[{**PASSAGES[0], "source_state": "superseded"}]) == ["source_state_not_usable"]
    unseen = {"passages": [{**PASSAGES[0], "source_state": "proposed"}], "assertions": [says(evidence_status="observed")]}
    assert why(**unseen) == ["observation_not_verified"]
    for a in ({**says(), "note": "x"}, None, [], {}, says(support="x")):
        assert why(assertions=[a]) == ["assertion_malformed"]
    assert "graph_malformed" in why(assertions=[says(support=[])])[0]
    assert code(lambda: must_build_graph(graph_id="graph.a", passages=[], entities=ENTITIES, assertions=[says()])) == "graph_not_supported"


def test_an_address_has_to_be_in_its_record_and_an_earlier_relation_cannot_be_changed_or_dropped() -> None:
    assert build(**with_address(REAL.upper().replace("0X", "0x")))["graph"]
    assert why(**with_address("No address.")) == ["address_not_in_record"]
    previous = build()["graph"]
    assert build(previous=previous)["graph"]
    assert why(previous=previous, assertions=[says(review_expires_at="2026-10-01T00:00:00Z")]) == ["history_rewritten"]
    assert build(previous=previous, assertions=[], entities=[])["graph"]["relations"] == previous["relations"], "what was said stays"
    assert build(previous=previous, assertions=[says(), says(id="r-two", replaces="r-one", known_at=day(4))])["graph"]


@pytest.mark.parametrize("o", [{}, {"withdrawn": ["s-link-a"]}, {"hidden": ["doc.s-link-a"]}])
def test_a_withdrawn_copy_still_connects_its_groups(o: Any) -> None:
    def link(x: GraphEdit) -> None:
        second_source(x)
        for id_, of in (("s-link-a", "s-swap"), ("s-link-b", "s-method")):
            x.copy("sources", x.s("s-method"), id=id_, upstream_group=x.s(of)["upstream_group"], digest="e" * 64, record_id=f"doc.{id_}")

    assert support_for(graph_view(25, graph=checked(link), **o), **CLAIM)["support"] == "single_origin"
    assert shared_dependencies(graph_view(20), ["market-one", "market-one"])["code"] == "two_entities_needed"


def test_a_replaced_record_one_whose_review_ends_earlier_and_a_longer_number_are_no_evidence() -> None:
    assert why(passages=[PASSAGES[0], {**PASSAGES[1], "supersedes": ["doc.one"]}]) == ["source_state_not_usable"]
    assert why(passages=[{**PASSAGES[0], "review_expires_at": day(10)}]) == ["review_outlasts_its_sources"]
    assert why(**with_address(f"Transaction {REAL}{'cd' * 12}.")) == ["address_not_in_record"]
    assert why(**with_address(f"At {REAL}.", source_state="rejected"), assertions=[]) == ["source_state_not_usable"]


def test_a_graph_goes_on_after_a_source_was_withdrawn_and_its_origin_is_not_forgotten() -> None:
    previous = build(passages=[{**x, "lineage": [x["citation"]["source_id"], ROOT]} for x in PASSAGES])["graph"]
    third = passage("doc.three", "Another text says that Alpha V1 is a version of Alpha.", lineage=[PASSAGES[0]["citation"]["source_id"]])
    two = says(id="r-two", support=[{"record_id": "doc.two", "quote": "lists Alpha V1 as a version"}], known_at=day(4))
    after = build(previous=previous, passages=[PASSAGES[1], third], entities=[], assertions=[two])
    assert after["problems"] == [] and after["weakened"] == [{"relation_id": "r-one", "source_id": "doc.one", "reason": "not_released"}]
    assert [r["id"] for r in after["graph"]["relations"]] == ["r-one", "r-two"]
    assert [r["id"] for r in graph_view(5, graph=after["graph"], withdrawn=["doc.one"])["relations"]] == ["r-two"]
    changed = [{**PASSAGES[0], "digest": "f" * 64}]
    assert why(previous=previous, passages=changed, assertions=[], entities=[]) == ["record_text_changed"]
    assert why(assertions=[says(), says()]) == ["assertion_listed_twice"]


def test_places_count_utf16_units_as_the_stored_records_do() -> None:
    p = passage("doc.one", "\U0001f600\U0001f600 first version of Alpha")
    assert build(passages=[p])["graph"]["relations"][0]["sources"][0]["locator"] == "characters 5 to 27"
