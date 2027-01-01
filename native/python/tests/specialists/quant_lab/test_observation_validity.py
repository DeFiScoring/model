"""Small independent witnesses for scoped, complete and numerically safe lab examples."""

from __future__ import annotations

import pytest

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.datasets.facts import observation_id
from dsi_intelligence.specialists.quant_lab.features import build, number_of
from dsi_intelligence.specialists.quant_lab.synthetic import DAY, START

SOURCE = "a" * 64
MANIFEST = {
    "schema": "dsi.feature-manifest.v2", "id": "test.synthetic", "version": "1", "purpose": "research",
    "synthetic": True, "rights": "synthetic", "source_digests": [SOURCE],
    "features": [{"name": "x_last", "value": "x", "transform": "last", "unit": "synthetic_index", "window_seconds": 172800, "max_age_seconds": 86400}],
    "label": {"value": "state", "kind": "class", "horizon_seconds": 259200, "classes": ["normal", "stress"], "unit": "category",
              "coverage": {"mode": "any_event", "cadence_seconds": 86400, "endpoint_tolerance_seconds": None, "max_delay_seconds": 86400}},
}


def row(day, *, network="net.a", version="v1", x="10", state="normal", late=0, correction=None):
    seen = iso(START + day * DAY)
    known = iso(START + (day + late) * DAY)
    result = {
        "schema": "dsi.observation.v1", "entity": "pool", "event_at": seen, "known_at": known,
        "fetched_at": known, "values": {"x": x, "state": state, "outcome_status": "confirmed"}, "missing": {}, "source_id": "src_" + "a" * 32,
        "source_digest": SOURCE, "correction_of": correction, "group": None,
        "scope": {"network": network, "protocol": "p", "deployment": "0x1234", "version": version, "market": "usd"},
    }
    return {**result, "id": observation_id(result)}


def examples(rows, *, manifest=MANIFEST, cutoff=3, decisions=False):
    return build(manifest, rows, [START], until=START + cutoff * DAY, decisions_only=decisions)


def test_same_address_on_another_network_is_not_a_label():
    first = row(0)
    unrelated = row(1, network="net.b", x="90", state="stress")
    assert examples([first, unrelated])[0] == []
    event = row(1, x="11", state="stress")
    [result], _ = examples([first, event])
    assert result.x == {"x_last": 10}
    assert result.y == "stress"
    assert result.used == (digest(first),)


def test_sparse_followup_cannot_prove_normal():
    first, second = row(0), row(1)
    assert examples([first, second])[0] == []
    [negative], _ = examples([first, second, row(2), row(3)])
    assert negative.y == "normal"
    [positive], _ = examples([first, second, row(2, state="stress")])
    assert positive.y == "stress"


def test_three_occupied_slots_cannot_hide_a_nearly_two_day_observation_gap():
    # There is a row in each daily slot, with a 46-hour hole between the first two.
    skewed = [row(0), row(1 / 24), row(2 - 1 / 24), row(3 - 1 / 24)]
    observed, audit = examples(skewed)
    assert observed == []
    assert audit["by_network_and_time"] == [
        {"network": "net.a", "at": iso(START), "status": "censored", "reason": "incomplete_horizon", "count": 1},
    ]


def test_feature_lineage_includes_the_earlier_observation_used_in_the_window():
    from dataclasses import replace

    from dsi_intelligence.specialists.quant_lab.splits import walk_forward

    manifest = {**MANIFEST, "features": [{**MANIFEST["features"][0], "transform": "mean"}]}
    earlier = {**row(-1), "group": "shared-original"}
    earlier["id"] = observation_id(earlier)
    seen, _ = examples([earlier, row(0), row(1, state="stress")], manifest=manifest)
    [original] = seen
    timeline = [replace(original, at=i, label_known=i, lineage=(f"independent-{i}",)) for i in range(12)]
    timeline[0] = replace(timeline[0], lineage=("shared-original",))
    timeline[4] = replace(original, at=4, label_known=4, subject="independent-market")
    [first, _] = walk_forward(timeline, folds=2, min_train=1)
    assert original.used == tuple(sorted((digest(earlier), digest(row(0)))))
    assert first.dropped["test_source_overlap"] == 1
    assert [example.at for example in first.predictions] == [5, 6, 7]


def test_binding_an_outcome_refuses_different_inputs_for_the_same_decision():
    from dataclasses import replace

    from dsi_intelligence.specialists.quant_lab.splits import Fold, scoreable_folds

    [outcome], _ = examples([row(0), row(1, state="stress")])
    decision = replace(outcome, y=None, used=("f" * 64,))
    with pytest.raises(DsiError, match="outcome_decision_inputs_mismatch"):
        scoreable_folds([Fold([], [], START, {}, predictions=[decision])], [outcome])


def test_scoped_gaps_require_explicit_disclosure_time():
    from dsi_intelligence.specialists.quant_lab.cohort import read_cohort
    from dsi_intelligence.specialists.quant_lab.synthetic import dataset

    cohort = dataset("liquidity-stress")["cohort"]
    member = cohort["members"][0]
    gap = {"entity": member["entity"], "scope": member["scope"], "from": iso(START), "to": iso(START + DAY), "reason": "outage"}
    with pytest.raises(DsiError, match="bad_cohort_gap"):
        read_cohort({**cohort, "gaps": [gap]}, require_scoped=True)
    fixed = read_cohort({**cohort, "gaps": [{**gap, "known_at": iso(START + 4 * DAY)}]}, require_scoped=True)
    who = next(who for who, name in fixed.names.items() if name == member["entity"])
    assert fixed.coverage_gap(who, START, START + 3 * DAY, 3 * DAY) is None
    assert fixed.coverage_gap(who, START, START + 4 * DAY, 3 * DAY) == "outage"


def test_a_declared_market_with_no_rows_counts_as_unknown_during_a_disclosed_outage():
    from dsi_intelligence.specialists.quant_lab.features import observation_scope

    market = row(0)
    excluded = {}
    scoped = (market["entity"], observation_scope(market["entity"], market["scope"]))
    results, audit = build(MANIFEST, [], [START], until=START + 3 * DAY,
                           eligible=lambda *_: True, declared=[scoped], exclusions=excluded, coverage_gap=lambda *_: "outage")
    assert results == []
    assert list(excluded.values()) == ["unknown"]
    assert audit["label_missing"] == 1
    assert audit["by_network_and_time"] == [
        {"network": "net.a", "at": iso(START), "status": "unknown", "reason": "outage", "count": 1},
    ]


@pytest.mark.parametrize(("transform", "before", "now", "expected"), [
    ("change", "1", "1.0000000000000001", 1e-16),
    ("mean", "-1", "1.0000000000000001", 5e-17),
    ("mean", "1e100", "1e100", 1e100),
    ("change", "-1e100", "1e100", 2e100),
])
def test_decimal_window_derivation_preserves_small_residuals_and_large_finite_values(transform, before, now, expected):
    manifest = {**MANIFEST, "features": [{**MANIFEST["features"][0], "transform": transform}]}
    [result], _ = examples([row(-1, x=before), row(0, x=now), row(1, state="stress")], manifest=manifest)
    assert result.x == {"x_last": expected}


@pytest.mark.parametrize("value", ["1e400", "1e-400"])
def test_decimal_estimates_refuse_destructive_conversion(value):
    with pytest.raises(DsiError):
        number_of(value)


def test_versions_and_networks_preserve_independent_sources_and_order():
    first = row(0)
    incident = row(1, state="stress")
    other = [row(0, version="v2", x="91"), row(1, version="v2", x="12", state="stress")]
    direct, _ = examples([first, incident])
    joined, audit = examples([*reversed(other), incident, first])
    same = next(e for e in joined if e.x["x_last"] == 10)
    switched = next(e for e in joined if e.x["x_last"] == 91)
    assert same == direct[0]
    assert same.identity != switched.identity
    assert same.label_sources == (digest(incident),)
    assert switched.label_sources == (digest(other[1]),)
    assert examples([first, incident, *other]) == (joined, audit)


def test_tampering_duplicates_missing_scope_and_cross_scope_correction_are_refused():
    original = row(0)
    cases = (
        ([original, original], "duplicate_observation"),
        ([{**original, "values": {**original["values"], "x": "999"}}], "observation_identity_mismatch"),
        ([row(0, network=None)], "observation_scope_missing"),
        ([row(0, version=None)], "observation_scope_ambiguous"),
        ([original, row(0, network="net.b", correction=original["id"], late=1)], "invalid_observation_correction"),
    )
    for tape, reason in cases:
        with pytest.raises(DsiError, match=reason):
            examples(tape)


def test_a_future_scope_has_no_earlier_decisions():
    baseline = [row(0), row(1), row(2), row(3)]
    before, _ = examples(baseline, decisions=True)
    after, _ = examples([*baseline, row(1, network="net.b")], decisions=True)
    assert before == after


def mark(original, status):
    revised = {**original, "values": {**original["values"], "outcome_status": status}}
    return {**revised, "id": observation_id(revised)}


@pytest.mark.parametrize("status", ["outage", "reorg", "unconfirmed", "competing"])
def test_scoped_gaps_and_competing_exits_inhibit_the_negative(status):
    tape = [row(0), row(1), mark(row(2), status), row(3)]
    observed, left = examples(tape)
    assert observed == []
    reason = "competing" if status == "competing" else "unknown"
    assert left["by_network_and_time"][0] == {
        "network": "net.a", "at": iso(START), "status": reason, "reason": status if reason == "unknown" else None, "count": 1,
    }
    # The confirmed event predates the exit and survives the gap.
    [valid], _ = examples([tape[0], row(1, state="stress"), *tape[2:]])
    assert valid.label_event == START + DAY


def test_endpoint_tolerance_and_visibility_are_inclusive_without_looking_past_end():
    manifest = {**MANIFEST, "label": {
        "value": "x", "kind": "number", "classes": None, "unit": "synthetic_index", "horizon_seconds": 259200,
        "coverage": {"mode": "endpoint", "cadence_seconds": None, "endpoint_tolerance_seconds": 0, "max_delay_seconds": 86400},
    }}
    endpoint = row(3, x="42", late=1)
    tape = [row(0), row(2, x="32"), endpoint, row(4, x="98")]
    assert examples(tape, manifest=manifest, cutoff=3)[0] == []
    [exact], _ = examples(tape, manifest=manifest, cutoff=4)
    assert (exact.y, exact.label_known, exact.label_event, exact.label_sources) == (42, START + 4 * DAY, START + 3 * DAY, (digest(endpoint),))


def test_a_confirmed_negative_can_be_restated_without_changing_the_decision():
    tape = [row(0), row(1), row(2), row(3)]
    correction = row(2, state="stress", late=2, correction=tape[2]["id"])
    [past], _ = examples([*tape, correction])
    [revised], _ = examples([correction, *tape], cutoff=4)
    assert (past.y, revised.y, revised.label_known) == ("normal", "stress", START + 4 * DAY)
    assert past.identity_at == revised.identity_at
    assert (past.used, past.x) == (revised.used, revised.x)
    assert revised.label_sources == (digest(correction),)


@pytest.mark.parametrize(("text", "reason"), [
    ("-1e400", "numeric_overflow"), ("1.8e308", "numeric_overflow"),
    ("-1e-400", "numeric_underflow"), ("1e-320", "numeric_precision_loss"),
    ("NaN", "value_not_a_number"), ("Infinity", "value_not_a_number"),
    ("1" * 10000, "value_not_a_number"), ("1e" + "0" * 10000, "value_not_a_number"),
])
def test_bad_numbers_are_refused_before_statistics(text, reason):
    with pytest.raises(DsiError, match=reason):
        number_of(text)


def test_conversion_validates_the_statistical_domain_before_fitting():
    assert (number_of("1e308"), number_of("-0.000"), number_of(None)) == (1e308, 0.0, None)
    with pytest.raises(DsiError, match="numeric_outside_lab_range"):
        examples([row(0, x="1e308"), row(1, state="stress")])
    [same], _ = examples([row(0, x="-1e100"), row(1, state="stress")])
    assert same.x["x_last"] == -1e100


def test_bounded_decimal_rounding_against_exact_rationals():
    import random
    from fractions import Fraction

    rng = random.Random(901)
    for _ in range(500):
        mantissa, exponent = rng.randrange(1, 10**30), rng.randrange(-315, 275)
        value = f"{mantissa}e{exponent}"
        exact = Fraction(mantissa) * Fraction(10) ** exponent
        assert abs(Fraction(number_of(value)) - exact) / exact <= Fraction(1, 10**15)


def test_temperature_can_correct_overconfidence_without_changing_class_order():
    from dsi_intelligence.specialists.quant_lab.experiment import _fit_temperature, _temperature

    confidence = {"normal": 0.9, "stress": 0.1}
    rows = [(confidence, "normal")] * 3 + [(confidence, "stress")]
    chosen = _fit_temperature(rows)
    adjusted = _temperature(confidence, chosen)
    assert chosen == 2
    assert adjusted == pytest.approx({"normal": 0.75, "stress": 0.25})


def test_delisting_applies_to_the_scoped_spell_even_when_that_market_returns():
    from dsi_intelligence.specialists.quant_lab.cohort import read_cohort

    own, other = row(0), row(0, network="net.b")

    def member(observation, *, start, end=None, known=None):
        return {
            "entity": observation["entity"], "scope": observation["scope"], "eligible_from": iso(START + start * DAY),
            "eligible_known_at": iso(START + start * DAY), "ended_at": None if end is None else iso(START + end * DAY),
            "ended_known_at": None if known is None else iso(START + known * DAY), "end_reason": None if end is None else "delisted",
        }

    c = read_cohort({"schema": "dsi.lab-cohort.v2", "members": [
        member(own, start=0, end=2, known=3), member(own, start=3), member(other, start=0),
    ], "gaps": []})
    tape = [own, other, row(1), row(3, state="stress"), row(1, network="net.b", state="stress")]
    found, left = build(MANIFEST, tape, [START], until=START + 3 * DAY, exit_at=lambda who, at, until: c.outcome_exit(who, at, until, 3 * DAY))
    assert len(c.at(START)) == len(c.at(START + 3 * DAY)) == 2
    assert len(found) == 1 and found[0].label_sources == (digest(tape[-1]),)
    assert [(entry["network"], entry["status"]) for entry in left["by_network_and_time"]] == [("net.a", "competing"), ("net.b", "event")]


def test_model_input_and_receipt_reject_nonfinite_estimates():
    from dsi_intelligence.specialists.quant_lab.features import Example
    from dsi_intelligence.specialists.quant_lab.metrics import rounded
    from dsi_intelligence.specialists.quant_lab.models import Scale

    sample = Example("test", 0, "test", {"x": float("inf")}, None, 0, (), 0)
    with pytest.raises(DsiError, match="nonfinite_lab_result"):
        Scale([sample])
    with pytest.raises(DsiError, match="nonfinite_lab_result"):
        rounded({"prediction": float("nan")})



@pytest.mark.parametrize(("schema", "method"), [
    ("dsi.lab-experiment.v2", "lab.experiment.summary"),
    ("dsi.lab-factor-result.v1", "lab.factor.summary"),
])
def test_pre_scope_result_is_not_a_current_tool_receipt(schema, method):
    from dsi_intelligence.specialists.quant_lab.tool import lab_tool

    historical = {"schema": schema}
    identity = digest(historical)
    receipt = lab_tool([{**historical, "digest": identity}])({"method": method, "inputs": {"experiment": identity}})
    assert receipt["status"] == "unknown"
    assert receipt["output"] is None
