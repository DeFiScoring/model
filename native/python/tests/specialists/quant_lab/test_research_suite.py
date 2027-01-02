"""Controls for the preregistered synthetic research portfolio."""

from copy import deepcopy

import pytest

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.specialists.quant_lab import research_suite
from dsi_intelligence.specialists.quant_lab.cohort import read_cohort
from dsi_intelligence.specialists.quant_lab.comparison import entity_clusters, observation
from dsi_intelligence.specialists.quant_lab.experiment import cohort_groups, experiment_details
from dsi_intelligence.specialists.quant_lab.features import Example
from dsi_intelligence.specialists.quant_lab.models import Ridge
from dsi_intelligence.specialists.quant_lab.synthetic import FAMILIES, dataset


def test_protocol_groups_and_shared_lineage_both_bind_the_uncertainty_cluster():
    one = Example("mainnet-mkt", 10, "a", {}, "normal", 11, (), 10, lineage=("public-feed",))
    two = Example("other-chain-market", 10, "b", {}, "normal", 11, (), 10)
    three = Example("shared-upstream", 10, "c", {}, "normal", 11, (), 10, lineage=("public-feed",))
    four = Example("independent", 10, "d", {}, "normal", 11, (), 10)
    expected = {observation(10, e, 3): e for e in (one, two, three, four)}
    protocols = {"mainnet-mkt": "protocol-a", "other-chain-market": "protocol-a", "shared-upstream": "protocol-b", "independent": "protocol-c"}
    clusters = entity_clusters(expected, protocol_groups=protocols)
    assert clusters[one.identity] == clusters[two.identity] == clusters[three.identity]
    assert clusters[four.identity] != clusters[one.identity]


def test_freeze_is_order_independent_and_cannot_be_substituted_after_testing(monkeypatch):
    def no_data(*args):
        raise AssertionError("freezing opened data")

    monkeypatch.setattr(research_suite, "dataset", no_data)
    plan = research_suite.freeze(["z", "a"])
    assert plan == research_suite.freeze(["a", "z"])
    assert set(plan["families"]) == set(FAMILIES)
    assert all(c["primary_control"] == "last-observation" for c in plan["families"].values())
    with pytest.raises(DsiError, match="lab_research_plan_digest_mismatch"):
        research_suite.run(plan, "0" * 64)
    changed = deepcopy(plan)
    changed["families"]["liquidity-stress"]["primary_control"] = "prior-rate"
    changed["digest"] = digest({k: v for k, v in changed.items() if k != "digest"})
    with pytest.raises(DsiError, match="lab_research_plan_changed"):
        research_suite.run(changed, changed["digest"])


def test_same_protocol_on_two_chains_is_excluded_from_all_fits(reidentify_rows, monkeypatch):
    data = dataset("scenario-forecast")
    selected = {"entity-0": "eip155:1", "entity-1": "eip155:10"}
    for record in [*data["rows"], *data["cohort"]["members"]]:
        if (chain := selected.get(record["entity"])) is not None:
            record["scope"].update(network=chain, protocol="fixture-shared", deployment="fixture", version="v1")
    reidentify_rows(data["rows"])
    groups = cohort_groups(read_cohort(data["cohort"], require_scoped=True))
    held = frozenset({"protocol:fixture-shared"})
    fit = Ridge.fit
    fits = []

    def check(self, train):
        fit(self, train)
        population = {groups[e.identity] for e in train}
        assert population.isdisjoint(held)
        fits.append(population)

    monkeypatch.setattr(Ridge, "fit", check)
    baseline = experiment_details(data, held_out_groups=held)
    assert fits and all({e.entity for e in part.predictions} == set(selected) for part in baseline.parts)
    assert all({groups[e.identity] for e in part.train}.isdisjoint(held) for part in baseline.parts)
    assert len({key.entity for key in baseline.observations}) == 2
    assert all(f.dropped["label_not_known"] >= 0 for f in baseline.parts)
    assert all(f.dropped["training_group_held_out"] > 0 for f in baseline.parts)

    amended = deepcopy(data)
    outcome = next(e for e in baseline.observations.values() if e.label_event is not None)
    old = next(r for r in amended["rows"] if r["entity"] == outcome.entity and r["event_at"] == iso(outcome.label_event) and "x" in r["values"])
    correction = {**old, "id": "test.pending-id", "correction_of": old["id"], "known_at": iso(amended["until"]), "fetched_at": iso(amended["until"]),
                  "values": {**old["values"], "x": "42"}}
    amended["rows"].append(correction)
    reidentify_rows(amended["rows"])
    later = experiment_details(amended, held_out_groups=held)
    assert [f.training_digest for f in baseline.parts] == [f.training_digest for f in later.parts]
    assert baseline.report["models"]["ridge"]["prediction_digests"] == later.report["models"]["ridge"]["prediction_digests"]
    assert baseline.report["split"] != later.report["split"]


def test_holdout_selects_whole_groups_from_metadata_in_stable_order():
    groups = {"market-a": "protocol-a", "market-b": "protocol-a", "market-c": "protocol-b", "market-d": "protocol-c", "market-e": "protocol-d"}
    hold = research_suite._holdout("liquidity-stress", "a", groups)
    assert len(hold) == 1
    assert hold == research_suite._holdout("liquidity-stress", "a", dict(reversed(list(groups.items()))))
