"""The research lab: point-in-time features, splits, measures, refusals and repeatable results. All data is made up."""

from __future__ import annotations

import asyncio
import json
import random
import subprocess
import sys
from copy import deepcopy
from fractions import Fraction
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso, utc_ms
from dsi_intelligence.specialists.profiles.demo import CTX, scripted, task
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.quant_lab import command
from dsi_intelligence.specialists.quant_lab.experiment import run_experiment
from dsi_intelligence.specialists.quant_lab.features import Example, build, number_of
from dsi_intelligence.specialists.quant_lab.metrics import (
    average_precision,
    best_threshold,
    brier,
    conformal_width,
    cost_at,
    drift,
    interval,
    macro_f1,
    per_class,
    pinball,
    reliability,
)
from dsi_intelligence.specialists.quant_lab.models import LastValue, Logistic, Ridge, Rule, solve
from dsi_intelligence.specialists.quant_lab.splits import Fold, auc, leaks, separation, walk_forward
from dsi_intelligence.specialists.quant_lab.synthetic import DAY, FAMILIES, dataset
from dsi_intelligence.specialists.quant_lab.tool import lab_tool

Json = dict[str, Any]
LOCK = Path(__file__).parent / "scoped-result-lock.v3.json"


@cache
def _data(family: str) -> Json:
    return dataset(family)


def data(family: str = "liquidity-stress") -> Json:
    return deepcopy(_data(family))


@cache
def result(family: str) -> Json:
    return run_experiment(_data(family))


def examples(d: Json) -> list[Example]:
    return build(d["manifest"], d["rows"], d["times"], until=d["until"])[0]


def code_of(work: Any) -> tuple[str, str] | None:
    try:
        work()
    except DsiError as e:
        return e.kind, e.code
    return None


def same(a: Example, b: Example) -> bool:
    return a.x == b.x and a.last_label == b.last_label


# --- point in time --------------------------------------------------------------------------------------------------------


def test_features_equal_a_plain_second_calculation() -> None:
    d = data()
    rows = d["rows"]
    picked = random.Random(1).sample(examples(d), 60)
    for e in picked:
        mine = [r for r in rows if r["entity"] == e.entity and utc_ms(r["known_at"]) <= e.at and utc_ms(r["event_at"]) <= e.at]
        replaced = {r["correction_of"] for r in mine}
        mine = sorted((r for r in mine if r["id"] not in replaced), key=lambda r: utc_ms(r["event_at"]))
        week = [r for r in mine if utc_ms(r["event_at"]) > e.at - 7 * DAY]
        xs = [(utc_ms(r["event_at"]), Fraction(r["values"]["x"])) for r in week if r["values"].get("x")]
        fortnight = [Fraction(r["values"]["x"]) for r in mine if utc_ms(r["event_at"]) > e.at - 14 * DAY and r["values"].get("x")]
        fresh = bool(xs) and e.at - xs[-1][0] <= 3 * DAY
        assert e.x["reports"] == len(week)
        assert e.x["x_last"] == (float(xs[-1][1]) if fresh else None)
        assert e.x["x_change"] == (float(xs[-1][1] - xs[0][1]) if fresh and len(xs) > 1 else None)
        assert e.x["x_mean"] == (float(sum(fortnight) / len(fortnight)) if fresh else None)


def test_what_became_known_later_changes_no_feature(reidentify_rows) -> None:
    d = data()
    before = examples(d)
    at = d["times"][30]
    for r in d["rows"]:
        if utc_ms(r["known_at"]) > at:
            r["values"] = {k: "999" if k in ("x", "y") else v for k, v in r["values"].items()}
            r["missing"] = {}
    reidentify_rows(d["rows"])
    after = examples(d)
    pairs = [(a, b) for a, b in zip(before, after, strict=True) if a.at <= at]
    assert len(pairs) > 200 and all(same(a, b) for a, b in pairs)
    assert not all(same(a, b) for a, b in zip(before, after, strict=True))


def test_a_correction_counts_from_the_day_it_was_known(reidentify_rows) -> None:
    d = data()
    fix = next(r for r in d["rows"] if r["correction_of"] and r["values"]["x"])
    old = next(r for r in d["rows"] if r["id"] == fix["correction_of"])
    if old["values"]["x"] is None:
        old["values"]["x"], old["missing"] = "1.0000", {}
    known = utc_ms(fix["known_at"])
    d["manifest"]["features"] = [{"name": "x_last", "value": "x", "transform": "last", "unit": "synthetic_index", "window_seconds": 86400 * 30, "max_age_seconds": 86400 * 30}]
    d["rows"] = [r for r in d["rows"] if r in (old, fix) or r["entity"] != fix["entity"] or "state" in r["values"]]
    reidentify_rows(d["rows"])
    got = {t: build(d["manifest"], d["rows"], [t], until=d["until"])[0] for t in (known - 1, known)}
    value = {t: next(e.x["x_last"] for e in es if e.entity == fix["entity"]) for t, es in got.items()}
    assert value == {known - 1: float(old["values"]["x"]), known: float(fix["values"]["x"])}


def test_a_label_waits_until_its_horizon_is_over_and_known() -> None:
    d = data()
    es = examples(d)
    assert all(e.label_known >= e.at + 3 * DAY for e in es)
    at = d["times"][20]
    made, left = build(d["manifest"], d["rows"], [at], until=at + 3 * DAY - 1)
    assert made == [] and left["label_not_known_yet"] == 8


@pytest.mark.parametrize(("change", "want"), [
    (lambda d: d["rows"][0].update(known_at="2025-01-01T00:00:00.000Z"), ("refused", "observation_known_before_it_happened")),
    (lambda d: d["rows"].append(d["rows"][0]), ("refused", "duplicate_observation")),
    (lambda d: d["rows"][0].update(values={"x": None}, missing={}), ("refused", "missing_value_without_reason")),
    (lambda d: d["rows"][0].update(values={"x": 1.5}, missing={}), ("refused", "value_not_exact_text")),
    (lambda d: d["rows"][0].update(source_digest="0" * 64), ("refused", "source_not_in_manifest")),
    (lambda d: d["rows"][0].update(more=1), ("usage", "bad_observation")),
    (lambda d: d["manifest"].update(purpose="evaluation"), ("refused", "dataset_not_for_research")),
    (lambda d: d["manifest"].update(purpose="training"), ("refused", "dataset_not_for_research")),
    (lambda d: d["manifest"]["label"].update(classes=["stress"]), ("usage", "bad_label")),
    (lambda d: d["manifest"]["label"].update(classes=["normal", "other"]), ("refused", "label_outside_its_classes")),
    (lambda d: d["manifest"]["features"].append(d["manifest"]["features"][0]), ("usage", "duplicate_feature")),
    (lambda d: d["manifest"].update(synthetic=False), ("refused", "real_data_run_not_authorized")),
    (lambda d: d["manifest"].update(synthetic=1), ("usage", "bad_feature_manifest")),
])
def test_data_that_cannot_be_used_is_refused(change: Any, want: tuple[str, str]) -> None:
    d = data()
    change(d)
    assert code_of(lambda: run_experiment(d)) == want
    assert code_of(lambda: number_of("NaN")) == ("refused", "value_not_a_number")


# --- splits and leaks -----------------------------------------------------------------------------------------------------


def test_every_fold_trains_on_the_past_only_and_no_test_time_is_used_twice() -> None:
    es = examples(data())
    folds = walk_forward(es, folds=4, min_train=40)
    tested = [(e.entity, e.at) for f in folds for e in f.test]
    assert len(tested) == len(set(tested)) and [f.start for f in folds] == sorted(f.start for f in folds)
    for f in folds:
        assert max(e.label_known for e in f.train) <= f.start <= min(e.at for e in f.test)
        assert not {e.group for e in f.train} & {e.group for e in f.test}
        assert f.dropped["label_not_known"] > 0
    assert leaks(folds) == [] and folds[0].train[0] in folds[-1].train
    assert code_of(lambda: walk_forward(es[:200], folds=4, min_train=400)) == ("abstained", "too_few_examples_to_train")
    longer = walk_forward(es, folds=4, min_train=40, embargo_ms=3 * DAY)
    assert all(max(e.label_known for e in f.train) <= f.start - 3 * DAY for f in longer)


def tiny(n: int, when: int, **over: Any) -> Example:
    given = {"entity": "e", "at": when, "group": f"g{n}", "x": {"a": float(n * 7 % 5)}, "y": "normal" if n % 2 else "stress", "label_known": when + 1,
             "used": (), "newest": when, "key": f"k{n}"}
    return Example(**{**given, **over})


@pytest.mark.parametrize(("over", "side", "code"), [
    ({"newest": 1000}, "train", "feature_known_after_its_time"), ({"newest": 1000}, "test", "feature_known_after_its_time"),
    ({"label_known": 101}, "train", "training_label_known_after_the_test_starts"), ({"at": 100, "label_known": 100}, "train", "training_example_from_the_test_time"),
    ({"group": "g50"}, "train", "group_on_both_sides"), ({"lineage": ("g50", "alias")}, "train", "group_on_both_sides"),
    ({"at": 3}, "train", "example_twice"),
])
def test_each_kind_of_leak_is_found_when_it_is_put_in(over: Json, side: str, code: str) -> None:
    train, test = [tiny(n, n) for n in range(30)], [tiny(n, 100 + n) for n in range(50, 60)]
    assert leaks([Fold(train, test, 100, {})]) == []
    (train if side == "train" else test)[7] = tiny(7, 7 if side == "train" else 107, **over)
    assert code in [x["code"] for x in leaks([Fold(train, test, 100, {})])]


def test_a_feature_that_is_the_label_in_disguise_stops_the_experiment(reidentify_rows) -> None:
    train = [tiny(n, n, x={"a": 1.0 if n % 2 else 2.0}) for n in range(30)]
    assert [x["code"] for x in leaks([Fold(train, [tiny(50, 150)], 100, {})])] == ["feature_gives_the_label_away"]
    d = data("scenario-forecast")
    for r in d["rows"]:
        # The source writes down the later value under an early time.
        later = [q for q in d["rows"] if q["entity"] == r["entity"] and "x" in q["values"] and 2.4 * DAY < utc_ms(q["event_at"]) - utc_ms(r["event_at"]) <= 3.6 * DAY]
        if "y" in r["values"] and later and later[-1]["values"]["x"]:
            r["values"]["y"] = later[-1]["values"]["x"]
    reidentify_rows(d["rows"])
    assert code_of(lambda: run_experiment(d)) == ("refused", "leakage_found")


# --- measures, against values worked out by hand or by brute force --------------------------------------------------------


def test_ranking_measures_agree_with_brute_force() -> None:
    r = random.Random(3)
    for _ in range(40):
        s, p = [r.randrange(6) / 5 for _ in range(25)], [r.random() < 0.3 for _ in range(25)]
        pairs = [(a, b) for a, x in zip(s, p, strict=True) if x for b, y in zip(s, p, strict=True) if not y]
        want = sum(1.0 if a > b else 0.5 if a == b else 0.0 for a, b in pairs) / len(pairs) if pairs else None
        assert auc(s, p) == pytest.approx(want)
        costs = {"false_alarm": 1, "miss": 5}
        best = min(cost_at(s, p, t, costs)["cost"] for t in [*s, 1.1])
        assert cost_at(s, p, best_threshold(s, p, costs), costs)["cost"] == best
    assert average_precision([0.9, 0.8, 0.7, 0.6], [True, False, True, False]) == pytest.approx((1 + 2 / 3) / 2)
    assert average_precision([0.5] * 4, [True, False, False, False]) == 0.25 and average_precision([0.5], [False]) is None


def test_other_measures_by_hand() -> None:
    assert brier({"a": 0.8, "b": 0.2}, "a") == pytest.approx(0.08)
    table = per_class([("a", "a"), ("a", "b"), ("b", "b"), ("a", "a")], ["a", "b", "c"])
    assert (table["a"]["precision"], table["b"]["recall"], table["c"]["recall"]) == (pytest.approx(2 / 3), 0.5, None)
    assert macro_f1(table) == pytest.approx((0.8 + 2 / 3) / 2)
    assert reliability([0.1, 0.1, 0.9, 0.9], [False, True, True, True])["error"] == pytest.approx((2 * 0.4 + 2 * 0.1) / 4)
    assert (pinball(10, 8, 0.9), pinball(8, 10, 0.9)) == (pytest.approx(1.8), pytest.approx(0.2))
    assert conformal_width([1, -2, 3, -4], 0.8) == 4 and conformal_width([1, 2, 3], 0.8) is None
    assert solve([[0.0, 2.0], [3.0, 1.0]], [4.0, 5.0]) == pytest.approx([1.0, 2.0])


def test_an_interval_counts_groups_and_not_rows() -> None:
    r = random.Random(5)
    single = [(f"g{i}", r.random() - 0.4) for i in range(60)]
    copied = [(g, d) for g, d in single for _ in range(20)]
    a, b = interval(single, seed="s"), interval(copied, seed="s")
    assert a["low"] < a["mean"] < a["high"] and b["high"] - b["low"] == pytest.approx(a["high"] - a["low"]) and a["groups"] == b["groups"] == 60


def test_drift_is_found_when_a_feature_moves_or_goes_missing_and_not_otherwise() -> None:
    r = random.Random(9)

    def part(shift: float, gone: float = 0.0) -> list[Example]:
        return [tiny(n, n, x={"a": None if r.random() < gone else r.random() + shift}) for n in range(200)]

    assert drift(part(0), part(0))["a"]["moved"] is False
    assert drift(part(0), part(0.5))["a"]["moved"] is True and drift(part(0), part(0, 0.4))["a"]["moved"] is True


# --- models ---------------------------------------------------------------------------------------------------------------


def test_models_learn_a_plain_rule_and_gaps_do_not_break_them() -> None:
    r, classes = random.Random(2), ["normal", "stress"]
    train = []
    for n in range(200):
        v = r.random()
        train.append(tiny(n, n, x={"a": v, "b": None if n % 9 == 0 else r.random()}, y="stress" if v > 0.6 else "normal"))
    for m in (Rule(), Logistic()):
        m.fit(train, classes)
        assert sum((m.predict(e)["stress"] > 0.5) == (e.y == "stress") for e in train) >= 180
        p = m.predict(tiny(0, 0, x={"a": None, "b": None}))
        assert sum(p.values()) == pytest.approx(1) and min(p.values()) > 0
    numbers = [tiny(n, n, x={"a": (v := r.random())}, y=5.0 + 2 * v, last_label=5.0) for n in range(100)]
    ridge, last = Ridge(penalty=1e-6), LastValue()
    ridge.fit(numbers), last.fit(numbers)
    assert max(abs(ridge.predict(e) - e.y) for e in numbers) < 1e-3 < abs(last.predict(numbers[0]) - numbers[0].y)


def test_labels_without_any_pattern_give_no_better_verdict(reidentify_rows) -> None:
    better = 0
    for seed in ("a", "b", "c"):
        d, r = data("failure-class"), random.Random(seed)
        for row in d["rows"]:
            if "state" in row["values"]:
                row["values"]["state"], row["group"] = r.choices(["normal", "feed-delay", "price-gap"], [94, 3, 3])[0], None
        reidentify_rows(d["rows"])
        better += run_experiment(d)["models"]["logistic"]["verdict"] == "better_than_reference"
    assert better == 0


# --- the experiment -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("family", FAMILIES)
def test_an_experiment_repeats_and_says_what_it_is(family: str) -> None:
    r, lock = result(family), json.loads(LOCK.read_text("utf-8"))
    assert r["digest"] == lock[family]
    assert (r["use"], r["qualification"], r["synthetic"], r["split"]["leaks"]) == ("research_only", "unqualified", True, [])
    assert r["model_card"]["independent_evaluation"] is None and "scores" in r["model_card"]["not_for"]
    kinds = [m["kind"] for m in r["models"].values()]
    assert kinds.count("candidate") == 1 and kinds.count("baseline") >= 2 and len({m["n"] for m in r["models"].values()}) == 1
    assert r["models"][r["reference_baseline"]]["verdict"] == "is_the_reference"


def test_another_seed_gives_another_result_and_another_process_the_same() -> None:
    assert run_experiment(dataset("scenario-forecast", "other"))["digest"] != result("scenario-forecast")["digest"]
    code = "from dsi_intelligence.specialists.quant_lab.experiment import run_experiment as r\nfrom dsi_intelligence.specialists.quant_lab.synthetic import dataset as d\nprint(r(d('scenario-forecast'))['digest'])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, env={"PYTHONHASHSEED": "77"}).stdout.strip()
    assert out == result("scenario-forecast")["digest"]


def test_the_interval_holds_about_as_often_as_it_says_and_the_change_of_regime_is_seen() -> None:
    r = result("scenario-forecast")
    assert 0.7 <= r["models"]["ridge"]["interval"]["covered"] <= 0.9
    assert "x_last" in r["model_card"]["features_that_moved"]


def test_a_model_abstains_without_data(reidentify_rows) -> None:
    d = data()
    late = d["times"][40]
    for row in d["rows"]:
        if utc_ms(row["event_at"]) > late and "x" in row["values"]:
            row["values"], row["missing"] = {"x": None, "y": None}, {"x": "provider_down", "y": "provider_down"}
    reidentify_rows(d["rows"])
    r = run_experiment(d)
    assert all(m["abstained"] > 100 for m in r["models"].values())


# --- the command and the specialist ---------------------------------------------------------------------------------------


def test_the_command() -> None:
    def call(*argv: str) -> str:
        out: list[str] = []
        assert command.run(list(argv), SimpleNamespace(out=out.append)) == 0
        return "".join(out)

    assert call("families").split() == list(FAMILIES) and "refused" in call("requirements")
    assert call("run", "scenario-forecast").startswith("Research only.") and json.loads(call("run", "scenario-forecast", "--json"))["digest"] == result("scenario-forecast")["digest"]
    assert code_of(lambda: call("run", "bitcoin")) == ("usage", "unknown_lab_family") and code_of(lambda: call()) == ("usage", "unknown_action")


def explain(tool: Any, inputs: Json, say: list[Json]) -> Json:
    t = task("scenario-forecasting", "estimate-explanation", "Explain the estimate and its interval.", ["lab.experiment.summary"])
    t["tools"][0]["inputs"] = inputs
    provider = scripted(say)

    async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
        r = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
        return {"ok": True, "json": json.loads(r["text"]), "run": {}, "tool_proposals": []}

    return asyncio.run(run_specialist(t, tools=tool, infer=infer, ctx=CTX))


def test_the_forecasting_specialist_explains_a_real_run_and_cannot_change_its_figure() -> None:
    e = result("scenario-forecast")
    error = f"{e['models']['ridge']['mean_absolute_error']:.6f}"
    say = [
        {"type": "scenario_result", "text": f"The research estimate of the candidate error was {error}.", "quotes": [f"candidate_error: {error}"]},
        {"type": "scenario_result", "text": "The research estimate of the candidate error was 0.1.", "quotes": [f"candidate_error: {error}"]}]
    r = explain(lab_tool([e]), {"experiment": e["digest"], "model": "ridge"}, say)
    assert [c["text"] for c in r["claims"]] == [say[0]["text"]] and "synthetic_figures" in r["uncertainty"]
    assert explain(lab_tool([]), {"experiment": e["digest"], "model": "ridge"}, say)["reason"] == "tool_unknown"
    assert code_of(lambda: explain(lab_tool([{**e, "measure": "bias"}]), {"experiment": e["digest"], "model": "ridge"}, say)) == ("drift", "experiment_altered")


def test_iso_times_of_the_rows_are_real() -> None:
    assert all(iso(utc_ms(r["event_at"])) == r["event_at"] for r in _data("liquidity-stress")["rows"][:50])


def test_an_old_reading_that_arrived_late_is_old_and_the_present_is_no_label(reidentify_rows) -> None:
    d = data()
    at = d["times"][20]
    row = next(r for r in d["rows"] if r["values"].get("x"))

    def seen(name: str, event: int, known: int, values: Json) -> Json:
        return {**row, "id": name, "entity": "one", "event_at": iso(event), "known_at": iso(known), "fetched_at": iso(known),
                "values": values, "missing": {}, "correction_of": None, "group": None}

    d["rows"] = [
        seen("late", at - 5 * DAY, at - 1, {"x": "7", "y": "1"}),
        seen("now", at, at, {"state": "stress", "outcome_status": "confirmed"}),
        *(seen(f"future-{i}", at + i * DAY, at + i * DAY, {"state": "normal", "outcome_status": "confirmed"}) for i in range(1, 4))]
    reidentify_rows(d["rows"])
    (e,), _ = build(d["manifest"], d["rows"], [at], until=d["until"])
    assert (e.x["x_last"], e.x["reports"], e.y, e.last_label) == (None, 2.0, "normal", "stress")


def test_of_two_thresholds_with_equal_cost_the_higher_one_wins() -> None:
    costs = {"false_alarm": 1, "miss": 1}
    assert best_threshold([0.2, 0.8], [True, False], costs) == 1.1 and best_threshold([0.2, 0.8], [False, False], costs) == 1.1


def test_entities_on_different_levels_are_no_leak() -> None:
    r = random.Random(4)
    level = [tiny(n, n, x={"a": (v := 100.0 * (n % 5) + r.random())}, y=v + r.random() - 0.5, last_label=v) for n in range(200)]
    assert separation(level, "a") < 0.7
    later = [tiny(n, n, x={"a": e.y}, y=e.y, last_label=e.last_label) for n, e in enumerate(level)]
    change = [tiny(n, n, x={"a": e.y - e.last_label}, y=e.y, last_label=e.last_label) for n, e in enumerate(level)]
    assert separation(later, "a") == separation(change, "a") == 1.0
