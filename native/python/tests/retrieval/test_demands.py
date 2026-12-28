"""What a passage has to say before it can answer: a cause, an amount, a duration, a name."""

from __future__ import annotations

import asyncio

import pytest
from retrieval.test_question import T, alone

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import REVISION, document_of, load_cases, memory_store, pools_of
from dsi_intelligence.retrieval.bench.support import GATE, SETS, _row, calibrate, choose, evaluate_support, gate_problems, summary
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
    ("Why did the bridge stop?", "The bridge stopped because of a fault. The operator has not published a cause.", False),
    ("What fee does the bridge charge?", "The bridge moves 400 tokens each day.", False), ("What fee does the bridge charge?", "It costs 3 points.", True),
    ("What fee does the bridge charge?", "The fee is set by the council.", False), ("What is the supply cap?", "It may hold up to 30 million.", True),
    ("What was the reserve in January 2026?", "In March 2026 the reserve was 40.", False), ("What was the reserve in January 2026?", "The reserve is 40.", True),
    ("Who chairs the council?", "The council sets the fee.", False), ("Who chairs the council?", "Ada Quill chairs the council.", True),
    ("Why did the bridge stop?", "The team ate because of hunger. It rained. It snowed. It thawed. The bridge stopped.", False),
    ("How much of the 500 was lost?", "Of the 500 a part was lost.", False), ("What is the name of the auditor of Ada Quill?", "Ada Quill has an auditor.", False),
    ("What is the name of the auditor?", "The auditor came after March Marlow says.", False),
    ("Why does the token trade lower?", "The token trades lower when the queue is long.", True),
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


def test_fewer_shared_words_are_enough_when_the_demand_is_met() -> None:
    texts = {"doc.halt": "The Marlow bridge halted because a disk was full."}
    question = "Why was the Marlow bridge halted with little warning?"
    assert alone(over(texts), question)["status"] == "ok"
    assert alone(over(texts, demand_coverage=0.45), question)["status"] == "refused" == alone(over(texts, demands=False), question)["status"]


def test_a_reason_that_is_not_valid_yet_does_not_count() -> None:
    question = "Why did the Marlow bridge stop on 6 February?"
    cause = {"id": "doc.cause", "title": "c", "topic": "t", "text": "The Marlow bridge stopped on 6 February because a disk was full."}
    for start, status in (("2026-01-02T00:00:00Z", "ok"), ("2027-01-02T00:00:00Z", "refused")):
        documents = {"store": memory_store([document_of({**cause, "valid_from": start})]), "purpose": "engineering", "audience": "programme"}
        r = create_retriever(documents=documents, exclusion=exclusion_list(version="q"), config={"cache_size": 0, "demands": True})
        assert alone(r, question)["status"] == status


@pytest.mark.parametrize(("name", "on", "answered", "refused"), [
    ("development", False, 27, 18), ("development", True, 15, 14), ("opened", False, 30, 13), ("opened", True, 19, 8),
])
def test_the_published_result_is_the_real_one_and_misses_the_gate(name: str, on: bool, answered: int, refused: int) -> None:
    cases = load_cases(SETS[name])
    r = create_retriever(**pools_of(cases, exclusion_list(version="q")), config={"cache_size": 0, "demands": on})
    out = asyncio.run(evaluate_support(r, questions=cases["questions"], revision=REVISION, as_of="2026-03-01T00:00:00Z"))
    assert (out["unanswerable"], out["answered_without_an_answer"], out["refused_with_an_answer"], out["invalid_citations"]) == (45, answered, refused, 0)
    assert "abstention_recall" in gate_problems(out), "it now passes: that is no proof, because both sets are spent"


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
    # Four of seven were answered, one of them rightly.
    assert (s["false_answer_rate"], s["coverage"], s["answer_accuracy"]) == (0.6, 0.5714, 0.25)


def test_the_gate_refuses_what_was_not_measured() -> None:
    good = {**GATE, "citations": 5}
    assert gate_problems(good) == [] and gate_problems({}) == ["abstention_recall", "abstention_precision", "answered_correctly", "invalid_citations"]
    assert gate_problems({**good, "invalid_citations": 1}) == ["invalid_citations"] == gate_problems({**good, "citations": 0})


def test_a_setting_is_never_chosen_for_its_recall_alone() -> None:
    def point(recall: float, precision: float, correct: float) -> dict[str, float]:
        return {"abstention_recall": recall, "abstention_precision": precision, "answered_correctly": correct}

    refuses_everything, useful, good = point(1, 0.5, 0), point(0.6, 0.76, 0.7), point(0.86, 0.76, 0.66)
    assert choose([refuses_everything, useful]) == 1 and choose([refuses_everything, useful, good]) == 2
    assert choose([useful, {**useful, "abstention_recall": 0.7}]) == 1 and choose([point(0.24, 0.55, 0.71), point(0.67, 0.68, 0.64)]) == 1 and choose([useful, useful]) == 0


def test_no_threshold_reaches_the_gate_in_a_world_that_it_was_not_chosen_on() -> None:
    out = asyncio.run(calibrate())
    got = {n: (h["held_out"]["abstention_recall"], h["held_out"]["answered_correctly"], h["held_out"]["false_answer_rate"]) for n, h in out["held_out"].items()}
    assert got == {"development": (0.6667, 0.6444, 0.3333), "opened": (0.5778, 0.7333, 0.4222)}
    assert all("abstention_recall" in h["misses"] for h in out["held_out"].values()) and out["allows_a_default"] is False
    assert out["answered_correctly_at_gate_recall"] == {"development": 0.3778, "opened": 0.1778}
    with pytest.raises(DsiError) as e:
        asyncio.run(calibrate({"development": SETS["development"]}))
    assert e.value.code == "calibration_needs_two_worlds"
