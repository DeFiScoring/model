from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso, utc_ms
from dsi_intelligence.specialists.quant_lab import experiment
from dsi_intelligence.specialists.quant_lab.comparison import Loss, by_observation, entity_clusters, observation, paired_gain
from dsi_intelligence.specialists.quant_lab.features import Example
from dsi_intelligence.specialists.quant_lab.models import Logistic, PriorRate, Ridge
from dsi_intelligence.specialists.quant_lab.synthetic import DAY, START, dataset


def examples():
    return [Example(f"entity-{i}", t, f"{i}/{t}", {}, "A", t + 1, (), t) for t in (10, 20, 30) for i in range(10)]


def test_loss_pairing_is_order_invariant_and_keeps_abstentions():
    expected = {observation(10, e, 3): e for e in examples()}
    control = [Loss(key, 1 + i / 100, i % 3 == 0) for i, key in enumerate(expected)]
    candidate = [Loss(row.observation, row.value - 0.1, i % 5 == 0) for i, row in enumerate(control)]
    groups = entity_clusters(expected)
    kwargs = {"clusters": groups, "seed": "pairing"}
    a = paired_gain(by_observation(control, expected), by_observation(candidate, expected), **kwargs)
    b = paired_gain(by_observation(control[::-1], expected), by_observation(candidate[8:] + candidate[:8], expected), **kwargs)
    assert a == b
    assert (a["observations"], a["groups"], a["effective_clusters"]) == (30, 10, 10)
    assert (a["candidate_abstentions"], a["control_abstentions"], a["both_abstained"]) == (6, 10, 2)
    assert a["mean"] == pytest.approx(0.1)


def test_missing_duplicate_and_substituted_loss_identities_are_refused():
    expected = {observation(10, e, 3): e for e in examples()}
    rows = [Loss(key, 1.0, False) for key in expected]
    with pytest.raises(DsiError, match="duplicate_loss_observation"):
        by_observation([*rows, rows[0]], expected)
    with pytest.raises(DsiError, match="mismatched_loss_observations"):
        by_observation(rows[:-1], expected)
    key = rows[0].observation
    for changed in (replace(key, fold=11), replace(key, entity="other"), replace(key, at=11),
                    replace(key, horizon_seconds=4), replace(key, example_id="substituted")):
        with pytest.raises(DsiError, match="mismatched_loss_observations"):
            by_observation([replace(rows[0], observation=changed), *rows[1:]], expected)


def test_shared_source_links_transitively_join_whole_entities_and_withhold_claim():
    horizon = 3
    rows = [replace(e, lineage=("shared-a", "shared-b") if e.entity == "entity-1" else ("shared-a",) if e.entity == "entity-0" else ("shared-b",))
            if e.entity in {"entity-0", "entity-1", "entity-2"} else e for e in examples()]
    expected = {observation(10, e, horizon): e for e in rows}
    groups = entity_clusters(expected)
    assert groups["entity-0"] == groups["entity-1"] == groups["entity-2"]
    assert groups["entity-3"] != groups["entity-0"]
    few = {k: Loss(k, 1.0, False) for k in expected if k.entity in {"entity-0", "entity-1", "entity-2"}}
    result = paired_gain(few, {k: replace(v, value=0.25) for k, v in few.items()}, groups, seed="dependent")
    assert (result["status"], result["groups"], result["mean"], result["low"], result["high"]) == ("insufficient_evidence", 1, 0.75, None, None)


def test_outer_label_availability_cannot_change_first_predictions_or_alarm_calibration(reidentify_rows, monkeypatch):
    monkeypatch.setattr(experiment, "classifiers", lambda: [PriorRate(), Logistic(steps=8)])
    data = dataset("failure-class")
    times, horizon = data["times"], data["manifest"]["label"]["horizon_seconds"] * 1000
    size = len(times) // 5
    start, boundary = times[size], times[2 * size]
    delayed = deepcopy(data)
    for row in delayed["rows"]:
        event = utc_ms(row["event_at"])
        if row["entity"] == "entity-0" and "state" in row["values"] and start < event < boundary:
            row["known_at"] = row["fetched_at"] = iso(boundary + DAY)
    unseen = deepcopy(delayed)
    for row in unseen["rows"]:
        if row["known_at"] == iso(boundary + DAY) and row["entity"] == "entity-0" and "state" in row["values"]:
            row["known_at"] = row["fetched_at"] = iso(unseen["until"] + DAY)
            row["group"] = "late-reclassified-lineage"
    unseen["cohort"]["gaps"].append({
        "entity": "entity-0", "scope": data["cohort"]["members"][0]["scope"], "from": iso(start - horizon), "to": iso(boundary),
        "known_at": iso(boundary + DAY), "reason": "late_reporting",
    })
    reidentify_rows(delayed["rows"])
    reidentify_rows(unseen["rows"])
    first, second = experiment.run_experiment(delayed), experiment.run_experiment(unseen)
    assert first["baseline_registration"] == second["baseline_registration"]
    assert first["split"]["folds"][0]["training_digest"] == second["split"]["folds"][0]["training_digest"]
    for model in ("prior-rate", "logistic"):
        a, b = first["models"][model], second["models"][model]
        assert a["prediction_digests"][0] == b["prediction_digests"][0]
        assert a["thresholds"][0] == b["thresholds"][0]
        assert a["brier"] != b["brier"]
    assert first["split"]["folds"][0]["test"] > second["split"]["folds"][0]["test"]


def test_late_correction_does_not_change_frozen_ridge_fit_or_inner_calibration(reidentify_rows, monkeypatch):
    data = dataset("scenario-forecast")
    data["embargo_ms"] = DAY
    seen = []
    fit = Ridge.fit

    def capture(self, train):
        fit(self, train)
        seen.append((tuple(self._w), deepcopy(self._scale._of)))

    monkeypatch.setattr(Ridge, "fit", capture)
    result = experiment.run_experiment(data)
    original = seen[:2]
    assert len(original) == 2
    seen.clear()
    changed = deepcopy(data)
    row = next(r for r in data["rows"] if r["entity"] == "entity-0" and r["event_at"] == iso(START + 18 * DAY) and "x" in r["values"])
    late = result["split"]["folds"][1]["test_starts_at_ms"] + DAY
    changed["rows"].append({**row, "id": "synthetic.late-correction", "correction_of": row["id"],
                            "known_at": iso(late), "fetched_at": iso(late), "values": {**row["values"], "x": "45"}, "group": "late-group"})
    # An unlisted entity disclosed after the entire review is outside its evidence cutoff.
    changed["rows"].append({**row, "id": "synthetic.future-entity", "entity": "entity-unlisted",
                            "known_at": iso(data["until"] + DAY), "fetched_at": iso(data["until"] + DAY)})
    reidentify_rows(changed["rows"])
    amended = experiment.run_experiment(changed)
    assert seen[:2] == original
    assert result["baseline_registration"] == amended["baseline_registration"]
    assert result["split"]["folds"][0]["training_digest"] == amended["split"]["folds"][0]["training_digest"]
    assert result["models"]["ridge"]["prediction_digests"][0] == amended["models"]["ridge"]["prediction_digests"][0]
    assert result["split"]["folds"][2]["training_digest"] != amended["split"]["folds"][2]["training_digest"]
