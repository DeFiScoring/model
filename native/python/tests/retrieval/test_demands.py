"""What a passage has to say before it can answer: a cause, an amount, a duration, a name."""

from __future__ import annotations

import pytest
from retrieval.test_question import T, alone

from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import document_of, memory_store
from dsi_intelligence.retrieval.bench.support import GATE, _row, gate_problems, summary
from dsi_intelligence.retrieval.demands import demands_of
from dsi_intelligence.retrieval.retriever import Retriever, create_retriever

MARLOW = {
    "doc.halt": "On 6 February 2026 the Marlow bridge stopped for three hours. Transfers waited until the evening.",
    "doc.council": "The Marlow council has seven members. Four signatures change the bridge fee.",
    "doc.fee": "Since 15 February 2026 the Marlow bridge fee is 3 basis points for each transfer.",
}


def over(texts: dict[str, str], **config: object) -> Retriever:
    docs = [document_of({"id": i, "title": i, "topic": "t", "text": t, "valid_from": "2026-01-02T00:00:00Z"}) for i, t in texts.items()]
    documents = {"store": memory_store(docs), "purpose": "engineering", "audience": "programme"}
    return create_retriever(documents=documents, exclusion=exclusion_list(version="q"), config={"cache_size": 0, "demands": True, **config})


@pytest.mark.parametrize(("question", "text", "met"), [
    ("Why did the bridge stop?", "The bridge stopped because a disk was full.", True), ("Why did the bridge stop?", "The bridge stopped on 6 February.", False),
    ("Why was the fee cut?", "Since 15 February 2026 the fee is 3 points.", False), ("What caused the halt?", "The halt lasted three hours.", False),
    ("How much was lost?", "The pool lost 40,000 dollars.", True), ("How much was lost?", "On 6 February 2026 it stopped for three hours.", False),
    ("How much was lost in audit 2?", "Audit 2 covered v3 in 2026.", False), ("How much of the 500 was lost?", "There were 500 at the start.", False),
    ("How much of the 500 was lost?", "Of the 500, it lost 20.", True), ("How long did it stop?", "It stopped for three hours.", True),
    ("How long did it stop?", "It stopped on 6 February 2026 and lost 400.", False), ("What are the names of the members?", "It has seven members.", False),
    ("What are the names of the members?", "The members are Ada Quill and Bo Marsh.", True),
])
def test_the_text_has_to_hold_the_kind_of_thing_that_was_asked(question: str, text: str, met: bool) -> None:
    demands = demands_of(question)
    assert demands and all(d.met(text) for d in demands) is met


def test_a_question_without_such_a_form_demands_nothing() -> None:
    assert demands_of("Explain the queue of the bridge") == [] == demands_of("bridge fee")


@pytest.mark.parametrize(("question", "missing"), [
    ("Why did the Marlow bridge stop on 6 February?", "cause"), ("How much did the Marlow bridge lose when it stopped on 6 February 2026?", "amount"),
    ("Give me the names of the Marlow council members", "name"),
])
def test_the_result_says_what_no_passage_stated(question: str, missing: str) -> None:
    assert alone(over(MARLOW, demands=False), question)["status"] == "ok", "without the rule it answers"
    r = alone(over(MARLOW), question)
    assert r["status"] == "refused" and r["code"] == "insufficient_evidence" and r["gaps"] == [{"query": question, "missing": [missing]}]


def test_one_part_can_be_answered_while_the_other_names_its_gap() -> None:
    r = alone(over(MARLOW), "What is the Marlow bridge fee for each transfer, and why did the Marlow bridge stop on 6 February?")
    assert [p["status"] for p in r["parts"]] == ["supported", "insufficient_evidence"]
    assert [g["missing"] for g in r["gaps"]] == [["cause"]] and "doc.fee" in r["parts"][0]["passages"]


def test_the_rule_is_off_unless_it_is_asked_for_and_then_nothing_changes() -> None:
    docs = {"documents": {"store": memory_store([]), "purpose": "engineering", "audience": "programme"}}
    assert create_retriever(**docs).config["demands"] is False
    assert "gaps" not in alone(over(MARLOW, demands=False), "Why did the Marlow bridge stop on 6 February?") and T


def test_the_score_counts_refusals_and_half_answers_as_the_protocol_says() -> None:
    p = {"id": "doc.a", "supported": True}
    ok, no = {"status": "ok", "passages": [p]}, {"status": "refused", "passages": [], "unsupported": ["doc.a"]}
    half = {"status": "ok", "passages": [p], "parts": [{"status": "supported", "passages": ["doc.a"]}, {"status": "insufficient_evidence", "passages": []}]}
    q = {"id": "q", "kind": "x", "expected": ["doc.a"]}
    rows = [_row(q, ok), _row(q, no), _row({**q, "expected": []}, ok), _row({**q, "expected": []}, no), _row({**q, "unanswered_part": 1}, half),
            _row({**q, "unanswered_part": 0}, half), _row({**q, "unanswered_part": 1}, ok)]
    s = summary(rows)
    assert (s["answerable"], s["unanswerable"], s["answered_without_an_answer"], s["refused_with_an_answer"]) == (2, 5, 3, 1)
    assert s["abstention_recall"] == 0.4 and s["abstention_precision"] == 0.6667 and s["answered_correctly"] == 0.5 and s["other_part_answered"] == 1


def test_the_gate_refuses_what_was_not_measured() -> None:
    good = {**GATE, "citations": 5}
    assert gate_problems(good) == [] and gate_problems({}) == ["abstention_recall", "abstention_precision", "answered_correctly", "invalid_citations"]
    assert gate_problems({**good, "invalid_citations": 1}) == ["invalid_citations"] == gate_problems({**good, "citations": 0})
