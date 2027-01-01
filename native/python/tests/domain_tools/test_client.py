"""What the client does with odd answers and inexact values. The program is a function here, so this proves the client and not the engines."""

from __future__ import annotations

import copy
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
from assistant.assistant_support import ctx, run
from domain_tools.world import AS_OF, SEEN, WHO, question

from dsi_intelligence.assistant.ask import ask as answer
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.domain_tools.calls import Binding, Deployment, Evidence, exact
from dsi_intelligence.domain_tools.client import DomainTools, pinned
from dsi_intelligence.domain_tools.evidence import MAX_TEXT, CalculationSource, evidence_item, passage

Json = dict[str, Any]
PIN = {"version": "0.1.0", "digest": "b" * 64}
Q = question("liquidity.constant_product", {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"})
METHOD = {
    "id": Q["method"],
    "version": Q["method_version"],
    "units": "raw token units",
    "rounding": "down",
    "assumptions": ["one pool"],
    "sources": [{"definition": "a synthetic swap"}],
    "independent_reference": None,
}


def said(q: Json, result: Any = None, state: str = "calculated", reason: str | None = None) -> Json:
    """An answer in the right form. The figures are made up, because only the form matters here."""
    result = {"amount_out": "90", "slippage_ppm": "92000"} if result is None and state != "abstained" else result
    receipt = {
        "schema": "dsi.domain-receipt/1",
        "tool": {"name": "domain-tools", **PIN},
        "method": {**copy.deepcopy(METHOD), "id": q["method"], "version": q["method_version"]},
        **{k: q[k] for k in ("as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest")},
        "basis": "observed",
        "evidence_class": "deterministic_calculation",
        "call_digest": digest(q),
        "state": state,
        "reason": reason,
        "result_digest": digest(result),
        "limitation": "synthetic",
    }
    if "binding" in q:
        receipt.update(schema="dsi.domain-receipt/2", binding=copy.deepcopy(q["binding"]))
    return {"state": state, "reason": reason, "result": result, "receipt": receipt, "receipt_digest": digest(receipt)}


def tools(*answers: Json, seen: list[Any] | None = None, method: Json = METHOD) -> DomainTools:
    def ask(command: str, value: Any, revision: str | None, _deadline: Any) -> Any:
        if command == "methods":
            return {"schema": "dsi.domain-methods/1", "methods": [copy.deepcopy(method)], "unsupported": {}, "networks": []}
        if seen is not None:
            seen.append((command, value, revision))
        return {"answers": list(answers), "authority": {"operation": "domain_calculate", "decision": {"outcome": "allow"}, "policy_digest": "f" * 64}}

    return DomainTools(ask, {**WHO, "session": "5" * 64}, PIN)


def test_a_good_answer_passes_and_the_question_names_the_session() -> None:
    seen: list[Any] = []
    c = tools(said(Q), seen=seen).calculate(Q, classification="public")
    assert (c.ok, c.result["amount_out"]) == (True, "90")
    ((command, value, revision),) = seen
    assert (command, revision, value["session"], value["calls"]) == ("calculate", Q["revision"], "5" * 64, [Q])


def test_an_answer_that_does_not_belong_to_the_question_is_refused() -> None:
    def forged(change: Any, *, seal: bool = True) -> Json:
        a = copy.deepcopy(said(Q))
        change(a)
        if seal:
            a["receipt"]["result_digest"] = digest(a["result"])
            a["receipt_digest"] = digest(a["receipt"])
        return a

    def setter(*path: str, to: Any) -> Any:
        def go(a: Any) -> None:
            for k in path[:-1]:
                a = a[k]
            a[path[-1]] = to

        return go

    cases = [
        forged(setter("result", "amount_out", to="91"), seal=False),
        forged(setter("receipt", "limitation", to="none"), seal=False),
        forged(setter("receipt", "tool", "digest", to="d" * 64)),
        forged(setter("receipt", "method", "id", to="liquidity.depth")),
        forged(setter("receipt", "method", "units", to="USD")),
        forged(setter("receipt", "method", "rounding", to="up")),
        forged(setter("receipt", "method", "sources", to=[])),
        forged(setter("result", "amount_out", to=90.5)),
        forged(setter("receipt", "as_of", to="2026-01-02T00:00:00Z")),
        forged(setter("receipt", "revision", to="b" * 40)),
        forged(setter("receipt", "call_digest", to="0" * 64)),
        forged(setter("receipt", "evidence", to=[])),
        forged(setter("receipt", "basis", to="scenario")),
        forged(setter("receipt", "schema", to="dsi.domain-receipt/2")),
        forged(setter("receipt", "state", to="partial")),
        forged(setter("state", to="sure")),
        forged(setter("reason", to="maybe")),
        forged(setter("result", to=None)),
        forged(setter("more", to=1)),
        forged(lambda a: a["receipt"].pop("limitation"), seal=False),
        said(question("liquidity.constant_product", {"amount_in": "1", "reserve_in": "1", "reserve_out": "1"})),
        {"error": {"kind": "ok", "code": "x"}},
        {"error": {"kind": [], "code": "x"}},
        {"error": {"kind": "refused", "code": ""}},
        {"error": "x"},
        {},
        None,
        "90",
    ]
    for a in cases:
        with pytest.raises(DsiError, match="calculation_answer_malformed"):
            tools(a).calculate(Q, classification="public")
    for odd in ([], [said(Q), said(Q)]):
        with pytest.raises(DsiError, match="calculation_answer_malformed"):
            tools(*odd).calculate(Q, classification="public")


def test_assurance_withdrawal_metadata_matches_the_exact_request_and_result() -> None:
    original = "the tool is not told which sources were withdrawn"
    supplied = "only withdrawals supplied with the request are considered"
    method = {**METHOD, "id": "assurance.claim", "version": "2", "assumptions": ["only the given records are known", original]}

    def exchange(withdrawn: list[Json], result: Json, notes: list[str] | None = None) -> tuple[Json, Json]:
        q = question("assurance.claim", {"claim_id": "synthetic.review", "withdrawn": withdrawn}, chain_id=SEEN.chain_id, method_version="2")
        a = said(q, result=result)
        a["receipt"]["method"] = {**method, "assumptions": notes if notes is not None else method["assumptions"]}
        a["receipt_digest"] = digest(a["receipt"])
        return q, a

    withdrawal = [{"source_digest": "a" * 64, "known_at": AS_OF}]
    result = {"completeness": {"withdrawn_evidence": []}}
    expected_notes = ["only the given records are known", supplied]
    q, a = exchange(withdrawal, result, expected_notes)
    assert tools(a, method=method).calculate(q, classification="public").receipt["method"]["assumptions"] == expected_notes
    absent = said(q, state="abstained", reason="claim_unknown")
    absent["receipt"]["method"] = method
    absent["receipt_digest"] = digest(absent["receipt"])
    assert tools(absent, method=method).calculate(q, classification="public").reason == "claim_unknown"
    q, a = exchange([], {"completeness": {}})
    assert tools(a, method=method).calculate(q, classification="public").receipt["method"] == method
    for q, a in (
        exchange([], result, expected_notes),
        exchange(withdrawal, result),
        exchange(withdrawal, {"completeness": {}}, expected_notes),
        exchange(withdrawal, {"completeness": {"withdrawn_evidence": None}}, expected_notes),
        exchange(withdrawal, result, [supplied, "only the given records are known"]),
        exchange(withdrawal, result, ["invented caveat", supplied]),
    ):
        with pytest.raises(DsiError, match="calculation_answer_malformed"):
            tools(a, method=method).calculate(q, classification="public")


def test_how_many_questions_fit_in_one_message() -> None:
    for n in (0, 65):
        with pytest.raises(DsiError):
            tools().calculate_all([Q] * n, classification="public")


def test_no_binary_fraction_passes() -> None:
    assert exact({"a": Decimal("1.500"), "b": [Fraction(3, 2), Decimal("1E+3"), Decimal("-0.0")], "c": 7, "d": True, "e": None}) == {
        "a": "1.5",
        "b": ["3/2", "1000", "0"],
        "c": 7,
        "d": True,
        "e": None,
    }
    for bad in (0.5, 1.0, float("nan"), Decimal("NaN"), Decimal("Infinity"), 2**53, b"1", {1: "x"}, {"x": {"y": [0.1]}}, object()):
        with pytest.raises(DsiError):
            exact(bad)
    big = Decimal("115792089237316195423570985008687907853269984665640564039457584007913129639935.25")
    assert exact(big) == str(big), "no digit is lost, whatever the context of the caller says"
    with pytest.raises(DsiError, match="input_too_large"):
        exact(Decimal("1e+999999999"))
    nested: Any = []
    for _ in range(70):
        nested = [nested]
    with pytest.raises(DsiError, match="nested_too_deep"):
        exact(nested)


def test_invalid_calls_are_local_errors_and_the_other_calls_keep_their_order() -> None:
    seen: list[Any] = []
    wrong = {**Q, "revision": {"commit": Q["revision"]}}
    altered = {**Q, "input_digest": "0" * 64}
    amount = {**Q, "input": {**Q["input"], "amount_in": 100.0}}
    a, b, c, d = tools(said(Q), seen=seen).calculate_all([wrong, Q, altered, amount], classification="public")
    assert (a.code, b.result, c.code, d.code) == ("call_malformed", said(Q)["result"], "input_digest_mismatch", "number_not_exact")
    assert seen[0][1]["calls"] == [Q]
    with pytest.raises(DsiError, match="cancelled"):
        tools(seen=seen).calculate(Q, classification="public", cancelled=lambda: True)
    assert len(seen) == 1


def test_a_deployment_binding_is_part_of_the_question_receipt_and_citation() -> None:
    d = Deployment(id="synthetic.pool", chain_id="eip155:1", position=100, block_hash="0xh100", evidence_digest=SEEN.digest)
    client = tools()
    binding = client.binding_for(Q["method"], Q["method_version"], deployment=d)
    assert binding == Binding(units="raw token units", engine_version=PIN["version"], engine_digest=PIN["digest"], deployment=d)
    client.methods()["methods"][0]["units"] = "USD"
    assert client.binding_for(Q["method"], Q["method_version"]).units == binding.units
    asked = question(Q["method"], Q["input"], binding=binding, evidence=[replace(SEEN, deployment_id=d.id)])
    returned = said(asked)
    c = tools(returned).calculate(asked, classification="public")
    assert "Deployment synthetic.pool on eip155:1 at block 100 (0xh100)" in passage(c)
    for key, value in (("id", "different.pool"), ("block", {"position": 101, "hash": "other"}), ("evidence_digest", "0" * 64)):
        changed = copy.deepcopy(returned)
        changed["receipt"]["binding"]["deployment"][key] = value
        changed["receipt_digest"] = digest(changed["receipt"])
        with pytest.raises(DsiError, match="calculation_answer_malformed"):
            tools(changed).calculate(asked, classification="public")


def test_a_block_needs_both_parts() -> None:
    with pytest.raises(DsiError, match="evidence_malformed"):
        Evidence(id="a", digest="a" * 64, observed_at=AS_OF, known_at=AS_OF, position=1).to_json()


def test_a_tools_file_without_the_program_connects_to_nothing() -> None:
    for bad in ({}, [], None, {"domain-tools": {"version": "1"}}, {"domain-tools": {"version": "1", "digest": "x"}}):
        with pytest.raises(DsiError, match="tool_unpinned"):
            pinned(bad)


def test_a_model_can_explain_a_calculated_figure_and_cannot_add_one() -> None:
    c = tools(said(Q)).calculate(Q, classification="public")
    item = evidence_item(c, classification="public", produced_at=AS_OF, inputs_admitted=True)
    assert "amount_out = 90\n" in item["text"] and "Assumption: one pool" in item["text"] and "Basis: observed" in item["text"]
    source = CalculationSource([item])
    quote = "amount_out = 90"
    claims = [
        {"text": "The pool pays 90 raw token units.", "quote": quote, "evidence": ["E1"]},
        {"text": "The pool pays 95 raw token units.", "quote": quote, "evidence": ["E1"]},
    ]

    async def infer(**_: Any) -> Json:
        return {
            "ok": True,
            "json": {"claims": claims, "uncertainty": [], "missing": []},
            "tokens_in": 1,
            "tokens_out": 1,
            "tool_proposals": [],
            "run": {"model_digest": "a" * 64, "synthetic": True},
        }

    query = {"question": "What does the pool pay?", "repo": "synthetic-owner/synthetic-repo", "revision": "a" * 40, "release": "none", "as_of": None}
    a = run(answer(query, source=source, infer=infer, ctx=ctx()))
    assert [x["text"] for x in a["claims"]] == [claims[0]["text"]], a
    assert [x["reason"] for x in a["rejected_claims"]] == ["unsupported_number"]
    (citation,) = item["evidence"]["citations"]
    assert source.verify({**citation, "object_digest": "0" * 64}, item["text"]) == "citation_not_from_this_result"
    assert source.verify(citation, item["text"] + " ") == "bytes_do_not_match"
    # What was not admitted before does not become admitted by calculating with it.
    candidate = evidence_item(c, classification="public", produced_at=AS_OF, inputs_admitted=False)
    assert run(answer(query, source=CalculationSource([candidate]), infer=infer, ctx=ctx()))["claims"] == []


def test_an_abstention_and_a_result_that_would_be_cut_are_not_cited() -> None:
    none = tools(said(Q, state="abstained", reason="evidence_stale")).calculate(Q, classification="public")
    with pytest.raises(DsiError, match="nothing_calculated"):
        evidence_item(none, classification="public", produced_at=AS_OF, inputs_admitted=True)
    long = tools(said(Q, result={"x": ["1" * 100] * (MAX_TEXT // 100)})).calculate(Q, classification="public")
    with pytest.raises(DsiError, match="result_too_large_to_cite"):
        passage(long)
    part = tools(said(Q, result={"a": None, "b": [], "c": False}, state="partial", reason="price_stale")).calculate(Q, classification="public")
    assert "State: partial (price_stale)\na = not known\nb = none\nc = no\n" in passage(part)


def test_a_scenario_says_so() -> None:
    q = question(
        "liquidity.constant_product", Q["input"], evidence=[Evidence(id="what.if", digest="c" * 64, observed_at=AS_OF, known_at=AS_OF, basis="assumed")]
    )
    a = said(q)
    a["receipt"]["basis"] = "scenario"
    a["receipt_digest"] = digest(a["receipt"])
    c = tools(a).calculate(q, classification="public")
    assert c.is_scenario and "a scenario with assumed inputs" in passage(c)
    assert SEEN.to_json()["basis"] == "observed"


def test_a_receipt_is_checked_by_calculating_again() -> None:
    def say(change: Any = None) -> tuple[Json, str]:
        r = copy.deepcopy(said(Q)["receipt"])
        if change:
            change(r)
        return r, tools(said(Q)).repeat(Q, r, classification="public")

    assert say()[1] == "same"
    assert say(lambda r: r["tool"].update(digest="e" * 64))[1] == "same_result"
    for change in (
        lambda r: r.update(result_digest="0" * 64),
        lambda r: r.update(limitation="none"),
        lambda r: (r["tool"].update(digest="e" * 64), r.update(result_digest="0" * 64)),
        lambda r: (r["tool"].update(digest="e" * 64), r.update(state="partial", reason="price_stale")),
        lambda r: (r["tool"].update(digest="e" * 64), r["method"].update(units="USD")),
    ):
        assert say(change)[1] == "different"
    for bad, code in (
        (lambda r: r.update(call_digest="0" * 64), "receipt_of_another_question"),
        (lambda r: r["method"].update(id="liquidity.depth"), "receipt_of_another_question"),
        (lambda r: r["method"].update(version="2"), "receipt_of_another_question"),
        (lambda r: r.update(schema="dsi.domain-receipt/2"), "receipt_malformed"),
        (lambda r: r.pop("evidence"), "receipt_malformed"),
    ):
        with pytest.raises(DsiError, match=code):
            say(bad)


def test_a_question_names_the_version_whose_answer_the_client_knows() -> None:
    assert question("assurance.claim", {})["method_version"] == "2"
    assert question("exposure.leverage", {})["method_version"] == "1"
    assert question("assurance.claim", {}, method_version="1")["method_version"] == "1"


def test_the_builder_refuses_malformed_values_as_typed_errors() -> None:
    with pytest.raises(DsiError, match="call_malformed"):
        question([], {})
    with pytest.raises(DsiError, match="evidence_malformed"):
        question(Q["method"], Q["input"], evidence=[{"digest": SEEN.digest}])
    with pytest.raises(DsiError, match="binding_malformed"):
        question(Q["method"], Q["input"], binding={})
