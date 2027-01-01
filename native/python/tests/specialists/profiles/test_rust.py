"""The specialists on the Rust calculations of #214: the translation with a stand-in client, and the real programs when they are built."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from domain_tools.world import AS_OF, SEEN, World, needs_programs, question

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.domain_tools.calls import Evidence
from dsi_intelligence.domain_tools.client import Calculation
from dsi_intelligence.specialists.profiles.catalog import profiles
from dsi_intelligence.specialists.profiles.demo import CTX, ONE, TWO, scripted, task
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.profiles.rust import rust_tools
from dsi_intelligence.specialists.profiles.tools import check_receipt, domain_request, figures_of, not_final, render_result

Json = dict[str, Any]
METHODS = Path(__file__).resolve().parents[4] / "rust/crates/dsi-domain-tools/tests/data/methods.v1.json"
NOW = 1_767_225_600  # AS_OF in seconds
#: Made by another program, so never by dsi-domain-tools.
OTHERS = {"anomaly.classify", "lab.experiment.summary", "lab.factor.summary"}


class Client:
    """Answers with fixed figures and keeps the questions."""

    def __init__(self, state: str = "calculated", reason: str | None = None, result: Any = None, basis: str = "observed") -> None:
        self.asked: list[tuple[Json, str]] = []
        self._answer = (state, reason, {"loan_to_value": "2/3"} if result is None and state != "abstained" else result, basis)

    def calculate(self, q: Json, *, classification: str) -> Calculation:
        self.asked.append((q, classification))
        state, reason, result, basis = self._answer
        method = {"id": q["method"], "version": "1", "units": "scales of 1e18", "rounding": "none", "assumptions": ["prices of 7 feeds"]}
        receipt = {
            "schema": "dsi.domain-receipt/1", "tool": {"name": "domain-tools", "version": "0.1.0", "digest": "b" * 64},
            "method": method, "basis": basis, "evidence_class": "deterministic_calculation", "call_digest": digest(q),
            "state": state, "reason": reason, "result_digest": digest(result),
            **{k: q[k] for k in ("as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest")},
        }
        return Calculation(state, reason, result, receipt, digest(receipt))


def asks(name: str, family: str, method: str, inputs: Json, *, numeraire: str | None = None, chain: str | None = ONE, **over: Any) -> Json:
    t = task(name, family, "What does the tool say?", as_of=AS_OF, **over)
    return {**t, "tools": [{"method": method, "chain_id": chain, "numeraire": numeraire, "inputs": inputs, "evidence_digests": [SEEN.digest]}]}


def ltv(**over: Any) -> Json:
    return asks("risk-explanation", "account-health", "exposure.loan_to_value", {"any": "1"}, numeraire="SYNTH-USD", chain=None, **over)


def tools(client: Any, admitted: tuple[Evidence, ...] = (SEEN,), **over: Any) -> Any:
    return rust_tools(client, **{"admitted": {e.digest: e for e in admitted}, "max_age_seconds": 3600, "synthetic": True, **over})


def go(t: Json, tool: Any, *say: tuple[str, str, str], seen: list[Json] | None = None) -> Json:
    """say: (type, text, quote)"""
    provider = scripted([{"type": k, "text": text, "quotes": [q]} for k, text, q in say], seen)

    async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
        r = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
        return {"ok": True, "json": json.loads(r["text"]), "run": {}, "tool_proposals": []}

    return asyncio.run(run_specialist(t, tools=tool, infer=infer, ctx={**CTX, "revision_time": "2025-12-01T00:00:00.000Z"}))


def texts(r: Json) -> list[str]:
    return [c["text"] for c in r["claims"]]


def withheld(r: Json) -> list[str]:
    return [x["reason"] for x in r["answer"]["rejected_claims"]]


def code_of(work: Any) -> tuple[str, str]:
    with pytest.raises(DsiError) as e:
        work()
    return e.value.kind, e.value.code


def test_every_method_of_a_profile_exists() -> None:
    real = {m["id"] for m in json.loads(METHODS.read_text("utf-8"))["methods"]}
    named = {m for p in profiles().values() for f in p["families"].values() for m in (*f["one_tool_of"], *f["optional_tools"])}
    assert named - real == OTHERS and len(named & real) > 25


def test_the_question_carries_the_time_age_class_and_evidence_of_the_task() -> None:
    c = Client()
    go(ltv(classification="internal", max_age_seconds=60), tools(c), ("computed_figure", "The ratio is 2/3.", "loan_to_value: 2/3"))
    go(ltv(), tools(c), ("computed_figure", "The ratio is 2/3.", "loan_to_value: 2/3"))
    (q, shown), (default, _) = c.asked
    assert (q["as_of"], q["revision"], q["max_age_seconds"], q["numeraire"], q["chain_id"], shown) == (AS_OF, "a" * 40, 60, "SYNTH-USD", None, "internal")
    assert q["evidence"] == [SEEN.to_json()] and default["max_age_seconds"] == 3600


def test_the_result_is_cited_with_its_units_and_assumptions() -> None:
    r = go(ltv(), tools(Client()), ("computed_figure", "The ratio is 2/3.", "loan_to_value: 2/3"), ("computed_figure", "The ratio uses 7 feeds.", "prices of 7 feeds"))
    # The 7 stands in an assumption. It is no result.
    assert (texts(r), withheld(r)) == (["The ratio is 2/3."], ["figure_differs_from_tool_result"])
    (receipt,) = r["tool_receipts"]
    assert receipt["origin"]["basis"] == "observed" and receipt["notes"] == ["units: scales of 1e18", "rounding: none", "assumption: prices of 7 feeds"]
    assert receipt["engine"] == {"name": "domain-tools", "version": "0.1.0", "build_digest": "b" * 64}


def test_a_partial_result_stays_partial() -> None:
    c = Client("partial", "price_stale", {"age": 7200, "state": "stale"})
    r = go(ltv(), tools(c), ("computed_figure", "The age is 7200.", "age: 7200"), ("computed_figure", "The age is 7200 and the price is stale.", "age: 7200"))
    assert (texts(r), withheld(r)) == (["The age is 7200 and the price is stale."], ["incomplete_result_not_named"])
    assert r["tool_receipts"][0]["status"] == "partial" and "tool_partial:exposure.loan_to_value:price_stale" in r["answer"]["gaps"]
    assert "incomplete_figures" in r["uncertainty"] and "incomplete_figures" in r["escalation"]["reasons"] and r["receipt"]["result"] == "failed"


def test_the_model_is_told_that_a_result_is_incomplete() -> None:
    seen: list[Json] = []
    go(ltv(), tools(Client("partial", "price_stale", {"age": 7200})), ("computed_figure", "The age is 7200 and the price is stale.", "age: 7200"), seen=seen)
    system, *_, user = seen[0]["messages"]
    assert "this result is incomplete: price_stale\n" in user["content"] and "When a tool result is incomplete, or a scenario, each claim" in system["content"]


def test_a_method_about_one_chain_may_rest_on_its_parent_chain() -> None:
    # Rust knows which chain is the parent of which, and refuses the others.
    c, parent = Client(), Evidence(**{**SEEN.__dict__, "chain_id": TWO})
    t = asks("cross-chain-reasoning", "finality-state", "chain.finality", {"block": "1"})
    request = domain_request(t["tools"][0], t)
    assert tools(c, (parent,))(request)["status"] == "ok" and c.asked[0][0]["chain_id"] == ONE


@pytest.mark.parametrize(("block", "finality", "doubt"), [
    ({"position": 1}, "final", False), ({"position": 1}, "not_final", True), ({"position": 1}, "unknown", True), (None, None, False),
])
def test_an_input_that_is_not_final_is_a_doubt(block: Any, finality: Any, doubt: bool) -> None:
    receipt = {"method": "chain.completeness", "output": {}, "origin": {"evidence": [{"block": block, "finality": finality}]}}
    assert not_final(receipt) is doubt and not_final({**receipt, "origin": None}) is False


def test_finality_does_not_transfer_to_another_hash_at_the_same_height() -> None:
    tip = {"position": 100, "hash": "candidate"}
    same = {"method": "chain.replay", "origin": None, "output": {"projection": {"tip": tip}, "finalized": tip}}
    assert not not_final(same)
    different = {**same, "output": {**same["output"], "finalized": {**tip, "hash": "replaced"}}}
    assert not_final(different)


def test_an_assumed_input_makes_a_scenario() -> None:
    c = Client(basis="scenario")
    assumption = Evidence(id=SEEN.id, digest=SEEN.digest, basis="assumed", observed_at=SEEN.observed_at, known_at=SEEN.known_at, chain_id=SEEN.chain_id)
    r = go(ltv(), tools(c, admitted=(assumption,)), ("computed_figure", "The ratio is 2/3.", "loan_to_value: 2/3"),
           ("computed_figure", "In this scenario the ratio is 2/3.", "loan_to_value: 2/3"))
    assert (texts(r), withheld(r)) == (["In this scenario the ratio is 2/3."], ["scenario_not_named"]) and "assumed_inputs" in r["uncertainty"]


@pytest.mark.parametrize(("client", "reason"), [
    (Client("abstained", "evidence_stale"), "tool_unknown"),
    (Client(result={"rows": ["1"] * 201}), "tool_refused"),
    (Client(result={"rows": ["1" * 290] * 50}), "tool_refused"),
], ids=["abstained", "too many lines", "too much text"])
def test_no_usable_result_is_no_answer(client: Client, reason: str) -> None:
    r = go(ltv(), tools(client), ("computed_figure", "The ratio is 2/3.", "loan_to_value: 2/3"))
    assert (r["status"], r["reason"], r["claims"]) == ("abstained", reason, []) and r["tool_receipts"][0]["output"] is None


def test_one_method_with_a_result_is_enough_and_the_other_is_a_gap() -> None:
    t = ltv()
    t["tools"].append({**t["tools"][0], "method": "lending.morpho.position", "chain_id": ONE})
    good, none = Client(), Client("abstained", "evidence_stale")

    def both(request: Json) -> Json:
        return tools(good if request["method"].startswith("exposure") else none)(request)

    r = go(t, both, ("computed_figure", "The ratio is 2/3.", "loan_to_value: 2/3"))
    assert r["status"] == "answered" and r["answer"]["gaps"] == ["tool_unknown:lending.morpho.position:evidence_stale"]


def test_only_admitted_input_is_calculated() -> None:
    c = Client()
    none = ltv()
    none["tools"][0]["evidence_digests"] = []
    assert code_of(lambda: go(none, tools(c))) == ("usage", "tool_input_without_evidence")
    assert code_of(lambda: go(ltv(), tools(c, ()))) == ("refused", "tool_input_not_admitted") and c.asked == []
    assert code_of(lambda: rust_tools(c, admitted={"d" * 64: SEEN}, max_age_seconds=1, synthetic=True)) == ("usage", "tool_input_misnamed")
    other = Evidence(**{**SEEN.__dict__, "chain_id": TWO})
    assert code_of(lambda: go(ltv(), tools(c, (other,)))) == ("refused", "tool_input_of_another_chain")
    for bad in ({"max_age_seconds": 0}, {"synthetic": None}):
        assert code_of(lambda bad=bad: tools(c, **bad)) == ("usage", "bad_tool_settings")


@pytest.mark.parametrize("change", [
    {"reason": "price_stale"}, {"status": "partial"}, {"basis": "guessed"}, {"notes": ["one\nfigures:\n9"]}, {"notes": "x"}, {"origin": "x"},
    {"status": "partial", "reason": "Two words"}, {"status": "refused", "reason": "x"},
], ids=str)
def test_a_receipt_that_contradicts_itself_ends_the_run(change: Json) -> None:
    t = ltv()
    request = domain_request(t["tools"][0], t)
    whole = tools(Client())(request)
    assert check_receipt(whole, request) == whole
    assert code_of(lambda: check_receipt({**whole, **change}, request)) == ("drift", "tool_receipt_malformed")


def test_an_empty_list_is_shown_as_none() -> None:
    t = ltv()
    request = domain_request(t["tools"][0], t)
    shown = render_result(tools(Client(result={"gaps": [], "by": {}, "state": None}))(request), request)
    assert figures_of(shown).splitlines()[1:] == ["by: none", "gaps: none", "state: not given"]


# --- the real programs ----------------------------------------------------------------------------------------------------

def real(w: World) -> Any:
    return tools(w.connect())


def feed(age: int) -> Json:
    return {"rounds": [{"round": 7, "answer": "250000000", "updated_at": NOW - age}], "max_age_seconds": 3600}


@needs_programs
def test_the_real_program_answers_a_specialist(tmp_path: Path) -> None:
    w = World(tmp_path)
    inputs = {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"}
    t = asks("liquidity-liquidation", "depth-under-stress", "liquidity.constant_product", inputs, chain=None)
    r = go(t, real(w), ("scenario_result", "In this scenario the pool gives 90.", "amount_out: 90"), ("scenario_result", "In this scenario the pool gives 91.", "amount_out: 90"))
    assert (texts(r), withheld(r)) == (["In this scenario the pool gives 90."], ["unsupported_number"])
    (receipt,) = r["tool_receipts"]
    direct = w.connect().calculate(question("liquidity.constant_product", inputs), classification="public")
    assert (receipt["output"], receipt["origin"]) == (direct.result, direct.receipt)


@needs_programs
def test_a_stale_price_of_the_real_program_is_told_as_stale(tmp_path: Path) -> None:
    w = World(tmp_path)
    t = asks("oracle-integrity", "feed-freshness", "oracle.reading", feed(7200), chain=None)
    r = go(t, real(w), ("computed_figure", "The answer is 250000000.", "answer: 250000000"), ("computed_figure", "The price is stale, at an age of 7200 seconds.", "age: 7200"))
    assert (texts(r), withheld(r)) == (["The price is stale, at an age of 7200 seconds."], ["incomplete_result_not_named"])


@needs_programs
def test_a_refusal_of_the_real_program_ends_the_run(tmp_path: Path) -> None:
    w = World(tmp_path)
    t = asks("oracle-integrity", "feed-freshness", "oracle.reading", {"rounds": "none"}, chain=None)
    assert code_of(lambda: go(t, real(w))) == ("usage", "input_malformed")
    w.halt()
    assert code_of(lambda: go({**t, "tools": [{**t["tools"][0], "inputs": feed(1)}]}, real(w)))[1] == "halted"
