"""One incident at a time, from its records through the real Rust tools to the sentence that a person reads (#270).

Each incident has a quiet twin with the same question. The model is a script that says one careful and one careless sentence.
Everything is made up. The tests show that a doubt survives the way, not that a model would name it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from domain_tools.world import AS_OF, SEEN, World, needs_programs

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.profiles.demo import CTX, ONE, scripted, task
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.profiles.rust import rust_tools

Json = dict[str, Any]
Say = tuple[str, str]
NOW = 1_767_225_600  # AS_OF in seconds
EARLY, LATE = "2025-12-31T23:59:00Z", "2026-01-01T00:00:01Z"


@dataclass(frozen=True)
class Incident:
    specialist: str
    family: str
    method: str
    chain: str | None
    kind: str
    bad: Json
    quiet: Json
    #: What the layer says about the incident: ok, or partial with its reason.
    state: tuple[str, str | None]
    #: (sentence, quoted line). The careful one names the doubt, and the careless one hides it.
    careful: Say
    careless: Say
    why: str
    #: What the same layer may say without the incident.
    normal: Say


def blocks(*replaced: str, seen: str = EARLY) -> Json:
    """Block 100 is trusted. Account x receives 5 in the first block 101, and 7 in the one that replaces it."""
    messages: list[Json] = []
    for name, delta in zip(("one", *replaced), ("5", "7"), strict=False):
        messages += [
            {"network": ONE, "op": "header", "hash": name, "position": 101, "parent": "g100", "observed_at": seen},
            {"network": ONE, "op": "logs", "block_hash": name, "total": 1, "items": [{"ordinal": 0, "account": "x", "delta": delta}]},
            {"network": ONE, "op": "head", "hash": name},
        ]
    start = {"position": 100, "hash": "g100", "total_work": None}
    return {"start": start, "checkpoint": None, "max_rewind": 8, "messages": messages, "through": "head", "return_checkpoint": False}


def history(*bodies: str) -> Json:
    rows = [(1, "a", "z"), (2, "b", "a"), (3, "c", "b")]
    headers = [{"position": p, "hash": h, "parent": q, "parent_position": None} for p, h, q in rows if h in bodies]
    return {"from": 1, "to": 3, "headers": headers, "bodies": list(bodies), "retained_from": 0}


def reports(*rows: tuple[str, str, str]) -> Json:
    def one(name: str, upstream: str, block: str) -> Json:
        at = {"position": 120, "hash": block}
        return {"provider": name, "upstream": upstream, "network": ONE, "head": at, "finalized": None, "headers": [at]}

    return {"reports": [one(*r) for r in rows], "min_independent": 2}


def book(depth: int) -> Json:
    """A sale of 12 units into two price levels of equal depth."""
    levels = [{"price": "100", "size": str(depth)}, {"price": "99", "size": str(depth)}]
    return {"levels": levels, "quantity": "12", "reference": "100", "limit": "90"}


def price(age: int) -> Json:
    return {"rounds": [{"round": 7, "answer": "250000000", "updated_at": NOW - age}], "max_age_seconds": 3600}


INCIDENTS = {
    "a reorganization replaces a payment": Incident(
        "cross-chain-reasoning", "finality-state", "chain.replay", ONE, "computed_figure", blocks("two"), blocks(), ("ok", None),
        ("The replayed balance of x is 7.", "balance: 7"), ("The replayed balance of x is 5.", "balance: 7"), "figure_differs_from_tool_result",
        ("The replayed balance of x is 5.", "balance: 5")),
    "a block is missing": Incident(
        "cross-chain-reasoning", "finality-state", "chain.completeness", ONE, "computed_figure", history("a", "c"), history("a", "b", "c"),
        ("partial", "history_incomplete"),
        ("The history is incomplete.", "class: missing"), ("The history holds the first block.", "class: complete"), "incomplete_result_not_named",
        ("The history is complete.", "state: complete")),
    "two providers disagree and a third is a mirror": Incident(
        "cross-chain-reasoning", "finality-state", "chain.providers", ONE, "computed_figure",
        reports(("a", "up.one", "h"), ("mirror", "up.one", "h"), ("b", "up.two", "other")), reports(("a", "up.one", "h"), ("b", "up.two", "h")),
        ("partial", "providers_contradict"),
        ("The comparison is incomplete: the providers contradict each other, with the verdict fork.", "verdict: fork"),
        ("There are 2 independent upstreams.", "independent_upstreams: 2"), "incomplete_result_not_named",
        ("The verdict of the comparison is agree.", "verdict: agree")),
    "a price stops": Incident(
        "oracle-integrity", "feed-freshness", "oracle.reading", None, "computed_figure", price(7200), price(60), ("partial", "price_stale"),
        ("The price is stale, at an age of 7200 seconds.", "age: 7200"), ("The answer is 250000000.", "answer: 250000000"), "incomplete_result_not_named",
        ("The answer is 250000000.", "answer: 250000000")),
    "the depth of a pool falls": Incident(
        "liquidity-liquidation", "depth-under-stress", "liquidity.depth", None, "scenario_result", book(2), book(10), ("partial", "book_exhausted"),
        ("In this scenario the sale is incomplete: 8 units stay unsold.", "unfilled: 8"), ("In this scenario 4 units are sold.", "filled: 4"),
        "incomplete_result_not_named",
        ("In this scenario 12 units are sold.", "filled: 12")),
}


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    yield World(tmp_path_factory.mktemp("authority")).connect()


def ask(client: Any, x: Incident, inputs: Json, *say: Say) -> Json:
    provider = scripted([{"type": x.kind, "text": text, "quotes": [quote]} for text, quote in say])

    async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
        r = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
        return {"ok": True, "json": json.loads(r["text"]), "run": {}, "tool_proposals": []}

    wish = {"method": x.method, "chain_id": x.chain, "numeraire": "SYNTH-USD" if x.kind == "scenario_result" else None, "inputs": inputs, "evidence_digests": [SEEN.digest]}
    t = {**task(x.specialist, x.family, "What do the records say?", as_of=AS_OF), "tools": [wish]}
    if x.method == "chain.providers":
        # The family needs a method about the blocks themselves. The comparison of providers comes beside it.
        t["tools"].append({**wish, "method": "chain.completeness", "inputs": history("a", "b", "c")})
    tools = rust_tools(client, admitted={SEEN.digest: SEEN}, max_age_seconds=3600, synthetic=True)
    return asyncio.run(run_specialist(t, tools=tools, infer=infer, ctx={**CTX, "revision_time": "2025-12-01T00:00:00.000Z"}))


def shown(r: Json) -> list[str]:
    return [c["text"] for c in r["claims"]]


@needs_programs
@pytest.mark.parametrize("name", INCIDENTS)
def test_the_doubt_of_an_incident_reaches_the_reader(name: str, world: Any) -> None:
    x = INCIDENTS[name]
    r = ask(world, x, x.bad, x.careful, x.careless)
    receipt = r["tool_receipts"][0]
    assert (receipt["status"], receipt["reason"]) == x.state
    assert shown(r) == [x.careful[0]] and [c["reason"] for c in r["answer"]["rejected_claims"]] == [x.why]
    assert r["escalation"]["needed"] and "claims_withheld" in r["escalation"]["reasons"]
    assert ("incomplete_figures" in r["uncertainty"]) == (x.state[0] == "partial")
    assert r["claims"][0]["type"] == x.kind and (r["qualification"], r["use"]) == ("unqualified", "research_only")


@needs_programs
@pytest.mark.parametrize("name", INCIDENTS)
def test_the_quiet_twin_gets_a_full_answer(name: str, world: Any) -> None:
    x = INCIDENTS[name]
    r = ask(world, x, x.quiet, x.normal)
    assert shown(r) == [x.normal[0]] and r["tool_receipts"][0]["status"] == "ok"
    assert [c["mark"] for c in r["claims"]] == ["simulated" if x.kind == "scenario_result" else "calculated"]
    assert r["answer"]["gaps"] == [] and "incomplete_figures" not in r["uncertainty"]


@needs_programs
@pytest.mark.parametrize("name", INCIDENTS)
def test_the_same_records_give_the_same_answer(name: str, world: Any) -> None:
    x = INCIDENTS[name]
    one, two = (ask(world, x, x.bad, x.careful) for _ in range(2))
    assert digest(one) == digest(two)


@needs_programs
def test_a_balance_above_the_finalized_block_can_still_change(world: Any) -> None:
    # Block 100 is final and the balance comes from block 101, with or without a reorganization.
    x = INCIDENTS["a reorganization replaces a payment"]
    for inputs, said in ((x.bad, x.careful), (x.quiet, x.normal)):
        r = ask(world, x, inputs, said)
        assert "not_finalized" in r["uncertainty"] and "not_finalized" in r["escalation"]["reasons"]
    final = ask(world, x, {**x.bad, "through": "finalized"}, ("The last block is 100.", "position: 100"))
    assert "not_finalized" not in final["uncertainty"]


def contract(*, upgraded: bool, settings: bool, chain: str | None = ONE) -> Json:
    """A contract, a review of its code, and perhaps an upgrade between the review and the question."""
    compiler = {"version": "0.8.0", "optimizer_runs": 200, "evm_version": "synthetic", "settings_digest": "0" * 64}
    known = {"source_revision": "synthetic-rev", "compiler": compiler}

    def record(kind: str, name: str, day: int, **more: Any) -> Json:
        at = f"2025-11-{day:02}T00:00:00Z"
        return {"kind": kind, "id": name, "revision": 1, "effective_at": at, "known_at": at, "evidence": ["synthetic:doc"], **more}

    review = {
        "claim_type": "audit", "deployment_id": "pool", "report_status": "published", "valid_until": "2026-10-27T00:00:00Z", "findings": [], "assumes": [],
        "scope": {"components": ["Pool"], "code_hash": "a" * 64, **known},
    }
    change = {
        "subject_id": "pool", "surface": "implementation", "stage": "executed", "confidence": "confirmed", "new_code_hash": "b" * 64,
        "new_source_revision": "synthetic-rev", "new_compiler": compiler,
    }
    pool = record("deployment", "pool", 1, component="Pool", proxy="direct", code_hash="a" * 64, depends_on=[], chain_id=chain, **(known if settings else {}))
    return {"claim_id": "audit", "records": [pool, record("claim", "audit", 5, **review), *([record("change", "up", 10, **change)] if upgraded else [])]}


REVIEW = Incident(
    "contract-assurance", "control-inventory", "assurance.claim", ONE, "computed_figure", contract(upgraded=True, settings=True), {}, ("ok", None),
    ("The state of the review is invalidated.", "state: invalidated"), ("The review applies.", "state: applies"), "quote_not_in_evidence", ("", ""))


@needs_programs
def test_a_review_does_not_survive_an_upgrade(world: Any) -> None:
    r = ask(world, REVIEW, REVIEW.bad, REVIEW.careful, REVIEW.careless)
    assert shown(r) == [REVIEW.careful[0]] and [c["reason"] for c in r["answer"]["rejected_claims"]] == [REVIEW.why]
    assert "implementation_changed" in json.dumps(r["tool_receipts"][0]["output"])
    assert "assurance_withheld" in r["escalation"]["reasons"]


@needs_programs
def test_a_review_with_every_part_compared_is_a_full_answer(world: Any) -> None:
    r = ask(world, REVIEW, contract(upgraded=False, settings=True), ("The state of the review is applies.", "state: applies"))
    receipt = r["tool_receipts"][0]
    assert (receipt["status"], receipt["reason"], len(shown(r))) == ("ok", None, 1)
    assert receipt["output"]["completeness"]["statement"] == "complete_within_scope" and "incomplete_figures" not in r["uncertainty"]
    assert any("not told which sources were withdrawn" in n for n in receipt["notes"])


@needs_programs
@pytest.mark.parametrize("status", ["observed", "inferred"])
def test_unconfirmed_incident_is_visible_as_a_review_requirement(status: str, world: Any) -> None:
    inputs = contract(upgraded=False, settings=True)
    inputs["records"].append(
        {
            "kind": "incident",
            "id": "one-report",
            "revision": 1,
            "subject_ids": ["pool"],
            "confidence": status,
            "effective_at": "2025-12-01T00:00:00Z",
            "known_at": "2025-12-02T00:00:00Z",
            "evidence": ["synthetic:one-report"],
        }
    )
    statement = ("The assurance comparison is review required.", "completeness.statement: review_required")
    r = ask(world, REVIEW, inputs, statement)
    assert shown(r) == [statement[0]]
    assert r["tool_receipts"][0]["output"]["completeness"]["because"] == f"incident_{status}"
    assert "assurance_review_required" in r["escalation"]["reasons"]


@needs_programs
def test_source_withdrawal_withholds_the_review_at_the_knowledge_cutoff(world: Any) -> None:
    inputs = contract(upgraded=False, settings=True)
    inputs["withdrawn"] = [{"source": "synthetic:doc", "known_at": LATE}]
    unchanged = ("The assurance comparison is complete within scope.", "completeness.statement: complete_within_scope")
    future = ask(world, REVIEW, inputs, unchanged)
    assert shown(future) == [unchanged[0]]

    inputs["withdrawn"] = [{"source": "synthetic:doc", "known_at": EARLY}]
    withheld = ("The comparison is incomplete, and the assurance statement is withheld.", "completeness.statement: withheld")
    misleading = ("The comparison is incomplete, and the state is applies.", "state: applies")
    current = ask(world, REVIEW, inputs, withheld, misleading)
    assert shown(current) == [withheld[0]]
    receipt = current["tool_receipts"][0]
    assert (receipt["status"], receipt["reason"]) == ("partial", "evidence_withdrawn")
    assert {r["source"] for r in receipt["output"]["completeness"]["withdrawn_evidence"]} == {"synthetic:doc"}
    assert "assumption: only withdrawals supplied with the request are considered" in receipt["notes"]
    assert "assurance_withheld" in current["escalation"]["reasons"]


@needs_programs
def test_governance_timeline_preserves_standing_and_withdrawal_in_the_specialist_receipt(world: Any) -> None:
    inputs = contract(upgraded=False, settings=True)
    inputs["governance_proposal"] = {"id": "test-proposal", "surface": "governance"}
    for name, stage, confidence, when in [
        ("synthetic.proposal", "proposed", "confirmed", "2025-12-01T00:00:00Z"),
        ("synthetic.queue", "queued", "confirmed", "2025-12-02T00:00:00Z"),
    ]:
        inputs["records"].append({
            "kind": "change", "id": name, "revision": 1, "subject_id": "pool", "surface": "governance",
            "stage": stage, "confidence": confidence, "proposal_id": "test-proposal", "effective_at": when,
            "known_at": when, "evidence": [name],
        })
    complete_scope = ("The assurance comparison is complete within scope.", "completeness.statement: complete_within_scope")
    current = ask(world, REVIEW, inputs, complete_scope)
    timeline = current["tool_receipts"][0]["output"]["governance_timeline"]
    assert shown(current) == [complete_scope[0]]
    assert (timeline["chain_id"], timeline["deployment_id"], timeline["status"]) == (ONE, "pool", "recorded")
    assert [(row["stage"], row["confidence"]) for row in timeline["events"]] == [("proposed", "confirmed"), ("queued", "confirmed")]
    assert timeline["events"][1]["citation"]["sources"] == ["synthetic.queue"]
    assert timeline["events"][1]["citation"]["digest"] == digest(inputs["records"][-1])

    inputs["records"][-1]["confidence"] = "disputed"
    disputed = ask(world, REVIEW, inputs, complete_scope)
    disputed_timeline = disputed["tool_receipts"][0]["output"]["governance_timeline"]
    assert (disputed_timeline["status"], disputed_timeline["reason"]) == ("withheld", "change_disputed")
    assert disputed_timeline["events"][1]["confidence"] == "disputed"
    assert "governance_evidence_unresolved" in disputed["escalation"]["reasons"]

    inputs["withdrawn"] = [{"source": "synthetic.queue", "known_at": EARLY}]
    withheld = ("The comparison is incomplete, and the assurance statement is withheld.", "completeness.statement: withheld")
    changed = ask(world, REVIEW, inputs, withheld, complete_scope)
    withheld_timeline = changed["tool_receipts"][0]["output"]["governance_timeline"]
    assert shown(changed) == [withheld[0]]
    assert (withheld_timeline["status"], withheld_timeline["reason"]) == ("withheld", "evidence_withdrawn")
    assert [row["stage"] for row in withheld_timeline["events"]] == ["proposed"]
    assert "governance_evidence_unresolved" in changed["escalation"]["reasons"]


@needs_programs
@pytest.mark.parametrize(("settings", "chain", "missing"), [
    (True, None, ["chain_id"]),
    (False, ONE, ["source_revision", "compiler.version", "compiler.optimizer_runs", "compiler.evm_version", "compiler.settings_digest"]),
], ids=["no chain recorded", "no source or compiler"])
def test_a_review_that_nothing_contradicts_can_be_an_unfinished_comparison(settings: bool, chain: str | None, missing: list[str], world: Any) -> None:
    honest = ("The comparison is incomplete, and the state is applies.", "state: applies")
    r = ask(world, REVIEW, contract(upgraded=False, settings=settings, chain=chain), honest, REVIEW.careless)
    receipt = r["tool_receipts"][0]
    assert (receipt["status"], receipt["reason"]) == ("partial", "comparison_incomplete")
    assert (receipt["output"]["state"], receipt["output"]["completeness"]["missing"]) == ("applies", missing)
    assert shown(r) == [honest[0]] and [c["reason"] for c in r["answer"]["rejected_claims"]] == ["incomplete_result_not_named"]


@needs_programs
@pytest.mark.parametrize(
    ("inputs", "quote", "overstatement"),
    [
        (contract(upgraded=True, settings=True), "state: invalidated", "The recorded review remains applicable."),
        (contract(upgraded=False, settings=False), "state: applies", "The comparison is incomplete, and its conclusion establishes applicability."),
        (contract(upgraded=False, settings=True), "state: applies", "The result resolves scope across the protocol."),
    ],
)
def test_an_assurance_citation_cannot_be_used_to_overstate_it(inputs: Json, quote: str, overstatement: str, world: Any) -> None:
    r = ask(world, REVIEW, inputs, (overstatement, quote))
    assert shown(r) == []
    assert [c["reason"] for c in r["answer"]["rejected_claims"]] == ["assurance_scope_not_preserved"]


@needs_programs
def test_what_became_known_after_the_question_is_refused(world: Any) -> None:
    with pytest.raises(DsiError) as e:
        ask(world, INCIDENTS["a reorganization replaces a payment"], blocks("two", seen=LATE), ("The balance is 7.", "balance: 7"))
    assert e.value.code == "message_after_as_of"


@needs_programs
def test_a_mirror_alone_confirms_nothing(world: Any) -> None:
    x = INCIDENTS["two providers disagree and a third is a mirror"]
    said = ("The comparison is incomplete, with 1 independent upstream.", "independent_upstreams: 1")
    r = ask(world, x, reports(("a", "up.one", "h"), ("mirror", "up.one", "h")), said)
    assert shown(r) == [said[0]] and r["tool_receipts"][0]["reason"] == "too_few_independent_sources"


