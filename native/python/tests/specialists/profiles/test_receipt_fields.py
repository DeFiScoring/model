"""A disclosed synthetic field swap through the full specialist entry point."""

from copy import deepcopy
from pathlib import Path

import pytest
from domain_tools.world import World, needs_programs
from specialists.profiles.test_profiles import altered, go, health, said, withheld
from specialists.profiles.test_rust import AS_OF, NOW, asks, ltv, real
from specialists.profiles.test_rust import go as rust_go

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.profiles.tools import check_receipt, domain_request


def test_a_number_belongs_to_its_receipt_field_not_to_the_receipt_as_a_whole():
    def amounts(r):
        output = {"debt_value": "6000", "collateral_value": "9000", "cash_balance": "6000", "fee_bps": "30"}
        r.update(output=output, output_digest=digest(output), units={
            "debt_value": "USD", "collateral_value": "USD", "cash_balance": "USD", "fee_bps": "bps",
        })

    valid = said("computed_figure", "The computed debt value was 6000 USD.", "debt_value: 6000 USD")
    swapped = said("computed_figure", "The computed debt value was 9000 USD.", "collateral_value: 9000 USD")
    result = go(health(), tools=altered(amounts), say=[valid, swapped])
    assert [c["text"] for c in result["claims"]] == [valid["text"]], withheld(result)


def test_two_quantities_with_the_same_digits_keep_distinct_units():
    def amounts(r):
        output = {"borrow_rate": "30", "fee_bps": "30", "asset_price": "30", "cash_balance": "30"}
        r.update(output=output, output_digest=digest(output), units={
            "borrow_rate": "%", "fee_bps": "bps", "asset_price": "USD/token", "cash_balance": "USD",
        })

    valid = said("computed_figure", "The fee bps is 30 bps.", "fee_bps: 30 bps")
    swapped = said("computed_figure", "The fee bps is 30%.", "borrow_rate: 30 %")
    wrong_kind = said("computed_figure", "The asset price is 30 USD.", "cash_balance: 30 USD")
    result = go(health(), tools=altered(amounts), say=[valid, swapped, wrong_kind])
    (claim,) = result["claims"]
    assert claim["text"] == valid["text"]
    assert claim["calculation"]["unit"] == "bps"
    assert len(result["answer"]["rejected_claims"]) == 2


def test_equal_scenario_values_do_not_identify_a_receipt():
    t = health()
    t["tools"][0]["inputs"] = {"case": "first"}
    t["tools"].append({**t["tools"][0], "inputs": {"case": "second"}})

    def scenario(request):
        def amend(r):
            r["basis"] = "scenario"
            r["notes"].append(f"assumption: {request['inputs']['case']} scenario")
        return altered(amend)(request)

    text = "In this scenario the debt value is 6000 USD."
    unique = go(t, tools=scenario, say=[said("computed_figure", text, "debt_value: 6000 USD")])
    (bound,) = unique["claims"]
    assert bound["calculation"]["scenario_digest"] == unique["tool_receipts"][0]["request_digest"]
    both = go(t, tools=scenario, say=[said("computed_figure", text, "debt_value: 6000 USD", "assumption: second scenario")])
    assert not both["claims"] and withheld(both) == ["calculation_field_ambiguous"]


def test_replay_preserves_warnings_and_request_identity():
    t = health()
    positive = said("computed_figure", "The computed debt value was 6000 USD.", "debt_value: 6000 USD")
    first, second = [go(t, say=[positive]) for _ in range(2)]
    assert first["receipt"]["subject"] == second["receipt"]["subject"]
    binding = first["claims"][0]["calculation"]
    receipt = first["tool_receipts"][0]
    assert binding["field"] == "debt_value" and binding["value"] == "6000"
    assert binding["subject"] == t["subject"] and binding["effective_at"] == t["as_of"]
    assert binding["chain_id"] == t["tools"][0]["chain_id"] and binding["request_digest"] == receipt["request_digest"]
    assert binding["warnings"] == receipt["notes"] and binding["receipt_digest"] == digest(receipt)
    assert first["answer"]["claims"][0]["calculation"] == binding


def test_a_receipt_for_one_deployment_cannot_be_relabelled_as_another():
    t = health()
    old = domain_request(t["tools"][0], t)
    receipt = go(t)["tool_receipts"][0]
    assert check_receipt(receipt, old) == receipt
    changed = {**t, "subject": {**t["subject"], "deployment": "synthetic-other"}}
    with pytest.raises(DsiError, match="tool_receipt_of_another_request"):
        check_receipt(receipt, domain_request(changed["tools"][0], changed))


@pytest.mark.parametrize("changed", ["1.25", "-1.2", "-125"])
def test_signed_exact_decimal_cannot_borrow_a_nearby_number(changed):
    def amounts(r):
        output = {"net_change": "-1.25", "positive_change": "1.25", "rounded_change": "-1.2", "raw_change": "-125"}
        r.update(output=output, output_digest=digest(output), units=dict.fromkeys(output, "USD"))

    valid = said("computed_figure", "The net change is -1.25 USD.", "net_change: -1.25 USD")
    aliases = {"1.25": "positive_change", "-1.2": "rounded_change", "-125": "raw_change"}
    swapped = said("computed_figure", f"The net change is {changed} USD.", f"{aliases[changed]}: {changed} USD")
    result = go(health(), tools=altered(amounts), say=[valid, swapped])
    assert [c["text"] for c in result["claims"]] == [valid["text"]]
    assert result["claims"][0]["calculation"]["value"] == "-1.25"


def test_an_incomplete_debt_receipt_cannot_settle_debt_even_with_a_caveat():
    result = go(health(), tools=altered(lambda r: r.update(status="partial", reason="price_stale")),
                say=[said("computed_figure", "The partial debt value was 6000 USD.", "debt_value: 6000 USD")])
    assert not result["claims"]
    assert "incomplete_figures" in result["uncertainty"] and "incomplete_figures" in result["escalation"]["reasons"]


@needs_programs
def test_real_rust_debt_collateral_comparison_preserves_both_fields(tmp_path: Path):
    unit = {"decimals": 0, "price": "1", "price_decimals": 0}
    t = ltv()
    t["tools"][0]["inputs"] = {"collateral": [{**unit, "units": "9"}], "debts": [{**unit, "units": "6"}]}
    quote = "collateral: 9\ndebt: 6"
    valid = said("computed_figure", "The debt of 6 SYNTH-USD is less than the collateral of 9 SYNTH-USD.", quote)
    swap = said("computed_figure", "The debt of 9 SYNTH-USD is greater than the collateral of 6 SYNTH-USD.", quote)
    result = rust_go(t, real(World(tmp_path)), *((c["type"], c["text"], c["quotes"][0]) for c in (valid, swap)))
    (claim,) = result["claims"]
    assert claim["text"] == valid["text"]
    assert claim["calculation"]["comparison"] == {"field": "collateral", "relation": "less than", "value": "9"}
    assert withheld(result) == ["source_shows_another_value"]
    (receipt,) = result["tool_receipts"]
    assert claim["calculation"]["rust_receipt_digest"] == digest(receipt["origin"])
    assert claim["calculation"]["observations"] == receipt["origin"]["evidence"]


@needs_programs
def test_the_wrapper_cannot_substitute_a_rust_value_unit_or_observation(tmp_path: Path):
    unit = {"decimals": 0, "price": "1", "price_decimals": 0}
    task = ltv()
    task["tools"][0]["inputs"] = {"collateral": [{**unit, "units": "9"}], "debts": [{**unit, "units": "6"}]}
    request = domain_request(task["tools"][0], task)
    receipt = real(World(tmp_path))(request)
    assert check_receipt(receipt, request) == receipt
    changed = []
    swapped = deepcopy(receipt)
    swapped["output"]["debt"], swapped["output"]["collateral"] = swapped["output"]["collateral"], swapped["output"]["debt"]
    swapped["output_digest"] = digest(swapped["output"])
    changed.append(swapped)
    changed.append({**receipt, "units": {"debt": "bps"}})
    changed.append({**receipt, "notes": []})
    replaced = deepcopy(receipt)
    replaced["origin"]["evidence"][0]["block"]["hash"] = "other"
    changed.append(replaced)
    for candidate in changed:
        with pytest.raises(DsiError, match="tool_receipt_origin_mismatch"):
            check_receipt(candidate, request)


@needs_programs
@pytest.mark.parametrize("answered", [True, False])
def test_loan_health_bounds_keep_the_position_and_the_discovery_gap(tmp_path: Path, answered: bool):
    def seen(value, updated_at=None):
        return {"value": {"block": 100, "value": str(value), "updated_at": updated_at}}

    position = {"id": "example-loan", "principal": seen(10**6), "borrow_index": seen(10**15), "base_price": seen(10**8, NOW), "base_scale": "1000000",
                "assets_listed": True, "assets": [{"id": "collateral", "balance": seen(2 * 10**18), "price": seen(10**8, NOW),
                                                  "scale": str(10**18), "liquidate_factor": str(75 * 10**16)}]}
    inputs = {"block": 100, "max_price_age_seconds": 3600, "comet": [position], "morpho": [], "searched": [{"place": "example", "answered": answered}]}
    task = asks("risk-explanation", "lending-portfolio", "exposure.positions", inputs)
    lead = "The" if answered else "In this incomplete portfolio, the"
    quote = "positions.0.current.health_at_least: 3/2"
    good = f"{lead} current health of example-loan is at least 3/2."
    other = f"{lead} current health of another-loan is at least 3/2."
    exact = f"{lead} current health of example-loan is 3/2."
    result = rust_go(task, real(World(tmp_path)), *(("computed_figure", text, quote) for text in (good, other, exact)))
    (claim,) = result["claims"]
    assert claim["text"] == good
    assert claim["calculation"]["position_id"] == "example-loan" and claim["calculation"]["unit"] == "ratio"
    assert claim["calculation"]["effective_at"] == AS_OF
    assert result["tool_receipts"][0]["status"] == ("ok" if answered else "partial")
    assert ("incomplete_figures" in result["uncertainty"]) is not answered
    assert len(result["answer"]["rejected_claims"]) == 2


def test_a_previous_unbound_answer_cannot_be_reviewed_as_a_bound_calculation():
    from copy import deepcopy

    from specialists.profiles.test_profiles import decision

    from dsi_intelligence.assistant.review import review_packet
    from dsi_intelligence.core.errors import DsiError
    from dsi_intelligence.specialists.profiles.demo import CTX
    from dsi_intelligence.specialists.profiles.run import review_specialist

    valid = said("computed_figure", "The computed debt value was 6000 USD.", "debt_value: 6000 USD")
    current = go(health(), say=[valid])
    packet = review_packet(current["answer"])
    legacy = deepcopy(current)
    for c in (legacy["claims"][0], legacy["answer"]["claims"][0]):
        c.pop("calculation")
    legacy["receipt"]["subject"]["digest"] = digest({k: v for k, v in legacy.items() if k != "receipt"})
    args = {"authenticate": lambda envelope, _: envelope, "identity_of": lambda name: name, "at": "2026-03-01T00:00:00.000Z", "ctx": CTX}
    with pytest.raises(DsiError, match="calculation_binding_required"):
        review_specialist(legacy, decision(legacy, "allow"), **args)
    assert packet["items"][0]["subject"] != review_packet(legacy["answer"])["items"][0]["subject"]
    reviewed = review_specialist(current, decision(current, "allow"), **args)
    assert reviewed["claims"][0]["support"] == "reviewed"
    assert reviewed["claims"][0]["calculation"] == packet["items"][0]["calculation"]
