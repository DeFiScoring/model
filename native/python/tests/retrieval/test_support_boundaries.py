"""Synthetic regressions for passage-specific support, scoped ranking and benchmark accounting."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from retrieval.retrieval_support import AT, NONE, Reranker, ask, doc, ids, pool, run

from dsi_intelligence.retrieval.bench import scoring
from dsi_intelligence.retrieval.bench.corpus import REVISION
from dsi_intelligence.retrieval.pack import pack_context
from dsi_intelligence.retrieval.retriever import create_retriever

INDEPENDENT = {"independent_support": True}
QUESTION = "How many checkpoints does the Marlow V3 bridge have?"


def dispute() -> dict:
    return pool([
        doc("v3", "The Marlow V3 bridge has 4 checkpoints.", claim="claim.checkpoints", stance="supports"),
        doc("v2", "The Marlow V2 fee schedule is disputed.", claim="claim.checkpoints", stance="disputes"),
    ])


def test_dispute_context_cannot_inherit_support_and_is_still_packed() -> None:
    r = create_retriever(documents=dispute(), exclusion=NONE, config=INDEPENDENT)
    result = ask(r, QUESTION, k=1)
    assert ids(result) == ["doc.v3", "doc.v2"]
    assert [(p["supported"], p["disputed"]) for p in result["passages"]] == [(True, True), (False, True)]
    packed = pack_context(query=QUESTION, result=result, budget_tokens=600)
    assert [(c["id"], c["supported"]) for c in packed["citations"]] == [("doc.v3", True), ("doc.v2", False)]


def test_withdrawal_of_support_mid_rank_does_not_promote_the_other_stance() -> None:
    source = dispute()
    reranker = Reranker(lambda _q, ts: source["store"].withdraw("doc.v3") or [0.9 for _ in ts])
    result = ask(create_retriever(documents=source, exclusion=NONE, reranker=reranker, config=INDEPENDENT), QUESTION, k=1)
    assert (result["status"], result["code"], result["passages"]) == ("refused", "insufficient_evidence", [])
    assert {"id": "doc.v3", "reason": "withdrawn_during_query"} in result["excluded"]


@pytest.mark.parametrize("text", ["The Marlow V2 bridge has 4 checkpoints.", "The Marlow V3 bridge is audited."])
def test_rerank_threshold_alone_cannot_authorize_the_wrong_version_or_answer_form(text: str) -> None:
    source = pool([doc("a", text)])
    r = create_retriever(documents=source, exclusion=NONE, config={**INDEPENDENT, "min_rerank": 0.5}, reranker=Reranker(lambda _q, ts: [0.99 for _ in ts]))
    assert ask(r, QUESTION)["code"] == "insufficient_evidence"
    current = pool([doc("a", "The Marlow V3 bridge has 4 checkpoints.")])
    good = create_retriever(documents=current, exclusion=NONE, config={**INDEPENDENT, "min_rerank": 0.5}, reranker=Reranker(lambda _q, ts: [0.99 for _ in ts]))
    assert ids(ask(good, QUESTION)) == ["doc.a"]


def test_conjunctive_graph_scope_is_distinct_from_expanding_any_entity() -> None:
    source = pool([doc(i, "The reserve factor is five percent.") for i in ("target", "other-chain", "other-protocol")])
    scopes = {"marlow": ["doc.target", "doc.other-chain"], "base": ["doc.target", "doc.other-protocol"], "core-market": ["doc.target"]}
    graph = SimpleNamespace(
        state=lambda: "generation-1", records=lambda name, _at, available: [i for i in scopes[name] if i in available] if name in scopes else None,
        match=lambda *_: {"entities": [], "ambiguous": [], "records": []},
    )
    r = create_retriever(documents=source, entities=graph, exclusion=NONE)
    assert ids(ask(r, "reserve factor", filters={"all_entities": ["marlow", "base", "core-market"]})) == ["doc.target"]
    union = ask(r, "reserve factor", filters={"entities": ["marlow", "base"]}, k=5)
    assert len(union["passages"]) == 1 and len(union["passages"][0]["copies"]) == 2
    assert ask(r, "reserve factor", filters={"all_entities": ["unknown"]})["code"] == "unknown_entity"


def test_graph_scope_changed_during_reranking_is_refused() -> None:
    source, state = pool([doc("target", "The reserve factor is five percent.")]), ["initial"]
    graph = SimpleNamespace(
        state=lambda: state, records=lambda *_: ["doc.target"],
        match=lambda *_: {"entities": [], "ambiguous": [], "records": []},
    )
    rerank = Reranker(lambda _q, ts: state.append("withdrawn") or [0.9 for _ in ts])
    r = create_retriever(documents=source, entities=graph, exclusion=NONE, reranker=rerank)
    result = ask(r, "reserve factor", filters={"entities": ["core-market"]})
    assert (result["status"], result["code"], result["passages"]) == ("refused", "retrieval_scope_changed", [])


def test_metrics_distinguish_ranked_and_packed_dispute_evidence() -> None:
    r = create_retriever(documents=dispute(), exclusion=NONE, config=INDEPENDENT)
    questions = [
        {"id": "known", "query": QUESTION, "kind": "dispute", "expected": ["doc.v3", "doc.v2"]},
        {"id": "no-deployment", "query": "Who audited the Resch V2 exchange?", "kind": "absent", "expected": []},
    ]
    report = run(scoring.evaluate(r, queries=questions, revision=REVISION, as_of=AT, k=1, budget_tokens=600, metrics=True))
    assert {k: report[k] for k in ("recall_at_k", "mrr_at_k", "ndcg_at_k", "citation_recall")} == {
        "recall_at_k": 0.5, "mrr_at_k": 1.0, "ndcg_at_k": 1.0, "citation_recall": 1.0,
    }
    assert (report["false_answers"], report["abstention_precision"], report["abstention_recall"]) == (0, 1.0, 1.0)


def test_metrics_do_not_count_repeated_ranks_or_unverified_citations() -> None:
    metrics = scoring._rank_metrics({"doc.target", "doc.other"}, [["doc.target"], ["doc.target"]], 2, {"doc.else"})
    assert metrics == {
        "recall_at_k": 0.5,
        "mrr_at_k": 1.0,
        "ndcg_at_k": pytest.approx(0.6131471928),
        "citation_recall": 0.0,
    }


def test_current_independently_supported_disagreement_is_preserved() -> None:
    source = pool([
        doc("a", "The Marlow V3 bridge has 4 checkpoints.", claim="claim.checkpoints", stance="supports"),
        doc("b", "The Marlow V3 bridge has 6 checkpoints.", claim="claim.checkpoints", stance="disputes"),
    ])
    reranker = Reranker(lambda _q, texts: [0.9] * len(texts))
    retriever = create_retriever(documents=source, exclusion=NONE, config={**INDEPENDENT, "min_rerank": 0.5}, reranker=reranker)
    result = ask(retriever, QUESTION, k=1)
    assert ids(result) == ["doc.a", "doc.b"]
    assert all(p["supported"] and p["disputed"] for p in result["passages"])
