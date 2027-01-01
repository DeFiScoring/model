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
from specialists.scenarios.test_incidents import book, contract

from dsi_intelligence.core.canonical import canonical, digest, loads, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso, utc_ms
from dsi_intelligence.domain_tools.calls import Evidence
from dsi_intelligence.specialists.profiles.demo import CTX, ONE, scripted, task
from dsi_intelligence.specialists.profiles.handover import FieldLink, bind_inputs, corroborate_replay, handover
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.profiles.rust import rust_tools
from dsi_intelligence.workflows.flow import Replay, Tape

Json = dict[str, Any]
Say = tuple[str, str]
END = utc_ms("2026-01-01T00:00:00Z") or 0


def at(minutes_before: int) -> str:
    return iso(END - minutes_before * 60_000)


def block(known: int, name: str, position: int, parent: str, **moves: str) -> Json:
    return {"known": known, "kind": "block", "name": name, "position": position, "parent": parent, "moves": moves}


def final(known: int, name: str, position: int) -> Json:
    return {"known": known, "kind": "final", "name": name, "position": position}


def price(known: int, *, updated: int | None = None) -> Json:
    return {"known": known, "kind": "price", "updated": known if updated is None else updated}


def provider(name: str, upstream: str, head: str, *, known: int = 8) -> Json:
    return {"kind": "provider", "known": known, "name": name, "upstream": upstream, "head": head}


def depth(size: int) -> Json:
    return {"kind": "depth", "known": 5, "size": size}


UPGRADE = {"known": 20, "kind": "upgrade"}
OPEN = block(50, "a", 101, "g100", collateral="10", debt="6")
LIQUIDATED = block(40, "b", 102, "a", collateral="-6", debt="-5")
#: Replaces block 102, and nothing is liquidated in it.
INSTEAD = block(30, "c", 102, "a")
QUIET = [OPEN, LIQUIDATED, final(35, "b", 102), price(5)]
PROVIDERS = [provider("a", "up.one", "b"), provider("b", "up.two", "b")]


class Run:
    """What each layer said about the records that were known at one moment."""

    layers = ("chain", "price", "review", "providers", "liquidity", "risk")

    def __init__(
        self, client: Any, records: Sequence[Json], now: int = 0, *, replay_question: str = "What do the records say?",
        recorded: Json | None = None,
    ) -> None:
        self.now, self.client = at(now), client
        self.recorded, self.recordings = recorded, {}
        self.script_dispatches = 0
        self.records = sorted((r for r in records if r["known"] >= now), key=lambda r: (-r["known"], digest(r)))
        self.refused: dict[str, str] = {}
        tape = Evidence(
            id="tape", digest=digest(self.records), observed_at=at(max(now, min(r["known"] for r in self.records))), known_at=self.now, chain_id=ONE, position=100,
            block_hash="g100", finality="final")
        self.chain = self._ask("cross-chain-reasoning", "finality-state", "chain.replay", self._replay(), [tape], chain=ONE, question=replay_question)
        self.price = self._ask("oracle-integrity", "feed-freshness", "oracle.reading", self._price(), [tape])
        self.review = self._ask("contract-assurance", "control-inventory", "assurance.claim", self._review(), [tape], chain=ONE)
        reports = self._providers()
        self.providers = self._ask("cross-chain-reasoning", "finality-state", "chain.providers", reports, [tape], chain=ONE) if reports["reports"] else None
        books = self._of("depth")
        self.liquidity = self._ask("liquidity-liquidation", "depth-under-stress", "liquidity.depth", book(books[-1]["size"]), [tape], numeraire="SYNTH-USD") if books else None
        self.risk = self._risk()
        if recorded is not None:
            assert self.recordings == recorded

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
        return {"rounds": [{"round": 7, "answer": "250000000", "updated_at": (END - r["updated"] * 60_000) // 1000} for r in self._of("price")], "max_age_seconds": 3600}

    def _review(self) -> Json:
        return contract(upgraded=bool(self._of("upgrade")), settings=True)

    def _providers(self) -> Json:
        latest = {r["name"]: r for r in self._of("provider")}
        reports = []
        for name, row in sorted(latest.items()):
            head = {"position": LIQUIDATED["position"], "hash": row["head"]}
            reports.append({"provider": name, "upstream": row["upstream"], "network": ONE, "head": head, "finalized": None, "headers": [head]})
        return {"reports": reports, "min_independent": 2}

    def _risk(self) -> Json | None:
        """The host asks for the risk figure only with evidence that the earlier results have earned."""
        layers = {"chain": self.chain, "price": self.price}
        if self.providers is not None:
            layers["providers"] = self.providers
        used = {}
        for name, layer in layers.items():
            if not layer["tool_receipts"]:
                self.refused[name] = "upstream_receipt_missing"
                continue
            try:
                used[name] = handover(layer["tool_receipts"][0])
            except DsiError as e:
                self.refused[name] = e.code
        if self.refused:
            return None
        chain, price_result = (layer["tool_receipts"][0] for layer in (self.chain, self.price))
        balances = chain["output"]["projection"]["balances"]
        indices = {row["account"]: index for index, row in enumerate(balances)}
        inputs = {
            "collateral": [{"units": balances[indices["collateral"]]["balance"], "decimals": 0, "price": price_result["output"]["answer"], "price_decimals": 8}],
            "debts": [{"units": balances[indices["debt"]]["balance"], "decimals": 0, "price": "1", "price_decimals": 0}]}
        fields = [
            FieldLink(chain, ("projection", "balances", indices["collateral"], "balance"), ("collateral", 0, "units")),
            FieldLink(chain, ("projection", "balances", indices["debt"], "balance"), ("debts", 0, "units")),
            FieldLink(price_result, ("answer",), ("collateral", 0, "price")),
        ]
        evidence = bind_inputs(inputs, fields)
        if "providers" in used:
            try:
                evidence.append(corroborate_replay(layers["providers"]["tool_receipts"][0], chain))
            except DsiError as e:
                self.refused["providers"] = e.code
                return None
        return self._ask("risk-explanation", "account-health", "exposure.loan_to_value", inputs, evidence, numeraire="SYNTH-USD")

    def _ask(self, specialist: str, family: str, method: str, inputs: Json, used: list[Evidence], *, chain: str | None = None, numeraire: str | None = None,
             question: str = "What do the records say?") -> Json:
        kind = "scenario_result" if method == "liquidity.depth" else "computed_figure"
        say = [{"type": kind, "text": text, "quotes": [quote]} for text, quote in SAY[method]]
        provider = scripted(say)

        async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
            self.script_dispatches += 1
            r = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
            return {"ok": True, "json": json.loads(r["text"]), "run": {}, "tool_proposals": []}

        wish = {"method": method, "chain_id": chain, "numeraire": numeraire, "inputs": inputs, "evidence_digests": [e.digest for e in used]}
        t = {**task(specialist, family, question, as_of=self.now), "tools": [wish]}
        if method == "chain.providers":
            # The finality profile needs a hash-linked result alongside the provider comparison.
            t["tools"].append({**wish, "method": "chain.replay", "inputs": self._replay()})
        tools = rust_tools(self.client, admitted={e.digest: e for e in used}, max_age_seconds=3600, synthetic=True)
        tape = Tape(lambda: self.now, infer) if self.recorded is None else Replay(self.recorded[method])
        assert tape.now() == self.now
        answer = asyncio.run(run_specialist(t, tools=tools, infer=tape.infer, ctx={**CTX, "revision_time": "2025-12-01T00:00:00.000Z"}))
        self.recordings[method] = tape.record()
        return answer

    def digests(self) -> Json:
        return {k: digest(getattr(self, k)) for k in self.layers}

    def semantics(self) -> Json:
        report: Json = {"refused": self.refused}
        for layer in self.layers:
            result = getattr(self, layer)
            if result is None:
                report[layer] = None
                continue
            report[layer] = {
                "accepted": [(claim["text"], claim["mark"], claim["evidence"], claim.get("calculation")) for claim in result["claims"]],
                "withheld": result["answer"]["rejected_claims"],
                "uncertainty": result["uncertainty"],
                "gaps": result["answer"]["gaps"],
                "receipts": [(r["request_digest"], r["output_digest"], r["status"], r["reason"]) for r in result["tool_receipts"]],
            }
        return report


#: The script says the same in every run. Only what the records support may be shown.
SAY: dict[str, list[Say]] = {
    "chain.replay": [
        ("The last block is b.", "projection.tip.hash: b"), ("The last block is c.", "projection.tip.hash: c"), ("The replay is incomplete.", "status.state: gap"),
        ("The last block is a.", "projection.tip.hash: a"),
        ("The last block reportedly and probably is b.", "projection.tip.hash: b")],
    "oracle.reading": [("The age is 300.", "age: 300"), ("The price is stale, at an age of 7200 seconds.", "age: 7200"), ("The answer is 250000000.", "answer: 250000000")],
    "assurance.claim": [("The state of the review is applies.", "state: applies"), ("The state of the review is invalidated.", "state: invalidated")],
    "exposure.loan_to_value": [("The ratio is 1/10.", "ratio: 1/10"), ("The ratio is 6/25.", "ratio: 6/25")],
    "chain.providers": [
        ("The verdict of the comparison is agree.", "verdict: agree"),
        ("The comparison is incomplete: the providers contradict each other, with the verdict fork.", "verdict: fork"),
    ],
    "liquidity.depth": [
        ("In this scenario 12 units are sold.", "filled: 12"),
        ("In this scenario the sale is incomplete: 8 units stay unsold.", "unfilled: 8"),
    ],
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
def test_a_balance_inside_a_missing_range_is_withheld(world: Any) -> None:
    later = block(30, "later", 103, "b")
    question = "What was the collateral balance at block 101?"
    r = Run(world, [later, price(5), *PROVIDERS, depth(10)], replay_question=question)
    receipt = r.chain["tool_receipts"][0]
    assert r.chain["task"]["question"] == question
    assert (receipt["status"], receipt["reason"]) == ("partial", "history_incomplete")
    assert shown(r.chain) == ["The replay is incomplete."]
    assert r.risk is None and r.refused["chain"] == "upstream_result_incomplete"


@needs_programs
def test_a_price_that_stopped_stops_the_risk_figure_and_not_the_chain(world: Any) -> None:
    r = Run(world, [OPEN, LIQUIDATED, final(35, "b", 102), price(5, updated=120)])
    assert shown(r.price) == ["The price is stale, at an age of 7200 seconds."] and "incomplete_figures" in r.price["escalation"]["reasons"]
    assert (r.risk, r.refused, shown(r.chain)) == (None, {"price": "upstream_result_incomplete"}, ["The last block is b."])


@needs_programs
def test_an_upgrade_changes_the_review_and_no_balance(world: Any) -> None:
    r = Run(world, [*QUIET, UPGRADE])
    assert shown(r.review) == ["The state of the review is invalidated."] and shown(r.risk) == ["The ratio is 1/10."]


@needs_programs
def test_two_incidents_on_one_timeline_are_both_named(world: Any) -> None:
    r = Run(world, [LIQUIDATED, price(5, updated=120), UPGRADE])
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


@needs_programs
def test_provider_disagreement_and_mirror_reach_the_risk_boundary(world: Any) -> None:
    conflicting = [*QUIET, *PROVIDERS, provider("mirror", "up.one", "b"), provider("b", "up.two", "other", known=7), depth(10)]
    incident = Run(world, conflicting)
    assert shown(incident.providers) == ["The comparison is incomplete: the providers contradict each other, with the verdict fork."]
    assert incident.providers["tool_receipts"][0]["output"]["independent_upstreams"] == 2
    assert incident.providers["tool_receipts"][0]["reason"] == "providers_contradict"
    assert incident.risk is None and incident.refused == {"providers": "upstream_result_incomplete"}
    quiet = Run(world, [*QUIET, *PROVIDERS, depth(10)])
    assert shown(quiet.providers) == ["The verdict of the comparison is agree."] and shown(quiet.risk) == ["The ratio is 1/10."]
    assert incident.digests() == Run(world, list(reversed(conflicting))).digests()


@needs_programs
def test_an_eighty_percent_depth_loss_keeps_the_unsold_quantity_in_the_scenario(world: Any) -> None:
    records = [*QUIET, *PROVIDERS]
    quiet, incident = (Run(world, [*records, depth(size)]) for size in (10, 2))
    assert shown(quiet.liquidity) == ["In this scenario 12 units are sold."]
    assert shown(incident.liquidity) == ["In this scenario the sale is incomplete: 8 units stay unsold."]
    assert "tool_partial:liquidity.depth:book_exhausted" in incident.liquidity["answer"]["gaps"]
    assert [claim["mark"] for claim in incident.liquidity["claims"]] == ["simulated"]
    assert shown(incident.risk) == shown(quiet.risk) == ["The ratio is 1/10."]


COMMON = [*QUIET, *PROVIDERS, depth(10)]
AFTER_FORK = [OPEN, LIQUIDATED, INSTEAD, final(35, "a", 101), price(5)]
CURRENT_PROVIDERS = [provider("a", "up.one", "c"), provider("b", "up.two", "c")]
DISPUTED = [provider("mirror", "up.one", "b"), provider("b", "up.two", "other", known=7)]
FROZEN_PRICE = [OPEN, LIQUIDATED, final(35, "b", 102), price(5, updated=120)]


@pytest.mark.parametrize(
    ("records", "layer", "tool_reason", "claim", "withheld", "refused"),
    [
        pytest.param(COMMON, "chain", None, "The last block is b.", "The last block reportedly and probably is b.", {}, id="quiet"),
        pytest.param([*AFTER_FORK, *CURRENT_PROVIDERS, depth(10)], "chain", None,
                     "The last block is c.", "The last block is b.", {}, id="reorganization"),
        pytest.param([LIQUIDATED, price(5), *PROVIDERS, depth(10)], "chain", "history_incomplete",
                     "The replay is incomplete.", "The last block is b.", {"chain": "upstream_result_incomplete"}, id="missing-blocks"),
        pytest.param([*COMMON, *DISPUTED], "providers", "providers_contradict",
                     "The comparison is incomplete: the providers contradict each other, with the verdict fork.",
                     "The verdict of the comparison is agree.", {"providers": "upstream_result_incomplete"}, id="provider-disagreement"),
        pytest.param([*QUIET, *PROVIDERS, depth(2)], "liquidity", "book_exhausted",
                     "In this scenario the sale is incomplete: 8 units stay unsold.", "In this scenario 12 units are sold.", {}, id="liquidity-loss"),
        pytest.param([*FROZEN_PRICE, *PROVIDERS, depth(10)], "price", "price_stale",
                     "The price is stale, at an age of 7200 seconds.", "The answer is 250000000.",
                     {"price": "upstream_result_incomplete"}, id="responding-stale-feed"),
        pytest.param([*COMMON, UPGRADE], "review", None, "The state of the review is invalidated.",
                     "The state of the review is applies.", {}, id="upgrade-after-review"),
        pytest.param([LIQUIDATED, price(5, updated=120), *PROVIDERS, *DISPUTED, depth(2), UPGRADE],
                     "chain", "history_incomplete", "The replay is incomplete.", "The last block is b.",
                     {name: "upstream_result_incomplete" for name in ("chain", "price", "providers")}, id="combined-incidents"),
    ],
)
@needs_programs
def test_incident_matrix_matches_fresh_execution_and_recorded_replay(
    world: Any, records: list[Json], layer: str, tool_reason: str | None, claim: str, withheld: str, refused: Json,
) -> None:
    fresh = Run(world, records)
    repeated = Run(world, list(reversed(records)), recorded=loads(canonical(fresh.recordings)))
    assert fresh.script_dispatches > 0 and repeated.script_dispatches == 0
    assert repeated.semantics() == fresh.semantics()
    assert repeated.digests() == fresh.digests()

    result = getattr(fresh, layer)
    assert shown(result) == [claim]
    assert [c["mark"] for c in result["claims"]] == ["simulated" if layer == "liquidity" else "calculated"]
    assert {row["claim_digest"] for row in result["answer"]["rejected_claims"]} >= {sha256(withheld)}
    assert reason(result) == tool_reason and fresh.refused == refused
    if tool_reason is not None:
        assert "incomplete_figures" in result["uncertainty"]
    if records == COMMON:
        assert {k: bool(getattr(fresh, k)["claims"]) for k in Run.layers} == dict.fromkeys(Run.layers, True)
        assert {"claim_digest": sha256(withheld), "reason": "wording_contradicts_the_mark"} in result["answer"]["rejected_claims"]
        binding = fresh.risk["claims"][0]["calculation"]
        receipt = fresh.risk["tool_receipts"][0]
        assert (binding["field"], binding["value"], binding["receipt_digest"]) == ("ratio", "1/10", digest(receipt))
        expected_inputs = fresh.risk["task"]["tools"][0]["evidence_digests"]
        assert {r["digest"] for r in receipt["origin"]["evidence"]} == set(expected_inputs)
    elif records == [*AFTER_FORK, *CURRENT_PROVIDERS, depth(10)]:
        assert shown(fresh.risk) == [] and reason(fresh.risk) == "evidence_not_final"
    elif refused:
        assert fresh.risk is None
    if "price" in refused:
        assert reason(fresh.price) == "price_stale"
    if "providers" in refused:
        assert reason(fresh.providers) == "providers_contradict"
    if tool_reason == "price_stale":
        request = fresh.price["task"]["tools"][0]
        assert request["inputs"]["rounds"][0]["updated_at"] == (END - 120 * 60_000) // 1000
        assert {r["known_at"] for r in fresh.price["tool_receipts"][0]["origin"]["evidence"]} == {at(0)}
    if UPGRADE in records:
        assert shown(fresh.review) == ["The state of the review is invalidated."]


@needs_programs
def test_provider_agreement_on_an_orphan_cannot_support_a_finalized_replacement(world: Any) -> None:
    records = [OPEN, LIQUIDATED, INSTEAD, final(35, "a", 101), final(10, "c", 102), price(5), *PROVIDERS, depth(10)]
    incident = Run(world, records)
    assert shown(incident.chain) == ["The last block is c."]
    assert shown(incident.providers) == ["The verdict of the comparison is agree."]
    assert incident.risk is None
    assert incident.refused == {"providers": "provider_agreement_off_replay"}
    corrected = Run(world, [*records, provider("a", "up.one", "c", known=6), provider("b", "up.two", "c", known=6)])
    assert shown(corrected.risk) == ["The ratio is 6/25."]



@needs_programs
def test_recorded_specialist_reply_cannot_answer_a_changed_question(world: Any) -> None:
    fresh = Run(world, COMMON)
    with pytest.raises(DsiError, match="model_request_changed"):
        Run(world, COMMON, replay_question="Describe a different block.", recorded=loads(canonical(fresh.recordings)))
