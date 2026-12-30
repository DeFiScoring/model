"""What stands behind a sentence: observed, calculated, simulated or estimated (#270). All data is made up."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from specialists.profiles.test_profiles import GUARD, HEALTH, code_of, decision, go, health, mechanism, one, said, withheld

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.specialists.profiles.catalog import profiles
from dsi_intelligence.specialists.profiles.demo import CTX, Passages, cases, run_demo, stand_in_tools, task
from dsi_intelligence.specialists.profiles.marks import MARKS, mark_of, nature
from dsi_intelligence.specialists.profiles.run import review_specialist

Json = dict[str, Any]


def marks(r: Json) -> list[str]:
    return [c["mark"] for c in r["claims"]]


def direct(text: str, *results: tuple[str, str], kind: str = "computed_figure", quote: str = "x: 5", passage: bool = False) -> tuple[str | None, str | None]:
    """results: (method, basis)"""
    used = [{"id": f"evidence.{n}", "kind": "computation"} for n in range(len(results))] + ([{"id": "evidence.text", "kind": "research"}] if passage else [])
    return mark_of({"text": text, "quote": quote}, kind, used, {f"evidence.{n}": {"method": m, "basis": b} for n, (m, b) in enumerate(results)})


def test_every_method_of_every_profile_has_a_nature() -> None:
    methods = {m for p in profiles().values() for f in p["families"].values() for m in [*f["one_tool_of"], *f["optional_tools"]]}
    assert methods and {m: nature(m) for m in methods if nature(m) not in MARKS} == {}
    # A longer name decides over the group that it is in, and a group is no loose prefix.
    assert (nature("exposure.leverage"), nature("exposure.factor_loss")) == ("calculated", "simulated")
    assert nature("exposure.factor_loss_v2") == "calculated" and nature("weather.today") is None and nature("lab") is None


def test_each_specialist_marks_what_it_says() -> None:
    got = {r["profile"]: set(marks(r["result"])) for r in asyncio.run(run_demo())}
    assert got == {
        "protocol-intelligence": {"observed"}, "cross-chain-reasoning": {"observed"}, "contract-assurance": {"observed"}, "oracle-integrity": {"observed"},
        "risk-explanation": {"calculated"}, "liquidity-liquidation": {"simulated"}, "systemic-stress": {"simulated"}, "anomaly-incident": {"estimated"},
        "scenario-forecasting": {"estimated"}, "research-synthesis": {"observed"}}
    assert len(cases()[1]) == len(got)


def test_a_model_cannot_choose_the_mark() -> None:
    p = Passages()
    r = go(mechanism(), [one(p)], port=p, say=[{**said("source_statement", "On eip155:1 the guardian of Heron v2 can pause new loans.", GUARD), "mark": "calculated"}])
    assert marks(r) == ["observed"]


@pytest.mark.parametrize(("text", "results", "kind", "want"), [
    ("The balance is 5.", [("chain.replay", "observed")], "computed_figure", "calculated"),
    # An exact calculation over an assumed price is what would be.
    ("In this scenario the balance is 5.", [("chain.replay", "scenario")], "computed_figure", "simulated"),
    ("In this scenario the balance is 5.", [("exposure.dependency", "observed")], "scenario_result", "simulated"),
    ("In this scenario the loss is 5.", [("stress.clearing", "observed")], "scenario_result", "simulated"),
    ("The research estimate is 5.", [("lab.factor.summary", "observed")], "scenario_result", "estimated"),
    # An estimate over an assumption stays an estimate.
    ("The research estimate is 5.", [("lab.factor.summary", "scenario")], "scenario_result", "estimated"),
    # The more doubtful origin counts, in any order.
    ("In this scenario the loss is 5.", [("stress.clearing", "observed"), ("chain.replay", "observed")], "computed_figure", "simulated"),
    ("In this scenario the loss is 5.", [("chain.replay", "observed"), ("stress.clearing", "observed")], "computed_figure", "simulated"),
])
def test_the_mark_follows_from_the_results(text: str, results: list[tuple[str, str]], kind: str, want: str) -> None:
    assert direct(text, *results, kind=kind) == (want, None)
    # A passage beside a result never makes the sentence look more certain.
    assert direct(text, *results, kind=kind, passage=True) == (want, None)


def test_a_result_of_unknown_nature_and_a_mixed_sentence_are_withheld() -> None:
    assert direct("The balance is 5.", ("weather.today", "observed")) == (None, "result_of_unknown_nature")
    assert direct("The balance is 5.", ("chain.replay", "observed"), ("weather.today", "observed")) == (None, "result_of_unknown_nature")
    mixed = direct("The value is 5.", ("stress.clearing", "observed"), ("lab.factor.summary", "observed"), ("chain.replay", "observed"))
    assert mixed == (None, "simulation_mixed_with_estimate")
    # A computation without a receipt is no passage.
    assert mark_of({"text": "The balance is 5.", "quote": "x"}, "computed_figure", [{"id": "evidence.a", "kind": "computation"}], {}) == (None, "result_of_unknown_nature")


@pytest.mark.parametrize(("text", "result", "ok"), [
    ("The estimated balance is 5.", ("chain.replay", "observed"), False),
    ("In a simulation the balance is 5.", ("chain.replay", "observed"), False),
    ("The exact balance is 5.", ("chain.replay", "observed"), True),
    ("In this scenario the loss actually occurred and is 5.", ("stress.clearing", "observed"), False),
    ("In this scenario the estimated loss is 5.", ("stress.clearing", "observed"), False),
    ("In this simulated scenario the loss is 5.", ("stress.clearing", "observed"), True),
    ("The measured relation is 5.", ("lab.factor.summary", "observed"), False),
    ("In this scenario the relation is 5.", ("lab.factor.summary", "observed"), False),
    ("The estimated relation is 5.", ("lab.factor.summary", "observed"), True),
])
def test_words_that_claim_another_mark_are_withheld(text: str, result: tuple[str, str], ok: bool) -> None:
    mark, why = direct(text, result)
    assert (mark is not None, why) == ((True, None) if ok else (False, "wording_contradicts_the_mark"))


def test_a_source_may_speak_of_an_estimate_in_its_own_words_only() -> None:
    p = Passages()
    text = "The review of Heron v2 estimates 12 pauses."
    t = task("protocol-intelligence", "mechanism", "How many pauses does the review of Heron v2 give?")
    r = go(t, [one(p, "review", text)], port=p, say=[said("source_statement", "The review of Heron v2 estimates 12 pauses.", text)])
    assert marks(r) == ["observed"]
    p = Passages()
    text = "The review of Heron v2 counts 12 pauses."
    say = [said("source_statement", f"The review of Heron v2 {verb} 12 pauses.", text) for verb in ("estimates", "simulates")]
    r = go(t, [one(p, "review", text)], port=p, say=say)
    assert r["claims"] == [] and withheld(r) == ["wording_contradicts_the_mark"] * 2


def test_an_assumed_input_turns_a_calculation_into_a_simulation() -> None:
    def assumed(request: Json) -> Json:
        return {**stand_in_tools(request), "basis": "scenario"}

    line = "debt_value: 6000 USD"
    r = go(health(), tools=assumed, say=[said("computed_figure", "In this scenario the computed debt value was 6000 USD.", line)])
    assert marks(r) == ["simulated"] and marks(go(health(), say=[HEALTH])) == ["calculated"]


def test_a_review_keeps_the_mark_and_nobody_can_change_it_unnoticed() -> None:
    p = Passages()
    r = go(mechanism(), [one(p)], port=p)

    def review(x: Json) -> Json:
        return review_specialist(x, decision(r, "allow"), authenticate=lambda e, _: e, identity_of=lambda n: n, at="2026-03-01T00:00:00.000Z", ctx=CTX)

    assert marks(review(r)) == ["observed"] and review(r)["claims"][0]["support"] == "reviewed"
    forged = json.loads(json.dumps(r))
    forged["claims"][0]["mark"] = "calculated"
    assert digest(forged) != digest(r) and code_of(lambda: review(forged)) == ("drift", "specialist_answer_altered")
