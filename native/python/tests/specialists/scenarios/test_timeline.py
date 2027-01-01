"""One made-up history goes through every layer: chain, price, risk and contract review (#270).

Each layer is the specialist with the real Rust tool, and the result of one is the evidence of the next (`handover.py`). Account x
has 10 collateral and 6 debt after block 101. Block 102 liquidates 6 collateral for 5 debt. The model is a script.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from domain_tools.world import World, needs_programs
from specialists.scenarios.test_incidents import contract

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso, utc_ms
from dsi_intelligence.domain_tools.calls import Evidence
from dsi_intelligence.specialists.profiles.demo import CTX, ONE, scripted, task
from dsi_intelligence.specialists.profiles.handover import handover
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.profiles.rust import rust_tools

Json = dict[str, Any]
Say = tuple[str, str]
END = utc_ms("2026-01-01T00:00:00Z") or 0


def at(minutes_before: int) -> str:
    return iso(END - minutes_before * 60_000)


def block(known: int, name: str, position: int, parent: str, **moves: str) -> Json:
    return {"known": known, "kind": "block", "name": name, "position": position, "parent": parent, "moves": moves}


def final(known: int, name: str, position: int) -> Json:
    return {"known": known, "kind": "final", "name": name, "position": position}


def price(known: int) -> Json:
    return {"known": known, "kind": "price"}


UPGRADE = {"known": 20, "kind": "upgrade"}
OPEN = block(50, "a", 101, "g100", collateral="10", debt="6")
LIQUIDATED = block(40, "b", 102, "a", collateral="-6", debt="-5")
#: Replaces block 102, and nothing is liquidated in it.
INSTEAD = block(30, "c", 102, "a")
QUIET = [OPEN, LIQUIDATED, final(35, "b", 102), price(5)]


class Run:
    """What each layer said about the records that were known at one moment."""

    def __init__(self, client: Any, records: Sequence[Json], now: int = 0) -> None:
        self.now, self.client = at(now), client
        self.records = sorted((r for r in records if r["known"] >= now), key=lambda r: (-r["known"], digest(r)))
        self.refused: dict[str, str] = {}
        tape = Evidence(
            id="tape", digest=digest(self.records), observed_at=at(max(now, min(r["known"] for r in self.records))), known_at=self.now, chain_id=ONE, position=100,
            block_hash="g100", finality="final")
        self.chain = self._ask("cross-chain-reasoning", "finality-state", "chain.replay", self._replay(), [tape], chain=ONE)
        self.price = self._ask("oracle-integrity", "feed-freshness", "oracle.reading", self._price(), [tape])
        self.review = self._ask("contract-assurance", "control-inventory", "assurance.claim", self._review(), [tape], chain=ONE)
        self.risk = self._risk()

    def _of(self, kind: str) -> list[Json]:
        return [r for r in self.records if r["kind"] == kind]

    def _replay(self) -> Json:
        messages: list[Json] = []
        for r in self._of("block"):
            items = [{"ordinal": n, "account": k, "delta": v} for n, (k, v) in enumerate(sorted(r["moves"].items()))]
            header = {"position": r["position"], "parent": r["parent"], "observed_at": at(r["known"])}
            messages += [
                {"network": ONE, "op": "header", "hash": r["name"], **header}, {"network": ONE, "op": "logs", "block_hash": r["name"], "total": len(items), "items": items},
                {"network": ONE, "op": "head", "hash": r["name"]}]
        messages += [{"network": ONE, "op": "finalized", "hash": r["name"], "position": r["position"]} for r in self._of("final")]
        start = {"position": 100, "hash": "g100", "total_work": None}
        return {"start": start, "checkpoint": None, "max_rewind": 8, "messages": messages, "through": "head", "return_checkpoint": False}

    def _price(self) -> Json:
        return {"rounds": [{"round": 7, "answer": "250000000", "updated_at": (END - r["known"] * 60_000) // 1000} for r in self._of("price")], "max_age_seconds": 3600}

    def _review(self) -> Json:
        return contract(upgraded=bool(self._of("upgrade")), settings=True)

    def _risk(self) -> Json | None:
        """The host asks for the risk figure only with evidence that the earlier results have earned."""
        used = []
        for name, layer in (("chain", self.chain), ("price", self.price)):
            try:
                used.append(handover(layer["tool_receipts"][0]))
            except DsiError as e:
                self.refused[name] = e.code
        if self.refused:
            return None
        held = {b["account"]: b["balance"] for b in self.chain["tool_receipts"][0]["output"]["projection"]["balances"]}
        answer = self.price["tool_receipts"][0]["output"]["answer"]
        inputs = {
            "collateral": [{"units": held["collateral"], "decimals": 0, "price": answer, "price_decimals": 8}],
            "debts": [{"units": held["debt"], "decimals": 0, "price": "1", "price_decimals": 0}]}
        return self._ask("risk-explanation", "account-health", "exposure.loan_to_value", inputs, used, numeraire="SYNTH-USD")

    def _ask(self, specialist: str, family: str, method: str, inputs: Json, used: list[Evidence], *, chain: str | None = None, numeraire: str | None = None) -> Json:
        say = [{"type": "computed_figure", "text": text, "quotes": [quote]} for text, quote in SAY[method]]
        provider = scripted(say)

        async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
            r = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
            return {"ok": True, "json": json.loads(r["text"]), "run": {}, "tool_proposals": []}

        wish = {"method": method, "chain_id": chain, "numeraire": numeraire, "inputs": inputs, "evidence_digests": [e.digest for e in used]}
        t = {**task(specialist, family, "What do the records say?", as_of=self.now), "tools": [wish]}
        tools = rust_tools(self.client, admitted={e.digest: e for e in used}, max_age_seconds=3600, synthetic=True)
        return asyncio.run(run_specialist(t, tools=tools, infer=infer, ctx={**CTX, "revision_time": "2025-12-01T00:00:00.000Z"}))

    def digests(self) -> Json:
        return {k: digest(getattr(self, k)) for k in ("chain", "price", "review", "risk")}


#: The script says the same in every run. Only what the records support may be shown.
SAY: dict[str, list[Say]] = {
    "chain.replay": [
        ("The last block is b.", "projection.tip.hash: b"), ("The last block is c.", "projection.tip.hash: c"), ("The replay is incomplete.", "status.state: gap"),
        ("The last block is a.", "projection.tip.hash: a")],
    "oracle.reading": [("The age is 300.", "age: 300"), ("The price is stale, at an age of 7200 seconds.", "age: 7200"), ("The answer is 250000000.", "answer: 250000000")],
    "assurance.claim": [("The state of the review is applies.", "state: applies"), ("The state of the review is invalidated.", "state: invalidated")],
    "exposure.loan_to_value": [("The ratio is 1/10.", "ratio: 1/10"), ("The ratio is 6/25.", "ratio: 6/25")],
}


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    yield World(tmp_path_factory.mktemp("authority")).connect()


def shown(r: Json | None) -> list[str]:
    assert r is not None
    return [c["text"] for c in r["claims"]]


def reason(r: Json) -> str | None:
    return r["tool_receipts"][0]["reason"]


@needs_programs
def test_without_an_incident_every_layer_gives_a_full_answer(world: Any) -> None:
    r = Run(world, QUIET)
    assert (shown(r.chain), shown(r.price)) == (["The last block is b."], ["The age is 300.", "The answer is 250000000."])
    assert (shown(r.review), shown(r.risk), r.refused) == (["The state of the review is applies."], ["The ratio is 1/10."], {})
    for x in (r.chain, r.price, r.review, r.risk):
        assert reason(x) is None and x["answer"]["gaps"] == [] and "not_finalized" not in x["uncertainty"]
        assert {c["mark"] for c in x["claims"]} == {"calculated"}


@needs_programs
def test_a_replaced_liquidation_gives_no_risk_figure_until_its_block_is_final(world: Any) -> None:
    changed = [OPEN, LIQUIDATED, INSTEAD, final(35, "a", 101), price(5)]
    r = Run(world, changed)
    assert shown(r.chain) == ["The last block is c."] and "not_finalized" in r.chain["escalation"]["reasons"]
    # The chain layer can speak of the new block. A risk figure over it has to wait.
    assert r.risk is not None and shown(r.risk) == [] and reason(r.risk) == "evidence_not_final" and r.risk["status"] == "abstained"
    assert r.risk["escalation"]["needed"]
    settled = Run(world, [*changed, final(10, "c", 102)])
    assert shown(settled.risk) == ["The ratio is 6/25."] and "not_finalized" not in settled.chain["uncertainty"]


@needs_programs
def test_a_missing_block_stops_every_figure_above_it(world: Any) -> None:
    r = Run(world, [LIQUIDATED, price(5)])
    assert shown(r.chain) == ["The replay is incomplete."] and "tool_partial:chain.replay:history_incomplete" in r.chain["answer"]["gaps"]
    assert (r.risk, r.refused) == (None, {"chain": "upstream_result_incomplete"})
    assert shown(r.price) == ["The age is 300.", "The answer is 250000000."]


@needs_programs
def test_a_price_that_stopped_stops_the_risk_figure_and_not_the_chain(world: Any) -> None:
    r = Run(world, [OPEN, LIQUIDATED, final(35, "b", 102), price(120)])
    assert shown(r.price) == ["The price is stale, at an age of 7200 seconds."] and "incomplete_figures" in r.price["escalation"]["reasons"]
    assert (r.risk, r.refused, shown(r.chain)) == (None, {"price": "upstream_result_incomplete"}, ["The last block is b."])


@needs_programs
def test_an_upgrade_changes_the_review_and_no_balance(world: Any) -> None:
    r = Run(world, [*QUIET, UPGRADE])
    assert shown(r.review) == ["The state of the review is invalidated."] and shown(r.risk) == ["The ratio is 1/10."]


@needs_programs
def test_two_incidents_on_one_timeline_are_both_named(world: Any) -> None:
    r = Run(world, [LIQUIDATED, price(120), UPGRADE])
    assert (r.risk, r.refused) == (None, {"chain": "upstream_result_incomplete", "price": "upstream_result_incomplete"})
    assert [reason(x) for x in (r.chain, r.price)] == ["history_incomplete", "price_stale"]
    assert shown(r.review) == ["The state of the review is invalidated."]


@needs_programs
def test_a_question_from_before_the_incident_gets_the_answer_of_that_time(world: Any) -> None:
    records = [OPEN, LIQUIDATED, final(35, "b", 102), price(33), UPGRADE]
    before = Run(world, records, now=25)
    assert shown(before.review) == ["The state of the review is applies."] and shown(before.risk) == ["The ratio is 1/10."]
    # What came later changes nothing about it.
    assert before.digests() == Run(world, [r for r in records if r["known"] >= 25], now=25).digests()
    assert shown(Run(world, records).review) == ["The state of the review is invalidated."]


@needs_programs
def test_two_runs_and_another_order_give_the_same_digests(world: Any) -> None:
    records = [OPEN, LIQUIDATED, INSTEAD, final(35, "a", 101), final(10, "c", 102), price(5), UPGRADE]
    want = Run(world, records).digests()
    for seed in range(3):
        mixed = list(records)
        random.Random(seed).shuffle(mixed)
        assert Run(world, mixed).digests() == want


@needs_programs
def test_blocks_that_arrive_late_give_the_same_balances(world: Any) -> None:
    # Here the program itself gets the records in another order: the child before its parent.
    late = [{**OPEN, "known": 38}, LIQUIDATED, final(35, "b", 102), price(5)]
    one, two = Run(world, QUIET), Run(world, late)
    assert one.chain["tool_receipts"][0]["request_digest"] != two.chain["tool_receipts"][0]["request_digest"]
    assert shown(one.risk) == shown(two.risk) == ["The ratio is 1/10."]
