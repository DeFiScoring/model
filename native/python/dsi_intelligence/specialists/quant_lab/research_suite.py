"""Preregistered, synthetic model-versus-control comparisons across the quant lab."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ...core.canonical import digest, loads, pretty, sha256
from ...core.errors import EXIT, DsiError, fail
from .cohort import read_cohort
from .comparison import Loss, Observation, by_observation, entity_clusters, paired_gain
from .experiment import FOLDS, LEVEL, MAX_GAPS, MIN_CONFIDENCE, MIN_TRAIN, ExperimentDetails, cohort_groups, experiment_details
from .metrics import rounded
from .models import STEPS
from .synthetic import DAY, FAMILIES, REGIME, START, dataset

Json = dict[str, Any]
PLAN = "dsi.lab-research-plan.v1"
REPORT = "dsi.lab-research-suite.v1"
DEFAULT_SEEDS = ("portfolio-1", "portfolio-2")
_MODULES = ("research_suite", "experiment", "cohort", "comparison", "features", "metrics", "models", "splits", "synthetic")
_SEED = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_CASE_GAPS = {"too_few_examples_to_train", "no_test_outcomes", "leakage_found"}


def freeze(seeds: Sequence[str] = DEFAULT_SEEDS) -> Json:
    """Register policies and implementation bytes without building or inspecting any observations."""
    if (not isinstance(seeds, list | tuple) or not 1 <= len(seeds) <= 8
            or not all(isinstance(s, str) and _SEED.fullmatch(s) for s in seeds) or len(set(seeds)) != len(seeds)):
        fail("usage", "invalid_lab_research_seeds")
    configs = {
        family: {"candidate": "ridge", "primary_control": "last-observation", "other_controls": ["training-mean"], "loss": "mean_absolute_error"}
        if family == "scenario-forecast" else
        {"candidate": "logistic", "primary_control": "last-observation", "other_controls": ["single-threshold", "prior-rate"], "loss": "brier"}
        for family in FAMILIES
    }
    body = {
        "schema": PLAN, "synthetic_only": True, "seeds": sorted(seeds), "families": configs,
        "calendar_folds": FOLDS, "min_train": MIN_TRAIN, "embargo": "one_label_horizon", "regime_starts_at_ms": START + REGIME * DAY,
        "modes": ["temporal", "unseen_group"],
        "holdout": "first_quarter_ranked_by_digest_of_family_seed_group_minimum_one",
        "model_settings": {"logistic": {"steps": STEPS, "rate": 0.5, "penalty": 0.01}, "ridge": {"penalty": 1.0}},
        "alarm_costs": {"false_alarm": 1, "miss": 5}, "alarm_selection": "minimum_training_cost_highest_threshold_on_tie",
        "class_min_confidence": MIN_CONFIDENCE, "max_feature_gaps": MAX_GAPS, "interval_coverage_target": LEVEL,
        "uncertainty": "whole_protocols_joined_by_shared_lineage_on_the_fixed_synthetic_calendar",
        "criterion": "positive_lower_bound_against_persistence_and_the_single_threshold_where_available_on_every_temporal_seed",
        "implementation": {m: sha256(Path(__file__).with_name(f"{m}.py").read_bytes()) for m in _MODULES},
    }
    return {**body, "digest": digest(body)}


def _holdout(family: str, seed: str, groups: Mapping[str, str]) -> frozenset[str]:
    ranked = sorted(set(groups.values()), key=lambda g: (digest([family, seed, g]), g))
    return frozenset(ranked[:max(1, len(ranked) // 4)])


def _gain(
    losses: Mapping[str, Mapping[Observation, Loss]], keys: Sequence[Observation], clusters: Mapping[str, str], *,
    control: str, candidate: str, seed: str,
) -> Json | None:
    if not keys:
        return None
    return paired_gain({k: losses[control][k] for k in keys}, {k: losses[candidate][k] for k in keys}, clusters, seed=seed)


def _assess(details: ExperimentDetails, groups: Mapping[str, str], config: Json, *, family: str, seed: str, regime: int) -> Json:
    report = details.report
    expected = details.observations
    clusters = entity_clusters(expected, protocol_groups=groups)
    compared = [config["candidate"], config["primary_control"], *config["other_controls"]]
    losses = {model: by_observation(details.losses[model], expected) for model in compared}
    keys = sorted(expected)
    periods = {"all": keys, "before_shift": [k for k in keys if k.at < regime], "after_shift": [k for k in keys if k.at >= regime]}
    contrasts = {
        control: {name: _gain(losses, selected, clusters, control=control, candidate=config["candidate"], seed=f"{family}/{seed}/{control}/{name}")
                  for name, selected in periods.items()}
        for control in compared[1:]
    }
    total = sum(len(f.predictions) for f in details.parts)
    models = {}
    keep = ("n", "brier", "log_loss", "average_precision", "calibration", "alarms", "thresholds", "mean_absolute_error",
            "abstained", "interval", "ended_and_living", "prediction_digests", "steps")
    for model in compared:
        data = report["models"][model]
        models[model] = {k: data[k] for k in keep if k in data} | {"coverage_on_scored": (data["n"] - data["abstained"]) / data["n"]}
    folds = []
    for f, audit in zip(details.parts, report["split"]["folds"], strict=True):
        train = sorted({groups[e.identity] for e in f.train})
        test = sorted({groups[e.identity] for e in f.predictions})
        folds.append({**audit, "train_groups": train, "prediction_groups": test, "shared_groups": sorted(set(train) & set(test))})
    return {
        "status": "evaluated", "experiment_digest": report["digest"], "folds": folds, "models": models, "contrasts": contrasts,
        "outcome_coverage": {"decisions": total, "scored": len(expected), "share": len(expected) / total},
        "survivorship_full_cohort": report["survivorship"], "calibration_comparison": report.get("probability_calibration"),
    }


def _variant(data: Json, *, family: str, seed: str, mode: str, plan: Json, groups: Mapping[str, str]) -> Json:
    held = _holdout(family, seed, groups) if mode == "unseen_group" else frozenset()
    try:
        details = experiment_details(data, folds=plan["calendar_folds"], held_out_groups=held)
    except DsiError as error:
        if error.code not in _CASE_GAPS:
            raise
        return {"mode": mode, "held_out_groups": sorted(held), "status": "insufficient_evidence", "reason": error.code}
    assessment = _assess(details, groups, plan["families"][family], family=family, seed=seed, regime=plan["regime_starts_at_ms"])
    if held and any(f["shared_groups"] for f in assessment["folds"]):
        fail("refused", "protocol_group_overlap")
    return {"mode": mode, "held_out_groups": sorted(held), **assessment}


def _consistent_gain(family: str, cases: Sequence[Json], plan: Json) -> str:
    if len(cases) < 2:
        return "single_seed"
    controls = [plan["families"][family]["primary_control"], *(["single-threshold"] if family != "scenario-forecast" else [])]
    for case in cases:
        temporal = case["evaluation"][0]
        if temporal["status"] != "evaluated":
            return "insufficient_evidence"
        for control in controls:
            gain = temporal["contrasts"][control]["all"]
            if gain["low"] is None:
                return "insufficient_evidence"
            if gain["low"] <= 0:
                return "no_consistent_positive_gain"
    return "consistent_positive_gain_on_synthetic_temporal_cases"


def run(plan: Json, expected_digest: str) -> Json:
    """Run only the externally pinned plan against the built-in synthetic generator."""
    if not isinstance(plan, dict) or plan.get("digest") != expected_digest:
        fail("refused", "lab_research_plan_digest_mismatch")
    if plan != freeze(plan.get("seeds", [])):
        fail("refused", "lab_research_plan_changed")
    results = {}
    for family in FAMILIES:
        cases = []
        for seed in plan["seeds"]:
            data = dataset(family, seed)
            horizon = data["manifest"]["label"]["horizon_seconds"]
            data["embargo_ms"], data["costs"] = horizon * 1000, plan["alarm_costs"]
            groups = cohort_groups(read_cohort(data["cohort"], require_scoped=True))
            data_digest = digest({**data, "rows": sorted(data["rows"], key=lambda r: r["id"])})
            cases.append({
                "seed": seed, "data_digest": data_digest, "manifest_digest": digest(data["manifest"]), "horizon_seconds": horizon,
                "evaluation": [_variant(data, family=family, seed=seed, mode=mode, plan=plan, groups=groups) for mode in plan["modes"]],
            })
        results[family] = {"cases": cases, "temporal_summary": _consistent_gain(family, cases, plan)}
    body = rounded({
        "schema": REPORT, "plan_digest": expected_digest, "synthetic": True, "use": "research_only", "qualification": "unqualified",
        "grouping": "declared_protocol_across_chains_or_synthetic_entity_when_no_protocol_is_declared",
        "limitations": [
            "The generators plant signals and use invented outcomes. This evaluates the workflow on public fixtures.",
            "Intervals are conditional on the fixed calendar. The unseen-group cases may have too few independent groups for intervals.",
            "Regime and secondary control comparisons are descriptive. No real financial baseline or private holdout was evaluated.",
        ],
        "results": results,
    })
    return {**body, "digest": digest(body)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    register = commands.add_parser("freeze")
    register.add_argument("--seeds", nargs="+", default=DEFAULT_SEEDS)
    measure = commands.add_parser("run")
    measure.add_argument("plan", type=Path)
    measure.add_argument("--digest", required=True)
    args = parser.parse_args()
    try:
        if args.action == "freeze":
            result = freeze(args.seeds)
        else:
            try:
                plan = loads(args.plan.read_bytes())
            except (OSError, ValueError):
                fail("usage", "bad_lab_research_plan_file")
            result = run(plan, args.digest)
        sys.stdout.write(pretty(result))
    except DsiError as error:
        sys.stderr.write(f"{error.code}\n")
        return EXIT[error.kind]
    return EXIT["ok"]


if __name__ == "__main__":
    sys.exit(main())
