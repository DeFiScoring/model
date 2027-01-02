"""Public synthetic explanation controls. The scripted replies are authored tests."""

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest
from domain_tools.world import World, needs_programs
from specialists.profiles.test_profiles import GUARD, altered, go, health, mechanism, one, said
from specialists.profiles.test_rust import asks, feed, ltv, real
from specialists.profiles.test_rust import go as rust_go

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.profiles.demo import Passages, run_demo
from dsi_intelligence.specialists.profiles.explanation import explain
from dsi_intelligence.specialists.profiles.tools import domain_request

AUDIENCES = ("beginner", "professional", "institutional")


def pin(packet):
    return packet["receipt"]["subject"]["digest"]


def debt_packet(amount="6000", *, as_of="2026-03-01T00:00:00.000Z"):
    def changed(receipt):
        receipt["output"]["debt_value"] = amount
        receipt["output_digest"] = digest(receipt["output"])

    claims = [
        said("computed_figure", f"The computed debt value was {amount} USD.", f"debt_value: {amount} USD"),
        said("computed_figure", "The computed debt value was 9000 USD.", "collateral_value: 9000 USD"),
    ]
    return go(health(as_of=as_of), tools=altered(changed), say=claims)


def views(packet):
    return [explain(packet, current_digest=pin(packet), audience=group) for group in AUDIENCES]


def test_all_audiences_get_the_same_claims_units_and_limits():
    packet = debt_packet()
    assert len(packet["answer"]["rejected_claims"]) == 1
    levels = views(packet)
    assert len({v["text"] for v in levels}) == 3
    for level in levels:
        assert level["claims"] == packet["claims"]
        assert level["uncertainty"] == packet["uncertainty"]
        assert level["withheld"] == 1
        assert level["packet_digest"] == pin(packet)
        assert level["escalation"] == packet["escalation"]
        assert packet["task"]["as_of"] in level["text"]
        assert "6000 USD" in level["text"] and "9000 USD" not in level["text"]
        assert "synthetic" in level["text"].lower()
        assert level["claims"][0]["calculation"]["field"] == "debt_value"
    assert "debt_value: 6000 USD" in levels[1]["text"]
    assert packet["claims"][0]["calculation"]["receipt_digest"] in levels[2]["text"]


def test_every_synthetic_profile_keeps_its_marks_in_the_presented_view():
    samples = asyncio.run(run_demo())
    assert len(samples) == 10
    marks = set()
    for sample in samples:
        packet = sample["result"]
        for view in views(packet):
            assert view["claims"] == packet["claims"]
            assert view["status"] == packet["status"]
            marks.update(c["mark"] for c in view["claims"])
    assert marks == {"observed", "calculated", "simulated", "estimated"}


def test_a_correction_replaces_the_explanation_only_with_its_current_binding():
    old, corrected = debt_packet(), debt_packet("6100")
    assert old["task_digest"] == corrected["task_digest"]
    assert pin(old) != pin(corrected)
    for audience in AUDIENCES:
        with pytest.raises(DsiError, match="explanation_packet_not_current"):
            explain(old, current_digest=pin(corrected), audience=audience)
        view = explain(corrected, current_digest=pin(corrected), audience=audience)
        assert "6100 USD" in view["text"] and "6000 USD" not in view["text"]
        assert view["claims"][0]["calculation"]["output_digest"] == corrected["tool_receipts"][0]["output_digest"]


def test_a_review_view_does_not_hide_contested_sources():
    p = Passages()
    cited = one(p, "review", GUARD, conflicts=["other"])
    other = one(p, "other", "On eip155:1 the guardian of Heron v2 cannot pause new loans.", conflicts=["review"])
    disagreement = said("disagreement", "On eip155:1 the guardian of Heron v2 pauses new loans, and sources disagree.", GUARD, other["item"]["text"])
    packet = go(mechanism(), [cited, other], port=p, say=[disagreement])
    (claim,) = packet["claims"]
    assert claim["contested"] and claim["support"] == "needs_review"
    for view in views(packet):
        assert view["claims"] == [claim]
        assert "sources disagree" in view["text"] and "needs review" in view["text"]
        assert view["escalation"]["needed"]


def test_no_source_abstention_stays_visible_at_every_level():
    packet = go(mechanism())
    for view in views(packet):
        assert view["claims"] == []
        assert view["status"] == "abstained"
        assert view["reason"] in view["text"]
        assert view["escalation"]["needed"]


def test_a_changed_packet_and_an_invalid_audience_are_refused():
    original = debt_packet()
    tampered = deepcopy(original)
    tampered["claims"][0]["calculation"]["unit"] = "bps"
    with pytest.raises(DsiError, match="explanation_packet_altered"):
        explain(tampered, current_digest=pin(original), audience="beginner")
    tampered["receipt"]["subject"]["digest"] = digest({k: v for k, v in tampered.items() if k != "receipt"})
    with pytest.raises(DsiError, match="explanation_packet_not_current"):
        explain(tampered, current_digest=pin(original), audience="beginner")
    with pytest.raises(DsiError, match="explanation_audience_unknown"):
        explain(original, current_digest=pin(original), audience="administrator")
    with pytest.raises(DsiError, match="explanation_current_digest_required"):
        explain(original, current_digest="", audience="beginner")


@needs_programs
def test_the_installed_receipt_survives_every_audience_view(tmp_path: Path):
    # With one unit price for each leg, independently expected debt/collateral = 6/9.
    unit = {"decimals": 0, "price": "1", "price_decimals": 0}
    t = ltv()
    t["tools"][0]["inputs"] = {"collateral": [{**unit, "units": "9"}], "debts": [{**unit, "units": "6"}]}
    valid = ("computed_figure", "The debt of 6 SYNTH-USD is less than the collateral of 9 SYNTH-USD.", "collateral: 9\ndebt: 6")
    swapped = ("computed_figure", "The debt of 9 SYNTH-USD is greater than the collateral of 6 SYNTH-USD.", "collateral: 9\ndebt: 6")
    packet = rust_go(t, real(World(tmp_path)), valid, swapped)
    for view in views(packet):
        (claim,) = view["claims"]
        assert claim["mark"] == "calculated"
        assert claim["text"] == valid[1]
        assert claim["calculation"]["comparison"] == {"relation": "less than", "field": "collateral", "value": "9"}
        assert claim["calculation"]["unit"] == "SYNTH-USD"
        assert claim["calculation"]["receipt_digest"] == digest(packet["tool_receipts"][0])
        assert swapped[1] not in view["text"]


@needs_programs
@pytest.mark.parametrize(
    ("case", "field", "value", "unit", "mark", "control", "mutation"),
    [
        (
            "liquidity",
            "amount_out",
            "90",
            "raw_token_units",
            "simulated",
            ("scenario_result", "In this scenario the pool gives 90.", "amount_out: 90"),
            ("scenario_result", "In this scenario the pool gives 91.", "amount_out: 90"),
        ),
        (
            "oracle",
            "age",
            "7200",
            "seconds",
            "calculated",
            ("computed_figure", "The price is stale, at an age of 7200 seconds.", "age: 7200"),
            ("computed_figure", "The answer is 250000000.", "answer: 250000000"),
        ),
    ],
)
def test_scripted_commentary_matches_the_exact_fields_of_a_deterministic_report(
    tmp_path: Path,
    case,
    field,
    value,
    unit,
    mark,
    control,
    mutation,
):
    if case == "liquidity":
        # With equally sized reserves the constant-product quote for this input rounds down to 90.
        inputs = {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"}
        task = asks("liquidity-liquidation", "depth-under-stress", "liquidity.constant_product", inputs, chain=None)
    else:
        task = asks("oracle-integrity", "feed-freshness", "oracle.reading", feed(7200), chain=None)
    world = World(tmp_path)
    tools = real(world)
    request = domain_request(task["tools"][0], task)
    receipt = tools(request)
    # Template arm reads the fixed native field directly. It never uses the model's words or citations.
    template_field = (field, str(receipt["output"][field]), unit, mark)
    assert template_field == (field, value, unit, mark)
    # Commentary arm goes through the normal specialist guards with the same task and tools.
    packet = rust_go(task, tools, control, mutation)
    assert packet["tool_receipts"] == [receipt]
    for view in views(packet):
        (claim,) = view["claims"]
        ref = claim["calculation"]
        assert (ref["field"], ref["value"], ref["unit"], claim["mark"]) == template_field
        assert mutation[1] not in view["text"] and view["withheld"] >= 1
        assert value + " " + unit in view["text"]
        if mark == "simulated":
            assert ref["scenario_digest"] == receipt["request_digest"]
        else:
            assert ref["status"] == "partial" and ref["reason"] == "price_stale"
