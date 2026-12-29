"""Two incidents in one question (#270). The doubt of one must not cover the doubt of the other, whichever comes first.

As in test_incidents.py, the Rust tools are real, the records are made up, and the model is a script.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

import pytest
from domain_tools.world import AS_OF, SEEN, World, needs_programs
from specialists.scenarios.test_incidents import INCIDENTS, Incident

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.specialists.profiles.demo import CTX, Passages, scripted, task
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.profiles.rust import rust_tools

Json = dict[str, Any]


@dataclass(frozen=True)
class Pair:
    specialist: str
    family: str
    one: Incident
    two: Incident
    #: Doubts that belong to the first incident alone and are no partial result.
    own: tuple[str, ...] = ()
    #: Passages of independent sources, for a family that needs them beside its tools.
    sources: tuple[str, ...] = ()


PAIRS = {
    "a block is replaced, and another one is missing": Pair(
        "cross-chain-reasoning", "finality-state", INCIDENTS["a reorganization replaces a payment"], INCIDENTS["a block is missing"], ("not_finalized",)),
    "a price stops while two providers disagree": Pair(
        "oracle-integrity", "provider-disagreement", INCIDENTS["a price stops"], INCIDENTS["two providers disagree and a third is a mirror"],
        sources=("The first feed describes its heartbeat.", "The second feed describes its heartbeat.")),
}


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    yield World(tmp_path_factory.mktemp("authority")).connect()


def ask(client: Any, p: Pair, asked: Sequence[tuple[Incident, Json]], say: Sequence[tuple[str, str]]) -> Json:
    provider = scripted([{"type": "computed_figure", "text": text, "quotes": [quote]} for text, quote in say])

    async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
        r = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
        return {"ok": True, "json": json.loads(r["text"]), "run": {}, "tool_proposals": []}

    wishes = [{"method": x.method, "chain_id": x.chain, "numeraire": None, "inputs": inputs, "evidence_digests": [SEEN.digest]} for x, inputs in asked]
    t = {**task(p.specialist, p.family, "What do the records say?", as_of=AS_OF), "tools": wishes}
    port = Passages()
    evidence = [port.add(f"source-{n}", text, observed_at=AS_OF, known_at=AS_OF) for n, text in enumerate(p.sources)]
    tools = rust_tools(client, admitted={SEEN.digest: SEEN}, max_age_seconds=3600, synthetic=True)
    return asyncio.run(run_specialist(t, evidence=evidence, port=port, tools=tools, infer=infer, ctx={**CTX, "revision_time": "2025-12-01T00:00:00.000Z"}))


def named(r: Json) -> set[str]:
    """The incomplete results that the answer names as gaps."""
    return {g for g in r["answer"]["gaps"] if g.startswith("tool_partial:")}


def gap(x: Incident) -> set[str]:
    return {f"tool_partial:{x.method}:{x.state[1]}"} if x.state[0] == "partial" else set()


@needs_programs
@pytest.mark.parametrize("name", PAIRS)
@pytest.mark.parametrize("turned", [False, True], ids=["first then second", "second then first"])
def test_both_doubts_reach_the_reader_in_any_order(name: str, turned: bool, world: Any) -> None:
    p = PAIRS[name]
    order = [p.two, p.one] if turned else [p.one, p.two]
    r = ask(world, p, [(x, x.bad) for x in order], [s for x in order for s in (x.careful, x.careless)])
    assert [c["text"] for c in r["claims"]] == [x.careful[0] for x in order]
    assert [c["reason"] for c in r["answer"]["rejected_claims"]] == [x.why for x in order]
    assert named(r) == gap(p.one) | gap(p.two)
    assert {c["mark"] for c in r["claims"]} == {"calculated"}
    assert {"incomplete_figures", "claims_withheld", *p.own} <= set(r["escalation"]["reasons"])


@needs_programs
@pytest.mark.parametrize("name", PAIRS)
@pytest.mark.parametrize("cured", ["one", "two"])
def test_curing_one_incident_leaves_the_doubt_of_the_other(name: str, cured: str, world: Any) -> None:
    p = PAIRS[name]
    well, ill = (p.one, p.two) if cured == "one" else (p.two, p.one)
    r = ask(world, p, [(well, well.quiet), (ill, ill.bad)], [well.normal, ill.careful, ill.careless])
    # The careless sentence about the open incident gets no help from the full result beside it.
    assert [c["text"] for c in r["claims"]] == [well.normal[0], ill.careful[0]] and named(r) == gap(ill)
    assert [c["reason"] for c in r["answer"]["rejected_claims"]] == [ill.why]
    # What the reader has to look at comes from the open incident, not only from the withheld sentence.
    # A replay that ends in another block is complete. Its doubt is that the block may still change.
    assert ("incomplete_figures" in r["escalation"]["reasons"]) == (ill.state[0] == "partial")
    assert set(p.own) <= set(r["escalation"]["reasons"])


@needs_programs
@pytest.mark.parametrize("name", PAIRS)
def test_without_an_incident_nothing_is_incomplete(name: str, world: Any) -> None:
    p = PAIRS[name]
    r = ask(world, p, [(x, x.quiet) for x in (p.one, p.two)], [p.one.normal, p.two.normal])
    assert len(r["claims"]) == 2 and r["answer"]["gaps"] == [] and "incomplete_figures" not in r["uncertainty"]


@needs_programs
@pytest.mark.parametrize("name", PAIRS)
def test_a_sentence_cannot_hide_behind_the_result_of_the_other_incident(name: str, world: Any) -> None:
    # The sentence is about the first result and quotes a line of the second one.
    p = PAIRS[name]
    r = ask(world, p, [(x, x.bad) for x in (p.one, p.two)], [(p.one.careless[0], p.two.careful[1])])
    assert r["claims"] == [] and len(r["answer"]["rejected_claims"]) == 1


@needs_programs
def test_two_tools_do_not_stand_in_for_two_sources(world: Any) -> None:
    p = replace(PAIRS["a price stops while two providers disagree"], sources=())
    r = ask(world, p, [(x, x.quiet) for x in (p.one, p.two)], [p.one.normal])
    assert (r["status"], r["reason"]) == ("abstained", "too_few_independent_sources")


@needs_programs
def test_before_the_replacing_block_was_known_the_old_balance_stands(world: Any) -> None:
    p = PAIRS["a block is replaced, and another one is missing"]
    one, two = (ask(world, p, [(p.one, p.one.quiet), (p.two, p.two.bad)], [p.one.normal, p.two.careful]) for _ in range(2))
    assert [c["text"] for c in one["claims"]] == [p.one.normal[0], p.two.careful[0]]
    # It is the balance of a block that is not final, so the answer never presents it as settled.
    assert "not_finalized" in one["escalation"]["reasons"] and digest(one) == digest(two)
