"""Protocol, architecture, contradiction, time and history cases, the filters and the interface."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from retrieval.retrieval_support import AT, NONE, USE, Code, ask, doc, ids, memory_store, run

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval import command
from dsi_intelligence.retrieval.bench.corpus import REVISION, chunk_of, document_of
from dsi_intelligence.retrieval.bench.scale import measure_scale
from dsi_intelligence.retrieval.bench.scenarios import SCENARIOS, scenario_pools
from dsi_intelligence.retrieval.bench.scoring import evaluate
from dsi_intelligence.retrieval.contradictions import possible_conflicts
from dsi_intelligence.retrieval.filters import FILTER_NAMES
from dsi_intelligence.retrieval.interface import RETRIEVAL_INTERFACE, result_problems
from dsi_intelligence.retrieval.pack import pack_context
from dsi_intelligence.retrieval.rank import build_index
from dsi_intelligence.retrieval.retriever import Retriever, create_retriever
from dsi_intelligence.retrieval.vectors import build_vectors

SAME = "Bridges lock collateral on the source chain."


def make(docs: list[dict[str, Any]], extra=lambda p: p, **o: Any) -> tuple[Any, Retriever]:
    store = memory_store([extra(document_of(d)) for d in docs])
    return store, create_retriever(**{"documents": {"store": store, **USE}, "exclusion": NONE, **o})


def scenario(**config: Any) -> Retriever:
    return create_retriever(**scenario_pools(), config={"cache_size": 0, **config})


def on(day: int) -> dict[str, str]:
    return {"as_of": f"2026-01-{day}T00:00:00Z"}


def kinds(a: str, b: str) -> list[str]:
    return [x["kind"] for x in possible_conflicts([{"id": "a", "text": a}, {"id": "b", "text": b}])]


@pytest.mark.parametrize("filters", [
    {"topic": "x"}, {"constructor": ["x"]}, {"topics": []}, {"topics": "x"}, {"pool": "web"}, {"valid_from_after": "yesterday"}, {"entities": ["lend"]}, None, [],
], ids=repr)
def test_an_unknown_empty_or_malformed_filter_is_refused_and_never_ignored(filters: Any) -> None:
    _, r = make([doc("a", "Bridges lock collateral.")])
    x = ask(r, "bridges lock collateral", filters=filters)
    assert (x["status"], x["code"], x["passages"]) == ("refused", "invalid_filter", [])
    assert ask(r, "bridges lock collateral", filters={})["status"] == "ok"


def test_filters_narrow_by_metadata_and_time_and_an_unknown_value_does_not_match() -> None:
    docs = [doc("a", "Bridges lock collateral.", topic="x", confidence="high"), doc("b", "Bridges lock other collateral.", topic="y", valid_from="2026-03-01T00:00:00Z")]
    _, r = make(docs)
    of = lambda filters: ids(ask(r, "bridges lock collateral", filters=filters))
    assert of({"topics": ["x"]}) == ["doc.a"] and of({"confidence": ["high"]}) == ["doc.a"]
    assert of({"valid_from_after": "2026-02-01T00:00:00Z"}) == ["doc.b"] and of({"valid_from_before": "2026-02-01T00:00:00Z"}) == ["doc.a"]
    assert of({"source_ids": [document_of(docs[1])["citation"]["source_id"]]}) == ["doc.b"]
    none = ask(r, "bridges lock collateral", filters={"access_classes": ["public"]})
    assert none["code"] == "no_eligible_evidence" and none["filtered"] == 2 and "entities" in FILTER_NAMES


def test_a_path_filter_follows_directories_and_never_matches_a_prefix_of_a_name() -> None:
    chunks = [chunk_of({"id": f"code.{i}", "title": p, "path": p, "start_line": 1, "text": "export const bridgeLimit = 5;"}) for i, p in enumerate(("src/lib/a.mjs", "src/library/a.mjs"))]
    r = create_retriever(code=Code(chunks), exclusion=NONE)
    assert ids(ask(r, "`bridgeLimit`", filters={"paths": ["src/lib/"]})) == ["code.0"]


def test_a_filter_cannot_make_a_dispute_look_settled() -> None:
    _, r = make([doc("a", "The exit fee is five basis points.", claim="claim.fee", stance="supports", topic="x"),
                 doc("b", "The exit fee is nine basis points.", claim="claim.fee", stance="disputes", topic="y")])
    x = ask(r, "exit fee basis points", filters={"topics": ["x"]})
    assert ids(x) == ["doc.a"] and x["passages"][0]["disputed"] is True and x["passages"][0]["other_side"] == "not_available"


def test_copies_of_one_text_are_one_passage_with_every_citation_and_share_an_origin() -> None:
    lineage = {"doc.a": ["src_1"], "doc.b": ["src_2", "src_1"], "doc.c": ["src_3"]}
    store, r = make([doc("a", SAME), doc("b", SAME), doc("c", "Bridges lock collateral, and validators sign.")],
                    lambda p: {**p, "title": None, "lineage": lineage[p["id"]]}, config={"cache_size": 4})
    x = ask(r, "bridges lock collateral")
    first = next(p for p in x["passages"] if "copies" in p)
    assert len(x["passages"]) == 2 and len(first["copies"]) == 1 and sorted([first["id"], first["copies"][0]["id"]]) == ["doc.a", "doc.b"]
    assert x["evidence"] == {"passages": 2, "origins": 2} and r.resolve(first["copies"][0]["source"], as_of=AT)["ok"] is True
    store.withdraw(first["copies"][0]["id"])
    assert first["copies"][0]["id"] not in json.dumps(ask(r, "bridges lock collateral")["passages"])


def test_both_sides_of_a_claim_stay_visible_although_their_text_is_the_same() -> None:
    text = "The exit fee is five basis points."
    _, r = make([doc("a", text, claim="claim.fee", stance="supports"), doc("b", text, claim="claim.fee", stance="disputes")])
    assert len(ask(r, "exit fee basis points")["passages"]) == 2


def test_wording_hints_find_another_number_or_a_negation_and_stay_quiet_otherwise() -> None:
    base = "Example pools charge a swap fee of 30 basis points on every trade."
    assert kinds(base, base.replace("30", "5")) == ["number"]
    assert kinds("The pool owner can pause withdrawals at any time.", "The pool owner cannot pause withdrawals at any time.") == ["negation"]
    assert kinds(base, base) == [] and kinds(base, "Lending markets accept 5 kinds of collateral on the other network.") == []
    assert kinds("The limit is 1,000 tokens for each daily transfer.", "The limit is 1000 tokens for each daily transfer.") == []


def test_an_index_built_from_an_earlier_one_ranks_like_a_new_one_and_nothing_of_a_removed_passage_stays() -> None:
    docs = [document_of(doc(f"n{i}", f"Bridge note {i} about collateral {'limits' if i % 3 else 'secretword'} and feeds.")) for i in range(30)]
    after = [d for i, d in enumerate(docs) if i % 3] + [document_of(doc("new", "A new note about bridge limits."))]
    old = build_index(docs)
    old.hashed("bridge")
    again, fresh = build_index(after, previous=old), build_index(after)
    assert (again.reused, fresh.reused) == (20, 0)
    for arm in ("exact", "lexical", "hashed"):
        for q in ("bridge limits", "`n4`", "secretword feeds"):
            assert getattr(again, arm)(q) == getattr(fresh, arm)(q)
    assert not any("secretword" in t for t in again.analysed) and build_index(docs, dim=64, previous=old).reused == 0


def test_only_new_and_changed_passages_are_embedded_again_and_a_lost_right_ends_the_vector() -> None:
    sent: list[str] = []

    async def embed(texts: list[str], *, signal: Any = None) -> list[list[float]]:
        sent.extend(texts)
        return [[1, 0] for _ in texts]

    embedder = lambda version="1": SimpleNamespace(name="synthetic", version=version, model_digest="f" * 64, dim=2, learned=True, embed=embed)
    docs = [document_of(doc("a", "One.")), document_of(doc("b", "Two."))]
    view = lambda d, **o: memory_store(d, **o).view(use="embedding")
    first = run(build_vectors(embedder=embedder(), view=view(docs)))
    assert len(sent) == 2
    after = run(build_vectors(embedder=embedder(), view=view([docs[0], document_of(doc("b", "Changed."))]), previous=first))
    assert len(sent) == 3 and after["reused"] == 1
    run(build_vectors(embedder=embedder(), view=view([{**docs[0], "title": "Other title"}]), previous=first))
    assert len(sent) == 4, "the title is part of the embedded text"
    run(build_vectors(embedder=embedder("2"), view=view(docs), previous=first))
    assert len(sent) == 6
    less = run(build_vectors(embedder=embedder(), view=view(docs, no_embedding=["doc.a"]), previous=first))
    assert list(less["entries"]) == ["doc.b"]


def test_the_symbol_arm_puts_the_definition_first_and_the_entity_filter_follows_the_graph_and_its_time() -> None:
    assert ids(ask(scenario(arms=["symbol", "lexical"]), "`releaseGate`", **on(25)))[0] == "code.gate"
    r = scenario()
    swap = ask(r, "Which token do Example Swap V1 pools hold?", **on(25), filters={"entities": ["swap"]})
    assert ids(swap)[0] == "doc.s-swap" and "doc.swap-fee-b" not in ids(swap), "the graph does not link it"
    assert swap["entities"]["matched"] == ["swap-v1"]
    assert ask(r, "audit", **on(10), filters={"entities": ["audit-2"]})["code"] == "unknown_entity"
    assert ask(r, "What is the Lend Pool?", **on(25))["entities"]["ambiguous"] == ["lend pool"]
    with pytest.raises(DsiError, match="retrieval_arms"):
        create_retriever(**{**scenario_pools(), "entities": None}, config={"arms": ["entity"]})


def test_scenarios_resolve_their_citations_mark_disputes_and_never_show_the_contaminated_family() -> None:
    x = run(evaluate(scenario(), queries=SCENARIOS["queries"], revision=REVISION))
    assert x["invalid_citations"] == 0 and x["disputes_marked"] == x["disputes"] and x["budget_recall"] >= 0.9 and x["precision"] > 0.3
    assert [r["id"] for r in x["rows"] if r["answered"] != (r["recall"] is not None)] == [], "s19 and s28 failed before question.py"
    for q in SCENARIOS["queries"]:
        r = ask(scenario(), q["query"], as_of=q["as_of"], **({"filters": q["filters"]} if "filters" in q else {}))
        shown = json.dumps(r["passages"])
        assert "violet-harbour" not in shown and "doc.leak" not in shown and result_problems(r) == []
    assert x["by_kind"]["temporal"]["disputes"] == 0


def notice_result() -> dict[str, Any]:
    return ask(scenario(), "What does a revocation notice remove?", **on(25))


def test_the_interface_check_notices_a_changed_text_a_refusal_with_text_and_a_missing_warning_field() -> None:
    r = notice_result()
    assert RETRIEVAL_INTERFACE == "dsi.retrieval.v1" and r["status"] == "ok" and result_problems(r) == []
    assert result_problems({**r, "passages": [{**r["passages"][0], "text": "x"}]}) == ["passages[0].digest"]
    assert "refusal" in result_problems({**r, "status": "refused", "code": "x"})
    assert result_problems({k: v for k, v in r.items() if k != "degraded"}) == ["warnings"] and result_problems(None) == ["result"]
    assert pack_context(query="q", result=r, budget_tokens=2000)["ok"] is True


def test_the_commands_print_every_setting_with_one_budget_and_refuse_mixed_options() -> None:
    out: list[str] = []
    io = SimpleNamespace(out=out.append)
    assert run(command.run(["scenarios"], io)) == 0
    settings = json.loads(out[0])["settings"]
    assert len(settings) == 6 and len({(x["k"], x["budget_tokens"], x["query_digest"]) for x in settings.values()}) == 1
    for argv, code in ((["scale", "--passages", "x"], "invalid_arguments"), (["scale", "--passages", "9"], "invalid_arguments"), (["scale", "--passages", "10.5"], "invalid_arguments"),
                       (["bench", "--passages", "5"], "unknown_action"), (["scenarios", "--models", "x"], "unknown_action"), (["scale", "--rows"], "unknown_action"), ([], "unknown_action")):
        with pytest.raises(DsiError) as e:
            run(command.run(argv, io))
        assert (e.value.kind, e.value.code) == ("usage", code), argv
    m = run(measure_scale(passages=60, runs=1, queries=2))
    assert (m["changed"], m["reused"]) == (1, 59) and m["index_mib"] > 0


def test_a_new_title_with_the_same_text_changes_what_is_found() -> None:
    titled = lambda title: [document_of(doc("a", "Some text about limits.", title=title))]
    docs = titled("Zebra quorum")
    store = SimpleNamespace(view=lambda **o: memory_store(docs).view(**o), recheck=lambda _view, x: {"live": x})
    r = create_retriever(documents={"store": store, **USE}, exclusion=NONE)
    assert ask(r, "zebra quorum")["status"] == "ok"
    docs = titled("Walrus notes")
    assert ask(r, "zebra quorum")["status"] == "refused" and ask(r, "walrus notes")["status"] == "ok"


def test_an_entity_that_only_excluded_material_mentions_is_not_named() -> None:
    r = create_retriever(**{**scenario_pools(), "exclusion": exclusion_list(version="x", ids=["doc.s-swap"])})
    assert ask(r, "What is Example Swap V1?", **on(25))["entities"]["matched"] == []


def test_a_copy_with_a_warning_or_another_label_stays_a_passage_of_its_own() -> None:
    _, r = make([doc("a", SAME), doc("b", SAME, injection_suspect=True), doc("c", SAME, confidence="high")], lambda p: {**p, "title": None})
    x = ask(r, "bridges lock collateral")
    assert len(x["passages"]) == 3 and sum(p["injection_suspect"] for p in x["passages"]) == 1


def test_wording_hints_read_contractions_and_units_and_the_interface_check_survives_broken_passages() -> None:
    assert kinds("The pool owner can pause withdrawals at any time.", "The pool owner can't pause withdrawals at any time.") == ["negation"]
    assert kinds("The oracle price expires after 3600s on every network.", "The oracle price expires after 86400s on every network.") == ["number"]
    r = notice_result()
    assert result_problems({**r, "passages": [*r["passages"], None]})
    assert result_problems({**r, "passages": [{**r["passages"][0], "copies": [{"id": 1}]}]}) == ["passages[0].copies"]
    # Added: the legacy check stops with an error here, which a caller could take for something else than a malformed result.
    assert "excluded" in result_problems({**r, "excluded": [None]})
