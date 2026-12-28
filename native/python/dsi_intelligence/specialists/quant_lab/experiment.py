"""One experiment: features, splits in time order, simple baselines, one candidate, and a report that says what it is worth.

Every number is an estimate about made-up data. Nothing here is a score, a recommendation or a probability of record, and the
exact financial figures stay with the Rust tools.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from .cohort import UNCHECKED, compare, read_cohort
from .features import Example, build, check_manifest
from .metrics import (
    alarm,
    average_precision,
    best_threshold,
    brier,
    conformal_width,
    cost_at,
    drift,
    interval,
    log_loss,
    macro_f1,
    per_class,
    pinball,
    reliability,
    rounded,
)
from .models import ABOUT, classifiers, regressors
from .splits import Fold, auc, known_before, leaks, walk_forward

Json = dict[str, Any]
SCHEMA = "dsi.lab-experiment.v1"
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
    manifest = check_manifest(data["manifest"])
    refuse_real_run(manifest)
    examples, left_out = build(manifest, data["rows"], data["times"], until=data["until"])
    cohort, survivorship, data = None, UNCHECKED, {**data, "ended": None}
    if data.get("cohort") is not None:
        cohort = read_cohort(data["cohort"])
        span = manifest["label"]["horizon_seconds"] * 1000
        examples, survivorship = compare(cohort, examples, {r["entity"] for r in data["rows"]}, data["times"], span=span, until=data["until"])
        data["ended"] = cohort.ended(data["until"])
    embargo = 0
    parts = walk_forward(examples, folds=folds, min_train=MIN_TRAIN, embargo_ms=embargo)
    found = leaks(parts)
    if found:
        # A result with a leak looks good and means nothing, so there is none.
        fail("refused", "leakage_found", ", ".join(sorted({x["code"] for x in found})))
    judge = _classes if manifest["label"]["kind"] == "class" else _numbers
    results = judge(parts, manifest["label"], data)
    body = {
        "schema": SCHEMA, "family": data["family"], "seed": data["seed"], "use": "research_only", "qualification": "unqualified", "notice": NOTICE,
        "synthetic": True, "manifest_digest": digest(manifest), "rows_digest": digest(data["rows"]),
        "split": {
            "kind": "walk_forward", "folds": [
                {"train": len(f.train), "test": len(f.test), "test_starts_at_ms": f.start, "dropped": f.dropped} for f in parts],
            "embargo_ms": embargo, "leaks": found},
        "examples": len(examples), "left_out": left_out, "survivorship": survivorship, "missing": _gaps(examples), **results,
        "drift": [drift(f.train, f.test) for f in parts],
    }
    body = rounded({**body, "model_card": _card(body, manifest, data)})
    return {**body, "digest": digest(body)}


def _gaps(examples: Sequence[Example]) -> Json:
    return {n: sum(e.x[n] is None for e in examples) / len(examples) for n in sorted(examples[0].x)}


def _too_empty(e: Example) -> bool:
    return sum(v is None for v in e.x.values()) > MAX_GAPS * len(e.x)


def _verdict(kind: str, name: str, best: str, gain: Json | None) -> str:
    if kind == "baseline":
        return "is_the_reference" if name == best else "baseline"
    if gain is None:
        return "not_compared"
    return "better_than_the_best_baseline" if gain["low"] > 0 else "worse_than_the_best_baseline" if gain["high"] < 0 else "no_difference_shown"


# --- classes --------------------------------------------------------------------------------------------------------------


def _classes(parts: Sequence[Fold], label: Json, data: Mapping[str, Any]) -> Json:
    classes = label["classes"]
    normal, runs, loss = classes[0], {}, {}
    for model in classifiers():
        said: list[tuple[Example, dict[str, float]]] = []
        costs, thresholds = [], []
        for f in parts:
            model.fit(f.train, classes)
            own = [alarm(model.predict(e), normal) for e in f.train]
            cut = best_threshold(own, [e.y != normal for e in f.train], data["costs"])
            now = [(e, model.predict(e)) for e in f.test]
            costs.append(cost_at([alarm(p, normal) for _, p in now], [e.y != normal for e in f.test], cut, data["costs"]))
            thresholds.append(cut)
            said += now
        loss[model.name] = [(e.group, brier(p, e.y)) for e, p in said]
        runs[model.name] = {**_class_report(said, classes), "steps": model.steps * len(parts), "alarms": _sum_costs(costs), "thresholds": thresholds}
    never = _sum_costs([cost_at([0.0] * len(f.test), [e.y != normal for e in f.test], 1.1, data["costs"]) for f in parts])
    return _compared(runs, loss, "brier", data, parts) | {
        "class_share": {c: sum(e.y == c for f in parts for e in f.test) / sum(len(f.test) for f in parts) for c in classes},
        "costs": data["costs"], "cost_without_any_alarm": never["cost"]}


def _class_report(said: Sequence[tuple[Example, dict[str, float]]], classes: Sequence[str]) -> Json:
    normal = classes[0]
    scores, positive = [alarm(p, normal) for _, p in said], [e.y != normal for e, _ in said]
    # The class is given only when the model is sure enough and has data. The other cases are counted and shown.
    given = [(max(classes, key=lambda c, p=p: p[c]), e.y) for e, p in said if max(p.values()) >= MIN_CONFIDENCE and not _too_empty(e)]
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


def _numbers(parts: Sequence[Fold], label: Json, data: Mapping[str, Any]) -> Json:
    runs, loss = {}, {}
    for model in regressors():
        rows: list[tuple[Example, float, float | None]] = []
        for f in parts:
            # The width comes from rows that the model has not seen: the last third of the training time.
            times = sorted({e.at for e in f.train})
            cut = times[len(times) * 2 // 3]
            early, late = known_before(f.train, cut), [e for e in f.train if e.at >= cut]
            width = None
            if len(early) >= MIN_TRAIN // 2 and late:
                model.fit(early)
                width = conformal_width([e.y - model.predict(e) for e in late], LEVEL)
            model.fit(f.train)
            rows += [(e, model.predict(e), width) for e in f.test]
        loss[model.name] = [(e.group, abs(e.y - q)) for e, q, _ in rows]
        known = [(e, q, w) for e, q, w in rows if w is not None and not _too_empty(e)]
        low, high = (1 - LEVEL) / 2, (1 + LEVEL) / 2
        runs[model.name] = {
            "n": len(rows), "mean_absolute_error": math.fsum(x for _, x in loss[model.name]) / len(rows),
            "bias": math.fsum(q - e.y for e, q, _ in rows) / len(rows), "steps": model.steps * len(parts), "abstained": len(rows) - len(known),
            "interval": None if not known else {
                "level": LEVEL, "covered": sum(abs(e.y - q) <= w for e, q, w in known) / len(known),
                "width": 2 * math.fsum(w for _, _, w in known) / len(known),
                "pinball": math.fsum(pinball(e.y, q - w, low) + pinball(e.y, q + w, high) for e, q, w in known) / (2 * len(known))}}
    return _compared(runs, loss, "mean_absolute_error", data, parts)


# --- comparison -----------------------------------------------------------------------------------------------------------


def _compared(runs: dict[str, Json], loss: Mapping[str, Sequence[tuple[str, float]]], measure: str, data: Mapping[str, Any], parts: Sequence[Fold]) -> Json:
    """Each model against the best baseline on the same test rows. The baselines are chosen by the test result, which favours them."""
    best = min((n for n in runs if ABOUT[n] == "baseline"), key=lambda n: (runs[n][measure], n))
    for name, r in runs.items():
        gain = None
        if ABOUT[name] == "candidate":
            pairs = zip(loss[best], loss[name], strict=True)
            gain = interval([(g, b - a) for (g, b), (_, a) in pairs], seed=f"{data['family']}/{data['seed']}/{name}")
        r |= {"kind": ABOUT[name], "gain_over_best_baseline": gain, "verdict": _verdict(ABOUT[name], name, best, gain),
              "ended_and_living": _apart(loss[name], data["ended"], parts)}
    return {"measure": measure, "best_baseline": best, "models": runs}


def _apart(loss: Sequence[tuple[str, float]], ended: set[str] | None, parts: Sequence[Fold]) -> Json | None:
    """The same measure for entities that ended and for the others. A mean over both can hide that a model fails on one side."""
    if ended is None:
        return None
    sides: dict[str, list[float]] = {"ended": [], "living": []}
    for e, (_, x) in zip((e for f in parts for e in f.test), loss, strict=True):
        sides["ended" if e.entity in ended else "living"].append(x)
    return {k: {"n": len(v), "error": math.fsum(v) / len(v) if v else None} for k, v in sides.items()}


def _card(body: Json, manifest: Json, data: Mapping[str, Any]) -> Json:
    moved = sorted({n for f in body.get("drift", []) for n, d in f.items() if d["moved"]})
    return {
        "intended_use": "Trying out methods on made-up data", "not_for": ["scores", "grades", "advice", "alerts", "releases", "real protocols"],
        "data": {"id": manifest["id"], "version": manifest["version"], "rights": manifest["rights"], "seed": data["seed"], "synthetic": True},
        "label": manifest["label"], "features": [f["name"] for f in manifest["features"]], "features_that_moved": moved,
        "survivorship": body["survivorship"]["status"],
        "training": "Fits inside this run only. No weights are stored, and no pretrained model is used.",
        "limits": ["The data follows invented rules, so a good result says nothing about real data.",
                   "Rows of one entity depend on each other. The interval draws whole groups and is still too narrow.",
                   "Costs are units for the comparison and no money."],
        "approved_by": None, "independent_evaluation": None}
