"""The evidence record that one result leaves for the next calculation."""

from __future__ import annotations

from typing import Any

import pytest

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.profiles.handover import FieldLink, bind_inputs, handover

Json = dict[str, Any]
AS_OF = "2026-01-01T00:00:00Z"


def row(position: int | None = 100, finality: str | None = "final", **over: Any) -> Json:
    block = None if position is None else {"position": position, "hash": f"h{position}"}
    return {
        "id": "one", "digest": "c" * 64, "basis": "observed", "chain_id": "eip155:1", "block": block, "finality": finality if block else None,
        "observed_at": "2025-12-31T23:50:00Z", "known_at": "2025-12-31T23:51:00Z", **over}


def receipt(method: str = "exposure.loan_to_value", *rows: Json, output: Json | None = None, **over: Any) -> Json:
    output = output or {"ratio": "1/2"}
    basis = over.get("basis", "observed")
    engine = {"name": "domain-tools", "version": "1", "build_digest": "1" * 64}
    native = {
        "schema": "dsi.domain-receipt/1", "state": "calculated", "reason": None, "method": {"id": method},
        "basis": basis, "result_digest": digest(output), "as_of": AS_OF, "evidence": list(rows or (row(),)),
        "tool": {"name": engine["name"], "version": engine["version"], "digest": engine["build_digest"]},
    }
    return {
        "method": method, "status": "ok", "basis": basis, "output": output, "output_digest": digest(output),
        "engine": engine, "origin": native, **over,
    }


def refusal(r: Json) -> tuple[str, str]:
    with pytest.raises(DsiError) as e:
        handover(r)
    return e.value.kind, e.value.code


def test_a_result_keeps_the_oldest_event_the_latest_knowledge_and_the_highest_block() -> None:
    r = receipt("exposure.leverage", row(90, observed_at="2025-12-31T22:00:00Z"), row(100, known_at="2025-12-31T23:58:00Z"))
    e = handover(r)
    assert (e.observed_at, e.known_at) == ("2025-12-31T22:00:00.000Z", "2026-01-01T00:00:00.000Z")
    assert (e.position, e.block_hash, e.finality, e.basis, e.chain_id, e.digest) == (100, "h100", "final", "observed", "eip155:1", digest(r))


def test_equal_values_from_different_blocks_have_distinct_handover_identities() -> None:
    a, b = receipt("exposure.leverage", row(100)), receipt("exposure.leverage", row(101))
    assert a["output_digest"] == b["output_digest"]
    assert handover(a).digest != handover(b).digest


def test_conflicting_hashes_at_the_same_height_cannot_make_final_evidence() -> None:
    one, two = row(100), row(100, block={"position": 100, "hash": "another"})
    assert refusal(receipt("exposure.leverage", one, two)) == ("refused", "upstream_blocks_conflict")
    replay = receipt("chain.replay", output={"projection": {"tip": {"position": 100, "hash": "other"}}, "finalized": {"position": 100, "hash": "h100"}})
    assert handover(replay).finality == "not_final"


@pytest.mark.parametrize(("rows", "want"), [
    ((row(90, "not_final"), row(100)), "not_final"), ((row(90), row(100, "not_final")), "not_final"),
    ((row(90, "unknown"), row(100, "not_final")), "unknown"), ((row(None), row(100)), "final"),
])
def test_one_block_that_is_not_final_makes_the_result_so(rows: tuple[Json, ...], want: str) -> None:
    assert handover(receipt("exposure.leverage", *rows)).finality == want


def test_a_replay_rests_on_its_last_block_and_not_on_its_trusted_start() -> None:
    def replay(finalized: int) -> Json:
        return receipt("chain.replay", output={"projection": {"tip": {"position": 105, "hash": "h105"}}, "finalized": {"position": finalized, "hash": f"h{finalized}"}})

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


def test_a_partial_native_result_cannot_be_promoted_by_its_outer_receipt() -> None:
    r = receipt(output={"ratio": "1/2"})
    r["origin"].update(
        state="partial", reason="history_incomplete", result_digest=r["output_digest"],
        method={"id": r["method"]}, basis=r["basis"],
    )
    assert refusal(r) == ("refused", "upstream_result_incomplete")


@pytest.mark.parametrize("change", [
    {"method": {"id": "lending.health"}}, {"result_digest": "0" * 64}, {"basis": "scenario"}, {"tool": {}}, {"method": "exposure.loan_to_value"},
])
def test_rewrapped_results_must_match_their_native_receipt(change: Json) -> None:
    r = receipt()
    r["origin"].update(change)
    assert refusal(r) == ("drift", "upstream_receipt_mismatch")

def test_downstream_values_must_match_their_named_fields():
    r = receipt(output={"collateral": "9", "debt": "6"})
    links = [FieldLink(r, ("collateral",), ("collateral", 0, "units")), FieldLink(r, ("debt",), ("debt", 0, "units"))]
    downstream = {"collateral": [{"units": "9"}], "debt": [{"units": "6"}]}
    (bound,) = bind_inputs(downstream, links)
    assert bound != handover(r) and bound.known_at == handover(r).known_at and bound.block_hash == handover(r).block_hash
    assert bind_inputs(downstream, links[::-1]) == [bound]
    with pytest.raises(DsiError, match="upstream_field_ambiguous"):
        bind_inputs(downstream, [links[0], links[0]])
    with pytest.raises(DsiError, match="upstream_field_mismatch"):
        bind_inputs({"collateral": [{"units": "6"}], "debt": [{"units": "9"}]}, links)
    with pytest.raises(DsiError, match="upstream_field_missing"):
        bind_inputs({"collateral": [{"units": "9"}]}, links)
    with pytest.raises(DsiError, match="upstream_output_changed"):
        bind_inputs({"collateral": [{"units": "6"}], "debt": [{"units": "9"}]}, [FieldLink(r | {"output": {"collateral": "6"}}, ("collateral",), ("collateral", 0, "units"))])


def test_equal_values_in_different_fields_get_different_lineage():
    r = receipt(output={"collateral": "6", "debt": "6"})
    a = bind_inputs({"amount": "6"}, [FieldLink(r, ("collateral",), ("amount",))])
    b = bind_inputs({"amount": "6"}, [FieldLink(r, ("debt",), ("amount",))])
    assert a[0].digest != b[0].digest


@pytest.mark.parametrize("index", [-1, True, "0"])
def test_field_links_use_explicit_object_names_and_nonnegative_array_indices(index: str | int) -> None:
    r = receipt(output={"balances": ["6"]})
    with pytest.raises(DsiError, match="upstream_field_missing"):
        bind_inputs({"amount": "6"}, [FieldLink(r, ("balances", index), ("amount",))])
