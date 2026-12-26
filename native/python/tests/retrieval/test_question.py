from __future__ import annotations

import pytest
from retrieval.retrieval_support import Code, memory_store, run

from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import REVISION, chunk_of, document_of
from dsi_intelligence.retrieval.bench.independent import INDEPENDENT, independent_pools
from dsi_intelligence.retrieval.bench.scoring import evaluate
from dsi_intelligence.retrieval.interface import result_problems
from dsi_intelligence.retrieval.pack import pack_context
from dsi_intelligence.retrieval.question import answer_form, names_in, parts_of_question, with_subject
from dsi_intelligence.retrieval.retriever import Retriever, create_retriever

T = "2026-03-01T00:00:00Z"
POOL = {
    "doc.one": "Audit 1 of Marlow Pay covered the vault code. It found no high issue.", "doc.fee": "Marlow Pay charges a fee of 3 percent for each transfer.",
    "doc.key": "The Marlow Pay council holds the upgrade key.", "doc.queue": "Marlow Pay requests wait in a queue before they are paid.",
    "doc.other": "Seagrass is a storage network with rented disks.",
}


def over(texts: dict[str, str]) -> Retriever:
    docs = [document_of({"id": i, "title": i, "topic": "protocol-architecture", "text": t, "valid_from": "2026-01-02T00:00:00Z"}) for i, t in texts.items()]
    return create_retriever(documents={"store": memory_store(docs), "purpose": "engineering", "audience": "programme"}, exclusion=exclusion_list(version="q"), config={"cache_size": 0})


def of_documents(documents: list[dict], code: list[dict] | None = None) -> Retriever:
    return create_retriever(
        documents={"store": memory_store(documents), "purpose": "engineering", "audience": "programme"}, code=Code([chunk_of({"start_line": 1, **c}) for c in code or []]),
        exclusion=exclusion_list(version="q"), config={"cache_size": 0},
    )


def pool(docs: list[dict], code: list[dict] | None = None) -> Retriever:
    return of_documents([document_of({"title": d["id"], "topic": "t", "valid_from": "2026-01-02T00:00:00Z", **d}) for d in docs], code)


def ask(r: Retriever, query: str, **o) -> dict:
    return run(r.search(query=query, as_of=T, revision=REVISION, **o))


def alone(r: Retriever, query: str, **o) -> dict:
    return run(r.search(query=query, as_of=T, **o))


def states(x: dict) -> list[str]:
    return [p["status"] for p in x["parts"]]


CODE = [{"id": "code.rate", "path": "src/rate.mjs", "text": "export function supplyRate(a) { return a * 2; }"}]


def test_a_question_is_cut_only_where_a_second_question_starts() -> None:
    assert parts_of_question("What does X charge, and who can change Y soon?") == ["What does X charge", "who can change Y soon?"]
    for one in ("How do bridges and oracles fail?", "What is the fee and why?"):
        assert len(parts_of_question(one)) == 1, one
    assert len(parts_of_question(" and ".join(["what is the fee"] * 6))) == 1, "too many parts are no parts"
    assert with_subject(["Why did the Marlow market stop", "how much was lost?"])[1] == {"text": "how much was lost?", "names": [["marlow"]], "search": "how much was lost? marlow"}


def test_names_are_capitals_inside_a_sentence_versions_and_numbered_things() -> None:
    names = lambda q: [" ".join(n) for n in names_in(q)]
    assert names("What did audit 2 of Marlow V3 find in March?") == ["audit 2", "marlow", "v3"]
    assert names("How long is it on 5 February") == [] and names("Which team is it? What happens then") == []


@pytest.mark.parametrize(("question", "text", "fits"), [
    ("How many validators sign?", "Of the thirteen validators, nine sign.", True), ("How many validators sign?", "In 2026 the vault moved. The validators sign.", False),
    ("When was the fee cut?", "It was cut on 3 March.", True), ("When was the fee cut?", "It was cut.", False),
    ("Who can pause it?", "The council can pause it.", True), ("Who can pause it?", "It can be paused.", False),
    ("Which firm did the audit?", "The audit found one issue.", False), ("What did the fourth audit find?", "The second audit found one issue.", False),
    ("Which exchange lists the token?", "The token is a claim on collateral.", False),
])
def test_the_form_of_an_answer(question: str, text: str, fits: bool) -> None:
    form = answer_form(question)
    assert form is not None and bool(form(text)) is fits


def test_a_question_without_a_form_asks_for_none() -> None:
    assert answer_form("Explain the queue") is None
    # Added: i, k and s are letters for every rule, so a question word is a whole word next to them.
    assert answer_form("skwho paused it?") is None and answer_form("(who can pause it?") is not None


def test_a_passage_about_another_number_or_without_the_kind_of_answer_does_not_support_one() -> None:
    r = over(POOL)
    for query, status in (("What did audit 1 of Marlow Pay find?", "ok"), ("What did audit 2 of Marlow Pay find?", "refused"),
                          ("Who holds the Marlow Pay upgrade key?", "ok"), ("How long do Marlow Pay requests wait in the queue?", "refused")):
        assert alone(r, query)["status"] == status, query


def test_a_compound_question_says_which_part_has_no_evidence_and_one_part_never_carries_the_other() -> None:
    x = alone(over(POOL), "What fee does Marlow Pay charge for a transfer, and how long do Marlow Pay requests wait in the queue?")
    assert x["status"] == "ok" and states(x) == ["supported", "insufficient_evidence"] and x["parts"][0]["passages"] == ["doc.fee"]
    assert result_problems(x) == [] and [p["id"] for p in x["passages"] if p["supported"]] == ["doc.fee"]
    assert "parts" not in alone(over(POOL), "What fee does Marlow Pay charge?")


def test_a_revision_filter_gives_that_revision_or_nothing() -> None:
    r, q = over(POOL), "What fee does Marlow Pay charge for a transfer?"
    revision = alone(r, q)["passages"][0]["source"]["revision"]
    assert alone(r, q, filters={"revisions": [revision]})["status"] == "ok"
    assert alone(r, q, filters={"revisions": ["no-such-revision"]})["status"] == "refused"
    assert alone(r, q, filters={"revisions": []})["code"] == "invalid_filter"


@pytest.mark.parametrize(("half", "answered", "abstained"), [("tuned_on", 0.75, 9), ("scored_once", 0.7, 7)])
def test_the_independent_set_results_do_not_fall_and_every_citation_resolves(half: str, answered: float, abstained: int) -> None:
    r = create_retriever(**independent_pools())
    x = run(evaluate(r, queries=INDEPENDENT[half], revision=REVISION))
    assert x["invalid_citations"] == 0 and x["answered_recall"] >= answered and x["correct_abstentions"] >= abstained
    compound = [q for q in INDEPENDENT[half] if q["kind"] == "compound"]
    assert compound
    for q in compound:
        y = run(r.search(query=q["query"], revision=REVISION, as_of=q["as_of"]))
        assert y["status"] != "ok" or pack_context(query=q["query"], result=y, budget_tokens=2000)["ok"]


def test_a_pair_of_code_and_explanation_supports_its_own_part_only() -> None:
    a = ask(pool([{"id": "doc.rate", "text": "The supply rate is the interest that lenders earn on deposits after the reserve share."}], CODE),
            "What interest do lenders earn from supplyRate on deposits, and who audited the liquidation engine?")
    assert states(a) == ["supported", "insufficient_evidence"] and sorted(a["parts"][0]["passages"]) == ["code.rate", "doc.rate"]
    b = ask(pool([{"id": "doc.cap", "text": "The borrow cap is the ceiling on total loans, set by the risk council after each review."}], CODE),
            "What penalty does supplyRate apply to late lenders, and what ceiling on total loans does borrowCap set?")
    assert b["status"] == "refused"


def test_the_first_part_takes_the_name_of_the_next_one() -> None:
    x = ask(pool([{"id": "doc.sea", "text": "Seagrass has a fee of 5 percent for each transfer."}, {"id": "doc.key", "text": "The Marlow Pay council controls the upgrade key."}]),
            "What is the fee for each transfer, and who controls the upgrade key of Marlow Pay?")
    assert states(x) == ["insufficient_evidence", "supported"]


def test_in_a_compound_result_disputes_copies_the_source_cap_and_a_small_k_are_visible() -> None:
    fee, key = "What fee does Marlow Pay charge for a transfer, and who holds the Marlow Pay upgrade key?", {"id": "doc.key", "text": "The Marlow Pay council holds the upgrade key."}
    side = lambda i, n, stance: {"id": i, "text": f"Marlow Pay does charge a fee of {n} percent for a transfer.", "claim": "claim.fee", "stance": stance}
    d = ask(pool([side("doc.yes", 3, "supports"), side("doc.no", 4, "disputes"), key]), fee)
    assert sorted(d["parts"][0]["passages"]) == ["doc.no", "doc.yes"] and d["parts"][1]["passages"] == ["doc.key"]
    assert sorted(states(ask(pool([{"id": "doc.fee", "text": POOL["doc.fee"]}, key]), fee, k=1))) == ["not_shown", "supported"]
    text = "It is 3 percent for each transfer and the council holds it."
    twins = ask(pool([{"id": "doc.a", "title": "Marlow Pay transfer fee charge", "text": text}, {"id": "doc.b", "title": "Marlow Pay upgrade key holds", "text": text}]), fee)
    assert len(twins["passages"]) == 1 and twins["evidence"]["passages"] == 1 and len(twins["passages"][0]["copies"]) == 1
    many = [document_of({"id": f"doc.m{i}", "title": "m", "topic": "t", "valid_from": "2026-01-02T00:00:00Z", "source_id": "src_" + "1" * 32,
                         "text": f"Marlow Pay does charge a transfer fee of {i} percent." if i % 2 else f"The Marlow Pay council {i} holds the upgrade key."}) for i in range(8)]
    assert 0 < len(ask(of_documents(many), fee)["passages"]) <= 3
