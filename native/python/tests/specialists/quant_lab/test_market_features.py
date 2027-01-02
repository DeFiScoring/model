"""Exact synthetic checks for feature-only market tables."""

from copy import deepcopy

import pytest

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.datasets.facts import observation_id
from dsi_intelligence.specialists.quant_lab.market_features import feature_table, synthetic_market_data
from dsi_intelligence.specialists.quant_lab.synthetic import DAY, START
from tests.specialists.quant_lab.test_observation_validity import MANIFEST, examples, row


def test_two_different_values_at_one_scoped_instant_are_not_selected_by_id():
    with pytest.raises(DsiError, match="conflicting_feature_observations"):
        examples([row(0, x="10"), row(0, x="20")], decisions=True)


def test_same_instant_corroboration_is_not_a_change_observation():
    manifest = deepcopy(MANIFEST)
    manifest["features"][0]["transform"] = "change"
    [example], _ = examples([row(0, x="10"), row(0, x="10.0")], manifest=manifest, decisions=True)
    assert example.x == {"x_last": None}


def _entry(table, network, day):
    return next(r for r in table["rows"] if r["scope"]["network"] == network and r["decision_at"] == iso(START + day * DAY))


def test_feature_values_scope_lineage_and_missingness():
    data = synthetic_market_data()
    table = feature_table(**data)
    assert table["schema"] == "dsi.lab-feature-table.v1" and table["qualification"] == "unqualified"
    assert (table["reference_decisions"], table["current_decisions"], table["ended_by_last_decision"]) == (4, 2, 1)
    assert table["digest"] == digest({k: v for k, v in table.items() if k != "digest"})
    first_a = _entry(table, "synthetic.a", 0)
    first_b = _entry(table, "synthetic.b", 0)
    assert first_a["entity"] == first_b["entity"] and first_a["identity"] != first_b["identity"]
    assert {k: v["estimate"] for k, v in first_a["features"].items()} == {
        "available_liquidity": "110.0", "liquidity_change": None, "utilization": "0.4",
        "liquidation_pressure": "0.05", "concentration": "0.3", "oracle_deviation": "0.0",
    }
    observed = _entry(table, "synthetic.a", 1)["features"]["liquidity_change"]
    first, second = data["rows"][:2]
    assert observed == {"estimate": "-10.0", "gap": None, "observations": sorted([first["id"], second["id"]])}
    assert table["evidence"][first["id"]]["observation_digest"] == digest(first)
    assert first_b["features"]["oracle_deviation"]["gap"] == "missing_value"
    assert {"period": "reference", "network": "synthetic.b", "feature": "oracle_deviation", "reason": "missing_value", "count": 2} in table["missingness"]
    assert table["drift"]["oracle_deviation"]["gaps_before"] == 0.5
    assert table["drift"]["oracle_deviation"]["gaps_now"] == 0.0
    assert table == feature_table(**{**data, "rows": data["rows"][::-1], "times": data["times"][::-1]})


def test_evidence_known_later_changes_only_later_decisions():
    data = synthetic_market_data()
    before = feature_table(**data)
    prior = data["rows"][1]
    correction = {**prior, "known_at": iso(START + 2 * DAY), "fetched_at": iso(START + 3 * DAY),
                  "values": {**prior["values"], "available_liquidity_usd": "75"}, "correction_of": prior["id"]}
    correction["id"] = observation_id(correction)
    after = feature_table(**{**data, "rows": [*data["rows"], correction]})
    assert _entry(before, "synthetic.a", 1) == _entry(after, "synthetic.a", 1)
    changed = _entry(after, "synthetic.a", 2)["features"]["liquidity_change"]
    assert changed["estimate"] == "15.0"
    assert correction["id"] in changed["observations"]
    assert after["evidence"][correction["id"]]["known_at"] == iso(START + 2 * DAY)
    assert after["membership_digest"] == before["membership_digest"]


def test_unpublished_outcome_changes_neither_table_nor_membership():
    data = synthetic_market_data()
    newer = deepcopy(data)
    outcome = {**data["rows"][2], "known_at": iso(START + 4 * DAY), "fetched_at": iso(START + 4 * DAY),
               "values": {"market_event": "stress"}, "correction_of": None}
    outcome["id"] = observation_id(outcome)
    newer["rows"].append(outcome)
    assert feature_table(**data) == feature_table(**newer)


def test_stale_value_is_missing_with_a_trace_of_the_last_reading():
    data = synthetic_market_data()
    first = data["rows"][0]
    data["rows"] = [first]
    data["times"] = [START, START + 3 * DAY // 2]
    data["reference_end"] = START
    table = feature_table(**data)
    entry = next(r for r in table["rows"] if r["scope"]["network"] == "synthetic.a" and r["decision_at"] != iso(START))
    assert entry["features"]["available_liquidity"] == {"estimate": None, "gap": "stale", "observations": [first["id"]]}


def test_feature_table_refuses_a_real_manifest():
    data = synthetic_market_data()
    data["manifest"]["synthetic"] = False
    with pytest.raises(DsiError, match="real_data_run_not_authorized"):
        feature_table(**data)


@pytest.mark.parametrize(("field", "value", "code"), [
    ("rights", "internal_only", "feature_table_requires_synthetic_rights"),
    ("source_digests", ["e" * 64], "source_not_in_manifest"),
])
def test_feature_table_rejects_incompatible_research_provenance(field, value, code):
    data = synthetic_market_data()
    data["manifest"][field] = value
    with pytest.raises(DsiError, match=code):
        feature_table(**data)


def test_market_membership_requires_deployment_scope():
    data = synthetic_market_data()
    data["cohort_data"]["members"][0]["scope"].update(deployment=None, market=None)
    with pytest.raises(DsiError, match="incomplete_market_scope"):
        feature_table(**data)


def test_declared_but_unobserved_market_stays_in_the_denominator():
    data = synthetic_market_data()
    data["rows"] = [r for r in data["rows"] if r["scope"]["network"] == "synthetic.a"]
    table = feature_table(**data)
    absent = _entry(table, "synthetic.b", 1)
    assert all(v == {"estimate": None, "gap": "no_observation", "observations": []} for v in absent["features"].values())
    assert {"period": "reference", "network": "synthetic.b", "decisions": 2} in table["coverage"]
    assert table["ended_by_last_decision"] == 1


@pytest.mark.parametrize(("field", "code"), [
    ("known_at", "observation_known_before_it_happened"),
    ("fetched_at", "observation_fetched_before_known"),
])
def test_feature_table_rejects_impossible_source_times(field, code):
    data = synthetic_market_data()
    changed = data["rows"][0]
    changed[field] = iso(START - 1)
    changed["id"] = observation_id(changed)
    with pytest.raises(DsiError, match=code):
        feature_table(**data)
