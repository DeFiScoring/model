"""One experiment: features, splits in time order, simple baselines, one candidate, and a report that says what it is worth.

Every number is an estimate about made-up data. Nothing here is a score, a recommendation or a probability of record, and the
exact financial figures stay with the Rust tools.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...datasets.facts import SCOPE
from .cohort import UNCHECKED, Cohort, compare, read_cohort
from .comparison import MIN_EFFECTIVE_ENTITIES, Loss, Observation, by_observation, entity_clusters, observation, paired_gain
from .features import Example, build, check_manifest, finite_result, observation_scope, scoped_subject, visible_rows
from .metrics import (
    alarm,
    average_precision,
    best_threshold,
    brier,
    conformal_width,
    cost_at,
    drift,
    log_loss,
    macro_f1,
    per_class,
    pinball,
    reliability,
    rounded,
)
from .models import ABOUT, Logistic, classifiers, regressors
from .splits import Fold, auc, leaks, scoreable_folds, walk_forward

Json = dict[str, Any]
SCHEMA = "dsi.lab-experiment.v3"
REFERENCE = {"class": "prior-rate", "number": "last-observation"}
FOLDS, MIN_TRAIN, LEVEL = 4, 40, 0.8
#: Below this chance for its best class, or outside of what it has seen, a classifier gives no class.
MIN_CONFIDENCE, MAX_GAPS = 0.5, 0.5
NOTICE = "Research only. An estimate on made-up data, and no score, advice or probability of record."
#: What a run on real data needs. None of it exists, so such a run is refused.
REQUIREMENTS = (
    "An approved dataset manifest with purpose research, the rights of each source, and point-in-time rows (#212)",
    "A cohort list from another source than the rows: every entity with its start, its end and when each was known",
    "A signed approval of the owner that names the manifest digest, the features, the label, the models and the limits of the run",
    "A holdout that the independent evaluator keeps and that this package never reads (#220)",
    "Costs of a false alarm and a miss for each family, set by a person",
    "A host with stated memory and time limits. The synthetic runs need one core and a few seconds",
)


def refuse_real_run(manifest: Mapping[str, Any]) -> None:
    if manifest["synthetic"] is not True:
        fail("refused", "real_data_run_not_authorized", "see dsi-intelligence lab requirements")


def run_experiment(data: Mapping[str, Any], *, folds: int = FOLDS) -> Json:
    """data: {family, seed, rows, manifest, times, until, costs, cohort}, as synthetic.dataset() gives it.

    Without a cohort the run goes on, and the result and its card say `survivorship_unchecked`.
    """
    return experiment_details(data, folds=folds).report


@dataclass(frozen=True, slots=True)
class ExperimentDetails:
    report: Json
    observations: dict[Observation, Example]
    losses: dict[str, list[Loss]]
    parts: list[Fold]


def cohort_groups(cohort: Cohort) -> dict[str, str]:
    """Keep protocol deployments across networks together. Old synthetic fixtures supply named entities only."""
    field = SCOPE.index("protocol")
    return {
        scoped_subject(entity, scope): f"protocol:{scope[field]}" if scope[field] is not None else f"synthetic-entity:{entity}"
        for entity, scope in cohort.subjects
    }


def experiment_details(
    data: Mapping[str, Any], *, folds: int = FOLDS, held_out_groups: frozenset[str] = frozenset(),
) -> ExperimentDetails:
    """Expose the exact outer losses, with optional whole-group exclusion from all fitting."""
    manifest = check_manifest(data["manifest"])
    refuse_real_run(manifest)
    label, until = manifest["label"], data["until"]
    span = label["horizon_seconds"] * 1000
    calendar = sorted({t for t in data["times"] if t <= until})
    rows = visible_rows(data["rows"], until)
    cohort = read_cohort(data["cohort"], require_scoped=True) if data.get("cohort") is not None else None
    held_out = set()
    if held_out_groups:
        if cohort is None:
            fail("refused", "protocol_holdout_requires_cohort")
        groups = cohort_groups(cohort)
        group_names = set(groups.values())
        if not held_out_groups < group_names:
            fail("refused", "invalid_protocol_holdout")
        held_out = {identity for identity, group in groups.items() if group in held_out_groups}
    eligibility = {t: cohort.at(t) for t in calendar} if cohort is not None else {}
    def exit_at(identity: str, at: int, cutoff: int) -> int | None:
        return cohort.outcome_exit(identity, at, cutoff, span) if cohort is not None else None

    def gap_at(identity: str, at: int, cutoff: int) -> str | None:
        return cohort.coverage_gap(identity, at, cutoff, span) if cohort is not None else None

    def eligible(identity: str, at: int) -> bool:
        return cohort is None or identity in eligibility[at]

    membership = {"eligible": eligible, "declared": cohort.subjects} if cohort is not None else {}
    decisions, _ = build(manifest, rows, calendar, until=until, decisions_only=True, **membership)
    if cohort is not None:
        decisions = [e for e in decisions if e.identity in eligibility[e.at]]
    training_population = [e for e in decisions if e.identity not in held_out] if held_out else decisions
    if held_out:
        decisions = [e for e in decisions if e.identity in held_out]

    def training_at(cutoff: int) -> list[Example]:
        known, _ = build(manifest, rows, [t for t in calendar if t + span <= cutoff], until=cutoff, exit_at=exit_at, coverage_gap=gap_at, **membership)
        return [e for e in known if e.identity not in held_out and eligible(e.identity, e.at)]

    embargo = data.get("embargo_ms", 0)
    parts = walk_forward(decisions, folds=folds, min_train=MIN_TRAIN, embargo_ms=embargo, times=calendar, training_at=training_at, decisions_only=True)
    if held_out:
        for part in parts:
            part.dropped["label_not_known"] = sum(e.at < part.start for e in training_population) - len(part.train)
            part.dropped["training_group_held_out"] = sum(e.at < part.start for e in decisions)
    found = leaks(parts)
    if found:
        # A result with a leak looks good and means nothing, so there is none.
        fail("refused", "leakage_found", ", ".join(sorted({x["code"] for x in found})))
    reference = {"name": REFERENCE[label["kind"]], "policy": "fixed_by_label_kind", "label_kind": label["kind"],
                 "horizon_seconds": label["horizon_seconds"], "manifest_digest": digest(manifest), "embargo_ms": embargo, "frozen_at_ms": parts[0].known_at}
    training_digests = [f.training_digest for f in parts]
    exclusions: dict[tuple[str, int], str] = {}
    observed, left_out = build(manifest, rows, calendar, until=until, exit_at=exit_at, coverage_gap=gap_at,
                               exclusions=exclusions, **membership)
    survivorship, ended = UNCHECKED, None
    if cohort is not None:
        subjects = {scoped_subject(r["entity"], observation_scope(r["entity"], r["scope"])) for r in rows}
        observed, survivorship = compare(cohort, observed, subjects, calendar, span=span, until=until, exclusions=exclusions)
        ended = cohort.ended(until)
    parts = scoreable_folds(parts, observed)
    split = {"kind": "walk_forward", "folds": [
        {"train": len(f.train), "test": len(f.test), "predictions": len(f.predictions), "test_starts_at_ms": f.start,
         "known_at_ms": f.known_at, "training_digest": training_digest,
         "outcomes_digest": digest([[e.identity, e.at, repr(e.y), e.label_known, e.label_event, e.label_sources] for e in f.test]),
         "dropped": f.dropped}
        for f, training_digest in zip(parts, training_digests, strict=True)],
        "calendar_digest": digest(calendar), "embargo_ms": embargo, "leaks": found}
    if label["kind"] == "class":
        runs, losses = _classes(parts, label, data["costs"])
        measure = "brier"
    else:
        runs, losses = _numbers(parts, label, training_at)
        measure = "mean_absolute_error"
    expected = _expected(parts, label["horizon_seconds"])
    results = _compared(runs, losses, measure, reference["name"], seed=f"{data['family']}/{data['seed']}",
                        ended=ended, expected=expected)
    if label["kind"] == "class":
        results |= _alarm_totals(parts, label["classes"], data["costs"])
        results["probability_calibration"] = _calibration_report(parts, label["classes"], training_at)
    body = {
        "schema": SCHEMA, "family": data["family"], "seed": data["seed"], "use": "research_only", "qualification": "unqualified", "notice": NOTICE,
        "synthetic": True, "manifest_digest": digest(manifest), "rows_digest": digest(sorted(rows, key=lambda r: r["id"])),
        "split": split, "baseline_registration": {**reference, "digest": digest(reference)},
        "examples": len(observed), "left_out": left_out, "survivorship": survivorship, "missing": _gaps(observed), **results,
        "drift": [drift(f.train, f.test) for f in parts],
    }
    body = rounded({**body, "model_card": _card(body, manifest, data)})
    return ExperimentDetails({**body, "digest": digest(body)}, expected, losses, parts)


def _gaps(examples: Sequence[Example]) -> Json:
    return {n: sum(e.x[n] is None for e in examples) / len(examples) for n in sorted(examples[0].x)}


def _too_empty(e: Example) -> bool:
    return sum(v is None for v in e.x.values()) > MAX_GAPS * len(e.x)


def _verdict(kind: str, name: str, reference: str, gain: Json | None) -> str:
    if kind == "baseline":
        return "is_the_reference" if name == reference else "baseline"
    if gain is None:
        return "not_compared"
    if gain["status"] == "insufficient_evidence":
        return "insufficient_evidence"
    return "better_than_reference" if gain["low"] > 0 else "worse_than_reference" if gain["high"] < 0 else "no_difference_shown"


def _predict_input(example: Example) -> Example:
    return replace(example, y=None, label_known=example.at, label_sources=(), label_status="pending", label_event=None)


def _expected(parts: Sequence[Fold], horizon: int) -> dict[Observation, Example]:
    out = {}
    for f in parts:
        for e in f.test:
            key = observation(f.start, e, horizon)
            if key in out:
                fail("refused", "duplicate_loss_observation")
            out[key] = e
    return out


# --- classes --------------------------------------------------------------------------------------------------------------


def _probability(p: dict[str, float], classes: Sequence[str]) -> dict[str, float]:
    if p.keys() != set(classes) or any(not 0 <= q <= 1 for q in p.values()) or not math.isclose(math.fsum(p.values()), 1, rel_tol=0, abs_tol=1e-12):
        fail("refused", "invalid_lab_probability")
    return p


def _classes(parts: Sequence[Fold], label: Json, alarm_costs: Mapping[str, float]) -> tuple[dict[str, Json], dict[str, list[Loss]]]:
    classes = label["classes"]
    normal, runs, loss = classes[0], {}, {}
    for model in classifiers():
        said: list[tuple[Example, dict[str, float]]] = []
        costs, thresholds, audit, scored = [], [], [], []
        for f in parts:
            model.fit(f.train, classes)
            own = [alarm(model.predict(_predict_input(e)), normal) for e in f.train]
            cut = best_threshold(own, [e.y != normal for e in f.train], alarm_costs)
            predicted = [(e, _probability(model.predict(_predict_input(e)), classes)) for e in f.predictions]
            by_decision = {(e.identity, e.at): p for e, p in predicted}
            now = [(e, by_decision[e.identity, e.at]) for e in f.test]
            costs.append(cost_at([alarm(p, normal) for _, p in now], [e.y != normal for e, _ in now], cut, alarm_costs))
            thresholds.append(cut)
            audit.append({"fold": f.start, "digest": digest([[e.identity, e.at, {c: repr(q) for c, q in p.items()}] for e, p in predicted])})
            scored.extend(Loss(observation(f.start, e, label["horizon_seconds"]), brier(p, e.y), _class_abstains(e, p)) for e, p in now)
            said += now
        loss[model.name] = scored
        runs[model.name] = {**_class_report(said, classes), "steps": model.steps * len(parts), "alarms": _sum_costs(costs),
                            "thresholds": thresholds, "prediction_digests": audit}
    return runs, loss


def _alarm_totals(parts: Sequence[Fold], classes: Sequence[str], costs: Mapping[str, float]) -> Json:
    never = _sum_costs([cost_at([0.0] * len(f.test), [e.y != classes[0] for e in f.test], 1.1, costs) for f in parts])
    return {
        "class_share": {c: sum(e.y == c for f in parts for e in f.test) / sum(len(f.test) for f in parts) for c in classes},
        "costs": costs, "cost_without_any_alarm": never["cost"]}


def _class_abstains(e: Example, p: Mapping[str, float]) -> bool:
    return max(p.values()) < MIN_CONFIDENCE or _too_empty(e)


def _class_report(said: Sequence[tuple[Example, dict[str, float]]], classes: Sequence[str]) -> Json:
    normal = classes[0]
    scores, positive = [alarm(p, normal) for _, p in said], [e.y != normal for e, _ in said]
    # The class is given only when the model is sure enough and has data. The other cases are counted and shown.
    given = [(max(classes, key=lambda c, p=p: p[c]), e.y) for e, p in said if not _class_abstains(e, p)]
    table = per_class(given, classes)
    return {
        "n": len(said), "brier": math.fsum(brier(p, e.y) for e, p in said) / len(said), "log_loss": math.fsum(log_loss(p, e.y) for e, p in said) / len(said),
        "roc_auc": auc(scores, positive), "average_precision": average_precision(scores, positive), "calibration": reliability(scores, positive),
        "classes": table, "macro_f1": macro_f1(table), "abstained": len(said) - len(given)}


def _sum_costs(costs: Sequence[Json]) -> Json:
    out = {k: sum(c[k] for c in costs) for k in ("true_alarms", "false_alarms", "missed", "cost")}
    tp, fp, fn = out["true_alarms"], out["false_alarms"], out["missed"]
    return out | {"precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None}


# --- numbers --------------------------------------------------------------------------------------------------------------


def _inner_windows(
    parts: Sequence[Fold], training_at: Callable[[int], list[Example]],
) -> list[tuple[list[Example], list[Example]]]:
    windows = []
    for f in parts:
        times = sorted({e.at for e in f.train})
        cut = times[len(times) * 2 // 3]
        early = training_at(cut - f.embargo_ms)
        sources = {g for e in early for g in e.sources}
        late = [e for e in f.train if e.at >= cut and sources.isdisjoint(e.sources)]
        windows.append((early, late))
    return windows


def _temperature(p: Mapping[str, float], temperature: float) -> dict[str, float]:
    if temperature == 1:
        return dict(p)
    weights = {c: q ** (1 / temperature) for c, q in p.items()}
    total = math.fsum(weights.values())
    return {c: w / total for c, w in weights.items()}


def _fit_temperature(rows: Sequence[tuple[Mapping[str, float], str]]) -> float:
    return min((0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0),
               key=lambda t: (math.fsum(log_loss(_temperature(p, t), y) for p, y in rows), abs(t - 1), t))


def _calibration_report(
    parts: Sequence[Fold], classes: Sequence[str], training_at: Callable[[int], list[Example]],
) -> Json:
    """Compare the same inner-fitted model before and after temperature scaling on paired outer rows."""
    raw, calibrated, audit = [], [], []
    for fold, (early, late) in zip(parts, _inner_windows(parts, training_at), strict=True):
        if len(early) < MIN_TRAIN // 2 or len(late) < MIN_TRAIN // 2 or {e.y for e in late} != set(classes):
            audit.append({"fold": fold.start, "reason": "insufficient_calibration_data", "fit_n": len(early), "calibration_n": len(late)})
            continue
        model = Logistic()
        model.fit(early, classes)
        validation = [(_probability(model.predict(_predict_input(e)), classes), e.y) for e in late]
        temperature = _fit_temperature(validation)
        predictions = {e.identity_at: _probability(model.predict(_predict_input(e)), classes) for e in fold.predictions}
        audit.append({"fold": fold.start, "temperature": temperature, "fit_n": len(early), "calibration_n": len(late),
                      "prediction_digest": digest([[*key, {c: repr(q) for c, q in _temperature(p, temperature).items()}]
                                                   for key, p in predictions.items()])})
        raw.extend((e, predictions[e.identity_at]) for e in fold.test)
        calibrated.extend((e, _temperature(predictions[e.identity_at], temperature)) for e in fold.test)

    def measures(rows: Sequence[tuple[Example, dict[str, float]]]) -> Json | None:
        if not rows:
            return None
        report = _class_report(rows, classes)
        return {key: report[key] for key in ("n", "brier", "log_loss", "calibration")}

    return {"method": "temperature_on_inner_window", "folds": audit, "raw": measures(raw), "adjusted": measures(calibrated)}


def _numbers(parts: Sequence[Fold], label: Json, training_at: Callable[[int], list[Example]]) -> tuple[dict[str, Json], dict[str, list[Loss]]]:
    runs, loss = {}, {}
    calibration = _inner_windows(parts, training_at)
    for model in regressors():
        rows: list[tuple[Example, float, float | None]] = []
        audit, scored = [], []
        for f, (early, late) in zip(parts, calibration, strict=True):
            # The width comes from rows that the model has not seen: the last third of the training time.
            width = None
            if len(early) >= MIN_TRAIN // 2 and late:
                model.fit(early)
                width = conformal_width([e.y - model.predict(_predict_input(e)) for e in late], LEVEL)
            model.fit(f.train)
            predicted = [(e, finite_result(model.predict(_predict_input(e)))) for e in f.predictions]
            audit.append({"fold": f.start, "digest": digest([[e.identity, e.at, repr(q)] for e, q in predicted]), "half_width": width})
            by_decision = {(e.identity, e.at): q for e, q in predicted}
            now = [(e, by_decision[e.identity, e.at]) for e in f.test]
            rows.extend((e, q, width) for e, q in now)
            scored.extend(Loss(observation(f.start, e, label["horizon_seconds"]), abs(e.y - q), width is None or _too_empty(e)) for e, q in now)
        loss[model.name] = scored
        known = [(e, q, w) for e, q, w in rows if w is not None and not _too_empty(e)]
        low, high = (1 - LEVEL) / 2, (1 + LEVEL) / 2
        runs[model.name] = {
            "n": len(rows), "mean_absolute_error": math.fsum(row.value for row in scored) / len(rows), "prediction_digests": audit,
            "bias": math.fsum(q - e.y for e, q, _ in rows) / len(rows), "steps": model.steps * len(parts), "abstained": len(rows) - len(known),
            "interval": None if not known else {
                "level": LEVEL, "covered": sum(abs(e.y - q) <= w for e, q, w in known) / len(known),
                "width": 2 * math.fsum(w for _, _, w in known) / len(known),
                "pinball": math.fsum(pinball(e.y, q - w, low) + pinball(e.y, q + w, high) for e, q, w in known) / (2 * len(known))}}
    return runs, loss


# --- comparison -----------------------------------------------------------------------------------------------------------


def _compared(
    runs: dict[str, Json], loss: Mapping[str, Sequence[Loss]], measure: str, reference: str, *,
    seed: str, ended: set[str] | None, expected: Mapping[Observation, Example],
) -> Json:
    """Compare each candidate against the predeclared baseline on the identical outer decisions."""
    joined = {name: by_observation(rows, expected) for name, rows in loss.items()}
    clusters = entity_clusters(expected)
    for name, r in runs.items():
        gain = paired_gain(joined[reference], joined[name], clusters, seed=f"{seed}/{name}") if ABOUT[name] == "candidate" else None
        r |= {"kind": ABOUT[name], "gain_over_reference": gain, "verdict": _verdict(ABOUT[name], name, reference, gain),
              "ended_and_living": _apart(joined[name], ended)}
    best_test = min((n for n in runs if ABOUT[n] == "baseline"), key=lambda n: (runs[n][measure], n))
    return {"measure": measure, "reference_baseline": reference, "models": runs,
            "outer_test_diagnostic": {"lowest_loss_baseline": best_test, "use": "diagnostic_only"}}


def _apart(loss: Mapping[Observation, Loss], ended: set[str] | None) -> Json | None:
    """The same measure for entities that ended and for the others. A mean over both can hide that a model fails on one side."""
    if ended is None:
        return None
    sides: dict[str, list[float]] = {"ended": [], "living": []}
    for key, row in loss.items():
        sides["ended" if key.entity in ended else "living"].append(row.value)
    return {k: {"n": len(v), "error": math.fsum(v) / len(v) if v else None} for k, v in sides.items()}


def _card(body: Json, manifest: Json, data: Mapping[str, Any]) -> Json:
    moved = sorted({n for f in body.get("drift", []) for n, d in f.items() if d["moved"]})
    return {
        "schema": "dsi.lab-prediction-card.v3", "baseline": body["baseline_registration"],
        "intended_use": "Trying out methods on made-up data", "not_for": ["scores", "grades", "advice", "alerts", "releases", "real protocols"],
        "data": {"id": manifest["id"], "version": manifest["version"], "rights": manifest["rights"], "seed": data["seed"], "synthetic": True},
        "label": manifest["label"], "features": [f["name"] for f in manifest["features"]], "features_that_moved": moved,
        "survivorship": body["survivorship"]["status"],
        "training": "Fits inside this run only. No weights are stored, and no pretrained model is used.",
        "limits": ["The data follows invented rules, so a good result says nothing about real data.",
                   "Intervals condition on the synthetic calendar. They draw whole entity histories joined by shared source lineage.",
                   f"Fewer than {MIN_EFFECTIVE_ENTITIES} effective clusters cannot support a comparison verdict. Shared calendar shocks are not estimated.",
                   "Costs are units for the comparison and no money."],
        "approved_by": None, "independent_evaluation": None}
