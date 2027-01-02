"""The Python client against the real programs. Without them these tests are skipped, and a skipped test is not a pass."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from domain_tools.world import SEEN, WHO, World, needs_programs, question

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.domain_tools.client import connect

pytestmark = needs_programs
VECTORS = Path(__file__).resolve().parents[4] / "migration/domain/finance/vectors"


@pytest.fixture
def w(tmp_path: Path) -> World:
    return World(tmp_path)


def swap(amount: str, a: str = "1000", b: str = "1000") -> dict:
    return question("liquidity.constant_product", {"amount_in": amount, "reserve_in": a, "reserve_out": b})


def test_the_numbers_of_the_independent_reference_arrive_unchanged(w: World) -> None:
    rows = [json.loads(line) for line in (VECTORS / "risk-reference.v1.jsonl").read_text().splitlines()]
    swaps, runs = ([r for r in rows if r["kind"] == k] for k in ("swap", "run"))
    asked = [swap(r["input"]["x"], r["input"]["a"], r["input"]["b"]) for r in swaps]
    got = w.connect().calculate_all(asked, classification="public")
    assert [[c.result["amount_out"], c.result["slippage_ppm"]] for c in got] == [[r["want"][0], r["want"][2]] for r in swaps]
    issuers = [{k: v for k, v in r["input"].items() if k != "demand"} for r in runs]
    asked = [question("stress.redemption_run", {"issuer": i, "demand": r["input"]["demand"]}, numeraire="SYNTH-USD") for i, r in zip(issuers, runs, strict=True)]
    got = w.connect().calculate_all(asked, classification="public")
    assert [[c.result[k] for k in ("paid", "sale_loss", "backing_of_the_rest")] for c in got] == [r["want"] for r in runs]
    assert len(swaps) == len(runs) == 60


def test_exact_values_go_in_and_come_back_as_text(w: World) -> None:
    levels = [{"price": Decimal("99.50"), "size": Fraction(1, 3)}, {"price": Decimal("1E+2"), "size": Decimal(1)}]
    asked = question("liquidity.depth", {"levels": levels, "quantity": Fraction(4, 3), "reference": Decimal(100), "limit": Decimal(1)}, numeraire="SYNTH-USD")
    c = w.connect().calculate(asked, classification="public")
    # 1 at 100 and a third at 99.5
    assert (c.ok, Fraction(c.result["proceeds"])) == (True, 100 + Fraction(199, 6))
    assert (c.receipt["numeraire"], c.receipt["method"]["units"]) == ("SYNTH-USD", "the stated unit of account")


def test_a_refusal_an_abstention_and_a_number_stay_three_things(w: World) -> None:
    old = SEEN.__class__(**{**SEEN.__dict__, "observed_at": "2025-01-01T00:00:00Z"})
    altered = {**swap("100"), "input_digest": "0" * 64}
    asked = [swap("100"), question("liquidity.guess", {}), {**swap("100"), "evidence": [old.to_json()]}, altered]
    a, b, c, d = w.connect().calculate_all(asked, classification="public")
    assert (a.state, a.result["amount_out"], a.is_scenario) == ("calculated", "90", False)
    assert (b.kind, b.code) == ("usage", "method_unknown")
    assert (c.state, c.reason, c.result) == ("abstained", "evidence_stale", None)
    assert d.code == "input_digest_mismatch"
    with pytest.raises(DsiError, match="method_unknown"):
        w.connect().calculate(asked[1], classification="public")


def test_the_same_question_gives_the_same_receipt(w: World) -> None:
    first, second = (w.connect().calculate(swap("101"), classification="public") for _ in range(2))
    assert first == second
    assert w.connect().repeat(swap("101"), first.receipt, classification="public") == "same"
    forged = {**first.receipt, "result_digest": "0" * 64}
    assert w.connect().repeat(swap("101"), forged, classification="public") == "different"


def test_two_collateral_legs_keep_exact_price_and_replay_context(w: World) -> None:
    legs = [
        {"units": "1500000", "decimals": 6, "threshold_bps": 8000, "price": Decimal("0.000001")},
        {"units": "2000000000000000000", "decimals": 18, "threshold_bps": 7500, "price": Decimal("4")},
    ]
    method = "exposure.liquidation_price"
    asked = question(method, {"legs": legs, "debt_value": "9"}, numeraire="SYNTH-USD")
    covered = question(method, {"legs": legs, "debt_value": "6"}, numeraire="SYNTH-USD")
    missing = question(method, {"legs": [legs[0], {**legs[1], "price": None}], "debt_value": "9"}, numeraire="SYNTH-USD")
    tools = w.connect()
    quoted, no_quote, withheld = tools.calculate_all([asked, covered, missing], classification="public")

    # The second leg covers 6 of 9. The first leg contributes 1.2 per whole-token price unit.
    # A current price of 0.000001 is already below the break-even price of 2.5.
    assert quoted.ok and quoted.result["outcome"] == "price"
    assert Fraction(quoted.result["price"]) == Fraction(5, 2)
    assert Fraction(quoted.result["fall"]) == -2_499_999
    assert no_quote.result == {"outcome": "others_cover_the_debt", "price": None, "fall": None}
    assert (withheld.state, withheld.reason, withheld.result) == ("abstained", "missing_price", None)

    assert tools.repeat(asked, quoted.receipt, classification="public") == "same"
    historical = {**quoted.receipt, "tool": {**quoted.receipt["tool"], "digest": "e" * 64}}
    assert tools.repeat(asked, historical, classification="public") == "same_result"
    assert tools.repeat(asked, {**historical, "numeraire": "OTHER-USD"}, classification="public") == "different"


def test_who_may_not_calculate_gets_nothing(w: World) -> None:
    def code(tools: object, classification: str = "public") -> str:
        with pytest.raises(DsiError) as e:
            tools.calculate(swap("100"), classification=classification)  # type: ignore[attr-defined]
        return e.value.code

    session = {**WHO, "session": w.token}
    for over, want in (({"session": "6" * 64}, "session_unknown"), ({"actor": "somebody"}, "session_mismatch"), ({"task_id": "task.other"}, "session_mismatch")):
        assert code(connect(w.file(sessions=[{**session, **over}]), role=WHO["role"])) == want
    assert code(w.connect(), "restricted") == "data_class_exceeds_clearance"
    assert w.token not in repr(w.connect())
    tools = w.connect()
    w.halt()
    assert code(tools) == "halted"


def test_a_program_that_was_changed_after_its_registration_is_refused(w: World) -> None:
    pin = json.loads(w.places["tools"].read_text())
    pin["domain-tools"]["digest"] = "0" * 64
    w.places["tools"].write_text(json.dumps(pin))
    with pytest.raises(DsiError, match="tool_mismatch"):
        w.connect().calculate(swap("100"), classification="public")
    w.places["tools"].write_text("{}")
    with pytest.raises(DsiError, match="tool_unpinned"):
        w.connect()


def test_a_deadline_ends_the_question(w: World) -> None:
    n = 60
    owes = [{"id": f"{i}-{j}", "from": f"n{i}", "to": f"n{j}", "amount": f"{1 + i * j % 7}/{3 + (i * 31 + j * 17) % 97}"} for i in range(n) for j in range(n) if i != j]
    slow = {"nodes": [f"n{i}" for i in range(n)], "assets": {f"n{i}": f"1/{101 + 2 * i}" for i in range(n)}, "owes": owes}
    with pytest.raises(DsiError) as e:
        w.connect(deadline_ms=250).calculate(question("stress.clearing", slow, numeraire="SYNTH-USD"), classification="public")
    assert (e.value.kind, e.value.code) == ("unavailable", "deadline_exceeded")


def test_the_catalogue_says_what_is_missing(w: World) -> None:
    c = w.connect().methods()
    assert {"lending.aave.accounts", "chain.replay", "stress.liquidation_cascade"} <= {m["id"] for m in c["methods"]}
    assert c["unsupported"] and all(n["admission"] for n in c["networks"])


def test_the_private_file_has_one_form(w: World) -> None:
    session = {**WHO, "session": w.token}
    for over in ({"program": "dsi-domain-tools"}, {"state": None}, {"sessions": [{**session, "session": ""}]}, {"sessions": ["x"]}, {"more": 1}):
        with pytest.raises(DsiError, match="bad_authority_file"):
            connect(w.file(**over), role=WHO["role"])
    with pytest.raises(DsiError, match="authority_file_not_private"):
        connect(w.file(mode=0o644), role=WHO["role"])
    with pytest.raises(DsiError, match="session_missing_for_role"):
        connect(w.file(), role="defi-researcher")


def test_chain_checkpoint_cites_dated_evidence_across_the_native_boundary(w: World) -> None:
    chain = "eip155:1"
    input = {
        "start": {"position": 100, "hash": "root", "total_work": None}, "checkpoint": None, "max_rewind": 8,
        "messages": [
            {"network": chain, "op": "header", "position": 101, "hash": "one", "parent": "root", "observed_at": SEEN.observed_at},
            {"network": chain, "op": "logs", "block_hash": "one", "total": 1, "observed_at": SEEN.observed_at,
             "items": [{"ordinal": 0, "account": "synthetic", "delta": "5"}]},
            {"network": chain, "op": "head", "hash": "one"},
        ],
        "through": "head", "return_checkpoint": True,
    }
    tools = w.connect()
    whole = tools.calculate(question("chain.replay", input, chain_id=chain), classification="public")
    checkpoint = whole.result["checkpoint"]
    resume = {**input, "messages": [], "start": None, "max_rewind": None, "checkpoint": checkpoint}
    with pytest.raises(DsiError, match="checkpoint_evidence_required"):
        tools.calculate(question("chain.replay", resume, chain_id=chain), classification="public")

    citation = replace(SEEN, digest=checkpoint["digest"], position=None, block_hash=None, finality=None)
    answer = tools.calculate(question("chain.replay", resume, chain_id=chain, evidence=[citation]), classification="public")
    assert answer.result == whole.result
    assert answer.receipt["evidence"] == [citation.to_json()]
    future = replace(citation, known_at="2026-01-01T00:00:01Z")
    with pytest.raises(DsiError, match="evidence_after_as_of"):
        tools.calculate(question("chain.replay", resume, chain_id=chain, evidence=[future]), classification="public")
