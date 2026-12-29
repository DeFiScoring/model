"""The evidence record that one result leaves for the next calculation."""

from __future__ import annotations

from typing import Any

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.profiles.handover import handover

Json = dict[str, Any]
AS_OF = "2026-01-01T00:00:00Z"


def row(position: int | None = 100, finality: str | None = "final", **over: Any) -> Json:
    block = None if position is None else {"position": position, "hash": f"h{position}"}
    return {
        "id": "one", "digest": "c" * 64, "basis": "observed", "chain_id": "eip155:1", "block": block, "finality": finality if block else None,
        "observed_at": "2025-12-31T23:50:00Z", "known_at": "2025-12-31T23:51:00Z", **over}


def receipt(method: str = "exposure.loan_to_value", *rows: Json, output: Json | None = None, **over: Any) -> Json:
    return {
        "method": method, "status": "ok", "basis": "observed", "output": output or {"ratio": "1/2"}, "output_digest": "d" * 64,
        "origin": {"as_of": AS_OF, "evidence": list(rows or (row(),))}, **over}


def refusal(r: Json) -> tuple[str, str]:
    with pytest.raises(DsiError) as e:
        handover(r)
    return e.value.kind, e.value.code


def test_a_result_keeps_the_oldest_event_the_latest_knowledge_and_the_highest_block() -> None:
    e = handover(receipt("exposure.leverage", row(90, observed_at="2025-12-31T22:00:00Z"), row(100, known_at="2025-12-31T23:58:00Z")))
    assert (e.observed_at, e.known_at) == ("2025-12-31T22:00:00.000Z", "2025-12-31T23:58:00.000Z")
    assert (e.position, e.block_hash, e.finality, e.basis, e.chain_id, e.digest) == (100, "h100", "final", "observed", "eip155:1", "d" * 64)


@pytest.mark.parametrize(("rows", "want"), [
    ((row(90, "not_final"), row(100)), "not_final"), ((row(90), row(100, "not_final")), "not_final"),
    ((row(90, "unknown"), row(100, "not_final")), "unknown"), ((row(None), row(100)), "final"),
])
def test_one_block_that_is_not_final_makes_the_result_so(rows: tuple[Json, ...], want: str) -> None:
    assert handover(receipt("exposure.leverage", *rows)).finality == want


def test_a_replay_rests_on_its_last_block_and_not_on_its_trusted_start() -> None:
    def replay(finalized: int) -> Json:
        return receipt("chain.replay", output={"projection": {"tip": {"position": 105, "hash": "h105"}}, "finalized": {"position": finalized, "hash": "f"}})

    a, b = handover(replay(100)), handover(replay(105))
    assert [(x.position, x.block_hash, x.finality) for x in (a, b)] == [(105, "h105", "not_final"), (105, "h105", "final")]
    assert refusal(receipt("chain.replay", output={"projection": None, "finalized": {"position": 1, "hash": "f"}})) == ("refused", "upstream_block_unknown")


def test_a_price_is_as_old_as_its_round() -> None:
    e = handover(receipt("oracle.reading", output={"age": 3000, "answer": "1"}))
    assert e.observed_at == "2025-12-31T23:10:00.000Z"
    # A young round does not make an old reading younger.
    assert handover(receipt("oracle.reading", output={"age": 5, "answer": "1"})).observed_at == "2025-12-31T23:50:00.000Z"
    for age in (None, "3000", True, -1):
        assert refusal(receipt("oracle.composed", output={"age": age})) == ("refused", "upstream_age_unknown")


@pytest.mark.parametrize("r", [receipt("stress.clearing"), receipt("lab.factor.summary"), receipt("weather.today"), receipt(basis="scenario")])
def test_what_is_no_calculation_from_records_becomes_an_assumption(r: Json) -> None:
    e = handover(r)
    assert (e.basis, e.position, e.block_hash, e.finality) == ("assumed", None, None, None)


@pytest.mark.parametrize(("r", "want"), [
    (receipt(status="partial"), ("refused", "upstream_result_incomplete")), (receipt(status="unknown", output=None), ("refused", "upstream_result_incomplete")),
    (receipt(origin=None), ("refused", "upstream_result_without_origin")), (receipt(origin={"as_of": AS_OF, "evidence": []}), ("refused", "upstream_result_without_origin")),
    (receipt("exposure.leverage", row(), row(chain_id="eip155:10")), ("refused", "upstream_result_of_several_chains")),
    (receipt("exposure.leverage", row(observed_at="yesterday")), ("drift", "upstream_result_malformed")),
])
def test_a_result_that_cannot_carry_its_doubt_is_refused(r: Json, want: tuple[str, str]) -> None:
    assert refusal(r) == want
