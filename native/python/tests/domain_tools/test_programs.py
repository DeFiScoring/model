"""The Python client against the real programs. Without them these tests are skipped, and a skipped test is not a pass."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from threading import Event, Timer

import pytest
from domain_tools.world import SEEN, WHO, World, needs_programs, question

from dsi_intelligence.core.canonical import canonical
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.domain_tools import Deployment
from dsi_intelligence.domain_tools.client import MAX_CALLS, connect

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
    asked = [
        question("stress.redemption_run", {"issuer": i, "demand": r["input"]["demand"]}, numeraire="SYNTH-USD") for i, r in zip(issuers, runs, strict=True)
    ]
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


def test_frozen_calculations_cross_the_installed_boundary(w: World) -> None:
    questions = [json.loads(line) for line in (VECTORS / "domain-calls.v1.jsonl").read_text().splitlines()]
    answers = [json.loads(line) for line in (VECTORS / "domain-answers.v1.jsonl").read_text().splitlines()]
    pairs = [(q, a) for q, a in zip(questions, answers, strict=True) if "receipt" in a]
    tools = w.connect()
    assert {q["method"] for q, _ in pairs} == {m["id"] for m in tools.methods()["methods"]}
    for offset in range(0, len(pairs), MAX_CALLS):
        batch = pairs[offset : offset + MAX_CALLS]
        actual = tools.calculate_all([q for q, _ in batch], classification="public")
        for result, (_, expected) in zip(actual, batch, strict=True):
            assert (result.state, result.reason, canonical(result.result)) == (expected["state"], expected["reason"], canonical(expected["result"]))
            assert canonical(result.receipt) == canonical(expected["receipt"] | {"tool": result.receipt["tool"]})


def test_a_deployment_bound_request_repeats_and_rejects_substitutions(w: World) -> None:
    client = w.connect()
    row = swap("100")
    deployment = Deployment(id="synthetic.pool", chain_id="eip155:1", position=100, block_hash="0xh100", evidence_digest=SEEN.digest)
    binding = client.binding_for(row["method"], row["method_version"], deployment=deployment)
    observed = replace(SEEN, deployment_id=deployment.id)
    asked = question(row["method"], row["input"], binding=binding, evidence=[observed])
    result = client.calculate(asked, classification="public")
    assert (result.result["amount_out"], result.receipt["binding"]) == ("90", binding.to_json())
    assert client.repeat(asked, result.receipt, classification="public") == "same"
    changed = [
        {**asked, "binding": {**asked["binding"], "units": "USD"}},
        {**asked, "binding": {**asked["binding"], "engine": {**asked["binding"]["engine"], "digest": "0" * 64}}},
        {**asked, "evidence": [observed.to_json() | {"block": {"position": 100, "hash": "different"}}]},
        {**asked, "evidence": [observed.to_json() | {"deployment_id": "another.pool"}]},
        {**asked, "evidence": [observed.to_json() | {"observed_at": "2025-01-01T00:00:00Z"}]},
    ]
    units, build, block, identity, stale = client.calculate_all(changed, classification="public")
    assert (units.code, build.code, block.code, identity.code) == (
        "tool_units_changed", "tool_mismatch", "deployment_evidence_mismatch", "deployment_evidence_mismatch",
    )
    assert (stale.state, stale.reason, stale.result) == ("abstained", "evidence_stale", None)


def test_a_bound_chain_calculation_uses_its_exact_block(w: World) -> None:
    questions = (json.loads(line) for line in (VECTORS / "domain-calls.v1.jsonl").read_text().splitlines())
    answers = (json.loads(line) for line in (VECTORS / "domain-answers.v1.jsonl").read_text().splitlines())
    q, want = next(
        (q, a)
        for q, a in zip(questions, answers, strict=True)
        if q["method"] == "chain.finality" and q["chain_id"] == "eip155:1" and "block" in q["input"] and a.get("state") == "calculated"
    )
    tools = w.connect()
    block = q["input"]["block"]
    deployment = Deployment(id="synthetic.chain-subject", chain_id=q["chain_id"], position=block["position"], block_hash=block["hash"], evidence_digest=SEEN.digest)
    bound = tools.binding_for(q["method"], q["method_version"], deployment=deployment)
    observation = replace(SEEN, position=deployment.position, block_hash=deployment.block_hash, deployment_id=deployment.id)
    asked = question(q["method"], q["input"], chain_id=deployment.chain_id, binding=bound, evidence=[observation])
    assert tools.calculate(asked, classification="public").result == want["result"]
    mismatched = question(q["method"], q["input"] | {"block": block | {"hash": "another"}}, chain_id=deployment.chain_id, binding=bound, evidence=[observation])
    with pytest.raises(DsiError, match="deployment_scope_mismatch"):
        tools.calculate(mismatched, classification="public")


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


def test_who_may_not_calculate_gets_nothing(w: World) -> None:
    def code(tools: object, classification: str = "public") -> str:
        with pytest.raises(DsiError) as e:
            tools.calculate(swap("100"), classification=classification)  # type: ignore[attr-defined]
        return e.value.code

    session = {**WHO, "session": w.token}
    for over, want in (
        ({"session": "6" * 64}, "session_unknown"),
        ({"actor": "somebody"}, "session_mismatch"),
        ({"task_id": "task.other"}, "session_mismatch"),
    ):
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
    # Startup itself is denied, even for the catalogue command that sends no session.
    with pytest.raises(DsiError, match="tool_mismatch"):
        w.connect().methods()
    w.places["tools"].write_text("{}")
    with pytest.raises(DsiError, match="tool_unpinned"):
        w.connect()


def test_a_substituted_program_is_not_started(w: World) -> None:
    marker = w.root / "started"
    substitute = w.root / "unregistered-program"
    substitute.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    substitute.chmod(0o700)
    client = connect(w.file(program=substitute), role=WHO["role"])
    with pytest.raises(DsiError, match="tool_mismatch"):
        client.calculate(swap("100"), classification="public")
    assert not marker.exists()


def clearing_question() -> dict:
    n = 60
    owes = [
        {"id": f"{i}-{j}", "from": f"n{i}", "to": f"n{j}", "amount": f"{1 + i * j % 7}/{3 + (i * 31 + j * 17) % 97}"}
        for i in range(n)
        for j in range(n)
        if i != j
    ]
    slow = {"nodes": [f"n{i}" for i in range(n)], "assets": {f"n{i}": f"1/{101 + 2 * i}" for i in range(n)}, "owes": owes}
    return question("stress.clearing", slow, numeraire="SYNTH-USD")


def test_a_deadline_ends_the_question(w: World) -> None:
    with pytest.raises(DsiError) as e:
        w.connect(deadline_ms=250).calculate(clearing_question(), classification="public")
    assert (e.value.kind, e.value.code) == ("unavailable", "deadline_exceeded")


def test_the_operator_can_cancel_a_calculation_and_make_another_request(w: World) -> None:
    client = w.connect()
    client.methods()
    asked = clearing_question()
    stop = Event()
    timer = Timer(0.35, stop.set)
    timer.start()
    try:
        with pytest.raises(DsiError, match="cancelled"):
            client.calculate(asked, classification="public", cancelled=stop.is_set)
    finally:
        timer.cancel()
        timer.join()
    assert client.calculate(swap("100"), classification="public").ok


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
