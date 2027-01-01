import json
import unittest
from copy import deepcopy
from datetime import date, timedelta

from dsi_eval.core.canonical import digest, seal
from dsi_eval.core.prng import Rng
from dsi_eval.finance.compare import compare_metric, metric_rule_problems
from dsi_eval.finance.packet import governance_packet
from dsi_eval.finance.point_in_time import as_known, observation_problems, reconstruct
from dsi_eval.finance.replay import build_manifest, manifest_diff, manifest_problems, replay
from dsi_eval.finance.robustness import boundary_cases, grid_cases, mutants, mutation_report, sensitivity, subject_of, version_stability
from dsi_eval.finance.table_model import evaluate, model_problems
from dsi_eval.finance.values import MISSING
from dsi_eval.finance.walk_forward import walk_forward
from tests.finance.fixtures import COHORT, FIELDS, METRICS, MODEL, UNITS, member, obs, observations, reference, repin, setup

NOON, LATE = "2026-03-01T12:00:00Z", "2026-06-02T00:00:00Z"
BASE = {"health_factor": "1.7", "value_usd": "5000", "top_share": "0.5"}
# One value for each step, a gap for each field and both adjustment states: every score that can be reached.
_LEVELS = {"health_factor": ["0.9", "1.2", "1.7", "2.5", None], "value_usd": ["10", "300", "20000", None], "top_share": ["0.3", "0.9"]}
GRID = [c | {"inputs": {k: v for k, v in c["inputs"].items() if v is not None}} for c in grid_cases(_LEVELS)]
CASES = [*boundary_cases(MODEL, BASE, UNITS), *GRID]
EQUIVALENT = {"very_safe.on_gap": "without a health factor the collateral pillar already withholds the score", "band.B-1": "no input reaches a score of 646"}


def go(pair, run=evaluate, ref=reference):
    return replay(*pair, run=run, reference=ref)


def changed(change, model=MODEL):
    out = deepcopy(model)
    change(out)
    return out


def at(rows, **change):
    return reconstruct(**{"observations": rows, "cohort": COHORT, "fields": FIELDS, "as_of": NOON, "known_by": NOON} | change)


class Helpers(unittest.TestCase):
    def assertAnyStarts(self, found, why):
        self.assertTrue(any(x.startswith(why) for x in found), f"{why} in {found}")


class Replay(Helpers):
    def test_a_frozen_replay_is_the_same_when_repeated(self):
        pair = setup()
        r = go(pair)
        self.assertEqual((r["status"], r["blocked"]), ("reproduced", []))
        self.assertEqual((r["counts"]["entities"], r["counts"]["compared"]), (2, 8))
        self.assertEqual((r["results"]["alpha"]["score"], r["results"]["beta"]["score"]), ("850", "482"))
        self.assertEqual(go(deepcopy(pair))["digest"], r["digest"])

    def test_the_table_engine_and_the_integer_reference_agree(self):
        self.assertEqual(model_problems(MODEL), [])
        r, rows = Rng("replay"), []
        for _ in range(3000):
            inputs = {}
            if r.int(0, 9):
                inputs["health_factor"] = f"{r.int(0, 3)}.{r.int(0, 9999):04d}"
            if r.int(0, 5):
                inputs["value_usd"] = f"{r.int(0, 20000)}.{r.int(0, 99):02d}"
            if r.int(0, 5):
                inputs["top_share"] = f"0.{r.int(0, 999):03d}"
            rows.append({"inputs": inputs})
        for c in [*CASES, *rows]:
            a, b = evaluate(MODEL, c), reference(MODEL, c)
            self.assertEqual([a[k] for k in ("state", "score", "grade", "coverage")], [b[k] for k in ("state", "score", "grade", "coverage")], c["inputs"])

    def test_changed_or_missing_artifacts_block(self):
        def blocked(change, why):
            pair = setup()
            change(*pair)
            r = go(pair)
            self.assertEqual(r["status"], "blocked")
            self.assertAnyStarts(r["blocked"], why)

        blocked(lambda _, a: a["model"]["pillars"][0].update(weight="0.5"), "artifact_changed:model")
        blocked(lambda _, a: a["observations"][0].update(value="2.2"), "artifact_changed:observations")
        blocked(lambda _, a: a["observations"][0].update(value=float("nan")), "artifact_changed:observations")
        blocked(lambda _, a: a.pop("cohort"), "artifact_missing:cohort")
        blocked(lambda m, _: m.update(assumptions=["other"]), "manifest_digest_mismatch")
        blocked(lambda _, a: a.update(code=a["code"] + " "), "artifact_changed:code")
        blocked(lambda _, a: a.pop("code"), "artifact_missing:code")

    def test_an_unpinned_manifest_blocks(self):
        model = setup()[0]["model"]
        score, grade, state = ({k: {"kind": k}} for k in ("score", "grade", "state"))
        for change, why in (
            ({"model": model | {"code_digest": "main"}}, "model_not_pinned"),
            ({"model": model | {"effective_from": "2026-05-01T00:00:00Z"}}, "model_version_not_in_force"),
            ({"model": model | {"effective_to": "2026-02-01T00:00:00Z"}}, "model_version_not_in_force"),
            ({"model": model | {"effective_to": "soon"}}, "model_interval_invalid"),
            ({"known_by": "2026-02-01T00:00:00Z"}, "known_by_before_as_of"),
            ({"as_of": "yesterday"}, "cutoff_invalid"),
            ({"assumptions": []}, "assumptions_undeclared"),
            ({"rounding": None}, "rounding_undeclared"),
            ({"fields": {"a": {}}}, "units_undeclared"),
            ({"fields": {**FIELDS, "value_usd": {"unit": "USD", "max_age_s": "1d"}}}, "field_rule_invalid:value_usd"),
            ({"overrides": [{"entity": "alpha", "metric": "score", "value": "700"}]}, "override_unexplained"),
            ({"metrics": {"grade": {"kind": "grade", "abs": "1"}}}, "tolerance_on_exact_metric"),
            ({"metrics": {"score": {"kind": "ratio", "abs": "1000", "rel": "0"}, **grade, **state}}, "required_metric:score"),
            ({"metrics": score}, "required_metric:grade"),
            ({"extra": 1}, "manifest_field_unknown"),
        ):
            pair = setup(**change)
            self.assertAnyStarts(manifest_problems(pair[0]), why)
            self.assertEqual(go(pair)["status"], "blocked")
        self.assertIn("rounding_differs_from_model", go(setup(rounding="down"))["blocked"])
        self.assertIn("artifact_for_other_model", go(setup(model=model | {"id": "other@1"}))["blocked"])
        self.assertEqual(manifest_diff(setup([])[0], setup([], known_by="2026-03-02T00:00:00Z")[0]), ["known_by"])
        self.assertEqual(manifest_diff({"a": [1, {"b": True}]}, {"a": [1, {"b": 1}]}), ["a.1.b"])
        self.assertEqual(build_manifest({})["schema"], "dsi.replay-manifest/1")
        self.assertEqual(manifest_problems(None), ["manifest_missing"])

    def test_a_result_needs_an_independent_reference(self):
        pair = setup()
        self.assertIn("reference_missing", replay(*pair, run=evaluate)["blocked"])
        self.assertIn("reference_not_independent", go(pair, ref=evaluate)["blocked"])

        def off(m, c):
            r = evaluate(m, c)
            return r | {"score": "849" if r["score"] == "850" else r["score"]}

        self.assertEqual(go(pair, off)["mismatches"], [{"entity": "alpha", "metric": "score", "why": "not_equal", "actual": "849", "expected": "850", "difference": "-1"}])
        self.assertIn("result_from_other_model:alpha", go(pair, lambda m, c: evaluate(m, c) | {"model": "synthetic-credit@0.9.0"})["blocked"])
        self.assertIn("reference_from_other_model:alpha", go(pair, ref=lambda m, c: reference(m, c) | {"model": "other@9"})["blocked"])

        def meddling(m, c):
            m["scale"]["max"] = "1"
            c["inputs"]["x"] = "1"
            return reference(m, c)

        self.assertEqual(go(pair, meddling, evaluate)["status"], "reproduced")  # it cannot change the inputs of the other side

    def test_overrides_never_replace_the_calculated_value(self):
        def one(**change):
            return go(setup(overrides=[{"entity": "alpha", "metric": "score", "value": "700", "reason": "manual review", "authority": "owner"} | change]))

        r = one()
        self.assertEqual((r["results"]["alpha"]["score"], r["overrides"][0]["value"], r["overrides"][0]["calculated"]), ("850", "700", "850"))
        self.assertIn("override_for_unknown_metric:scoer", one(metric="scoer")["blocked"])
        self.assertIn("override_for_unknown_entity:nobody", one(entity="nobody")["blocked"])

    def test_tolerances_are_declared(self):
        ratio = {"kind": "ratio", "abs": "0.01", "rel": "0"}
        self.assertIsNone(compare_metric(ratio, "1.01", "1"))
        self.assertIsNone(compare_metric({"kind": "money"}, "1.00", "1"))
        for rule, actual, expected, why in (
            (ratio, "1.0101", "1", "outside_tolerance"),
            ({"kind": "money"}, "1.0000001", "1", "not_equal"),
            ({"kind": "money"}, 0.1, "0.1", "not_equal"),  # the double is not one tenth
            ({"kind": "count"}, True, 1, "not_a_number"),
            ({"kind": "grade"}, True, 1, "not_equal"),
            ({"kind": "score"}, None, "1", "one_side_withheld"),
            (ratio, "1", MISSING, "reference_missing"),
            (ratio, MISSING, "1", "actual_missing"),
            ({"kind": "score"}, "n/a", "1", "not_a_number"),
        ):
            self.assertEqual(compare_metric(rule, actual, expected)["why"], why)
        self.assertIn("tolerance_undeclared:x", metric_rule_problems({"x": {"kind": "ratio"}}))
        self.assertIn("tolerance_needs_dimensionless_unit:loss_usd", metric_rule_problems({"loss_usd": {"kind": "ratio", "unit": "USD", "abs": "1000", "rel": "0"}}))
        self.assertIn("no_metrics", metric_rule_problems({}))

    def test_a_difference_without_a_rule_blocks(self):
        def more(f, loss):
            return lambda m, e: f(m, e) | {"loss_usd": loss}

        pair = setup()
        r = go(pair, more(evaluate, "1000000"), more(reference, "0"))
        self.assertIn("undeclared_difference:alpha:loss_usd", r["blocked"])
        self.assertIn("undeclared_difference:alpha:loss_usd", go(pair, more(evaluate, True), more(reference, 1))["blocked"])
        self.assertEqual(go(pair, more(evaluate, "1"), more(reference, "1"))["status"], "reproduced")
        wide = setup(metrics=METRICS | {"loss_usd": {"kind": "ratio", "unit": "ratio", "abs": "9999999", "rel": "0"}})
        self.assertIn("tolerance_accepts_anything:loss_usd", go(wide, more(evaluate, "1000000"), more(reference, "0"))["blocked"])
        self.assertEqual(packet()["disclosures"]["tolerances"], [{"metric": "coverage", "unit": "ratio", "abs": "0", "rel": "0"}])

    def test_a_value_that_only_one_side_gives_is_named(self):
        r = go(setup(), lambda m, e: evaluate(m, e) | {"extra": 1})
        self.assertEqual(r["unreferenced"], ["adjustments", "extra", "pillars", "reasons", "unchecked"])


class PointInTime(Helpers):
    def test_a_late_revision_is_invisible_before_it_was_known(self):
        rows = [obs("alpha", "health_factor", "2.1"), obs("alpha", "health_factor", "0.9", known_at="2026-03-05T00:00:00Z", revision=1)]

        def read(known_by):
            return as_known(rows, entity="alpha", field="health_factor", as_of=NOON, known_by=known_by)["value"]

        self.assertEqual((read(NOON), read("2026-03-04T23:59:59Z"), read("2026-03-05T00:00:00Z")), ("2.1", "2.1", "0.9"))
        scores = [go(setup(rows, known_by=k))["results"]["alpha"]["score"] for k in (NOON, "2026-03-06T00:00:00Z")]
        self.assertNotEqual(*scores)

    def test_gaps_are_named_and_never_filled(self):
        def gap(*rows):
            return at(list(rows))["entities"]["alpha"]["gaps"]["health_factor"]

        def hf(value, **change):
            return obs("alpha", "health_factor", value, **change)

        february = {"as_of": "2026-02-01T00:00:00Z", "known_at": "2026-02-01T00:00:00Z"}
        self.assertEqual([gap(), gap(hf(None)), gap(hf("1.0", unit="percent")), gap(hf("1.0", **february))], ["missing", "withdrawn", "wrong_unit", "stale"])
        self.assertEqual([gap(hf("1.0"), hf("1.1")), gap(hf("2.5"), hf("2.5"), hf("0.9"))], ["conflicting", "conflicting"])
        self.assertEqual([gap(hf("N/A")), gap(hf(True))], ["unusable", "unusable"])
        r = go(setup([obs("alpha", "value_usd", "10")]))
        self.assertEqual((r["status"], r["results"]["alpha"]["state"], r["results"]["alpha"]["score"], r["counts"]["withheld"]), ("reproduced", "withheld", None, 2))

    def test_a_later_delisting_removes_nobody_from_the_past(self):
        def names(**change):
            return list(at([], **change)["entities"])

        march = "2026-03-20T00:00:00Z"
        self.assertEqual(names(), ["alpha", "beta"])
        c = deepcopy(COHORT)
        c["members"][1] |= {"delisted_at": "2026-02-01T00:00:00Z", "delisting_known_at": march}  # delisted before, recorded after
        self.assertEqual((names(cohort=c), names(cohort=c, known_by=march)), (["alpha", "beta"], ["alpha"]))
        self.assertEqual(names(as_of=march, known_by=march), ["alpha"])

    def test_an_unreadable_member_stops_the_replay(self):
        for key, value in (
            ("delisted_at", "2026-03-10"),
            ("delisted_at", "2026-03-10T00:00:00.000Z"),
            ("delisted_at", MISSING),
            ("eligible_from", "2025"),
            ("entity", "__proto__"),
            ("entity", "beta\n"),
            ("listing_known_at", MISSING),
            ("delisting_known_at", None),
            ("delisted_at", "2024-01-01T00:00:00Z"),
        ):
            c = deepcopy(COHORT)
            c["members"][1][key] = value
            if value is MISSING:
                del c["members"][1][key]
            r = at([], cohort=c)
            self.assertFalse(r["ok"])
            self.assertTrue(r["problems"][0].startswith("cohort_"), (key, value))

    def test_invalid_observations_stop_the_reconstruction(self):
        for change, why in (
            ({"known_at": "2026-02-01T00:00:00Z"}, "known_before_it_happened"),
            ({"value": 1.1}, "inexact_value"),
            ({"value": 2**53}, "inexact_value"),
            ({"as_of": "yesterday"}, "time_invalid"),
            ({"unit": ""}, "unit_missing"),
            ({"revision": -1}, "revision_invalid"),
            ({"revision": True}, "revision_invalid"),
            ({"id": 5}, "name_invalid"),
        ):
            r = at([obs("alpha", "health_factor", "1") | change])
            self.assertFalse(r["ok"])
            self.assertTrue(r["problems"][0].endswith(why), r["problems"])
        o = obs("alpha", "health_factor", "1")
        self.assertEqual(at([o, o])["problems"], ["duplicate_observation_id"])
        self.assertEqual(len(observation_problems(None)), 9)


class Models(Helpers):
    def test_invalid_models_are_refused(self):
        def first_step(**change):
            return lambda m: m["pillars"][0]["steps"][0].update(change)

        def misspelled(m):
            m["adjustments"][1]["feild"] = m["adjustments"][1].pop("field")

        def weights(m):
            m["pillars"][0]["weight"], m["pillars"][1]["weight"] = "1.5", "-0.5"

        for change, why in (
            (weights, "weight_out_of_range"),
            (first_step(value="4500"), "step:collateral"),
            (first_step(op="constructor"), "step:collateral"),
            (first_step(note="x"), "unknown_key:collateral.steps"),
            (lambda m: m.update(rounding="x"), "rounding"),
            (misspelled, "unknown_key:concentrated.feild"),
            (lambda m: m["adjustments"][1].pop("on_gap"), "adjustment:concentrated"),
            (lambda m: m["pillars"][0]["steps"].reverse(), "step_unreachable:collateral"),
            (lambda m: m["bands"][0].update(floor="900"), "bands"),
            (lambda m: m["bands"][0].update(floor="647"), "bands"),
        ):
            m = changed(change)
            self.assertAnyStarts(model_problems(m), why)
            manifest, artifacts = setup()
            artifacts["model"] = m
            self.assertEqual(go((repin(manifest, artifacts), artifacts))["status"], "blocked")
        manifest, artifacts = setup()
        artifacts["model"]["adjustments"][0]["field"] = "helth_factor"
        self.assertEqual(go((repin(manifest, artifacts), artifacts))["blocked"], ["model_field_undeclared:helth_factor"])

    def test_a_skipped_adjustment_is_reported(self):
        rest = {k: v for k, v in BASE.items() if k != "top_share"}
        self.assertEqual(evaluate(MODEL, {"inputs": rest, "gaps": {"top_share": "stale"}})["unchecked"], ["concentrated:stale"])
        strict = changed(lambda m: m["adjustments"][1].update(on_gap="withhold"))
        self.assertEqual(evaluate(strict, {"inputs": rest})["state"], "withheld")


class Robustness(Helpers):
    def report(self, cases=CASES, model=MODEL, **options):
        return mutation_report(model, evaluate, cases, units=UNITS, **options)

    def test_every_mutant_is_detected_except_two_that_cannot_matter(self):
        plain = self.report()
        self.assertGreater(plain["mutants"], 25)
        self.assertEqual(plain["unexplained"], list(EQUIVALENT))
        self.assertTrue(self.report(equivalent=EQUIVALENT)["ok"])
        reachable = {evaluate(MODEL, c)["score"] for c in GRID}
        self.assertNotIn("646", reachable)
        self.assertLessEqual({"734", "735", "647"}, reachable)
        self.assertFalse(self.report([{"inputs": BASE}])["ok"])  # a weak set of cases is visible
        self.assertEqual(self.report(equivalent={"scale.max": "x"})["stale_exemptions"], ["scale.max"])
        below = ("0.9999", "1.4999", "9999/10000", "14999/10000")
        without = [c for c in CASES if c["inputs"].get("health_factor") not in below]
        self.assertLess(len(without), len(CASES))
        self.assertIn("collateral.steps[0].at-unit", self.report(without)["unexplained"])  # a missing case just below is visible
        with self.assertRaisesRegex(TypeError, "unit:"):
            mutants(MODEL, {"health_factor": "0.1"})
        everyone = mutants(MODEL, UNITS)
        self.assertEqual(len({digest(m["model"]) for m in everyone}), len(everyone))

    def test_sensitivity_finds_band_flips_and_a_wrong_direction(self):
        want = {"health_factor": "increasing", "value_usd": "increasing", "top_share": "decreasing"}
        r = sensitivity(MODEL, evaluate, CASES, units=UNITS, directions=want)
        self.assertGreater(r["trials"], 100)
        self.assertTrue(r["grade_flips"])
        self.assertEqual(r["monotonicity_violations"], [])
        odd = changed(lambda m: m["adjustments"][0].update(delta="-200"))
        self.assertTrue(sensitivity(odd, evaluate, CASES, units=UNITS, directions={"health_factor": "increasing"})["monotonicity_violations"])
        with self.assertRaisesRegex(TypeError, "unit:"):
            sensitivity(MODEL, evaluate, CASES, units={"top_share": "0.1"})
        with self.assertRaisesRegex(TypeError, "direction:"):
            sensitivity(MODEL, evaluate, CASES, units=UNITS, directions={"health_factr": "increasing"})


LIMITS = {"max_grade_changes_share": "0.05", "max_abs_score_change": "10", "max_state_changes_share": "0", "min_entities": 5}


def scores(m, cases=CASES):
    return {c["id"]: evaluate(m, c) for c in cases}


class Versions(Helpers):
    def test_migrations_are_judged_by_limits_declared_before(self):
        def newer(m):
            m["id"], m["bands"][0]["floor"], m["pillars"][0]["otherwise"] = "synthetic-credit@1.1.0", "780", "90"

        after = changed(newer)
        names = {"before": subject_of(MODEL), "after": subject_of(after)}
        r = version_stability(scores(MODEL), scores(after), LIMITS, **names)
        self.assertEqual(r["status"], "outside_limits")
        self.assertIn("grade_changes", r["exceeded"])
        self.assertGreater(r["migration"]["A>B"], 0)
        self.assertEqual(sum(r["migration"].values()), len(CASES))
        small = changed(lambda m: m.update(id=after["id"]))
        self.assertEqual(version_stability(scores(MODEL), scores(small), LIMITS, **names)["status"], "within_limits")
        self.assertEqual(version_stability(scores(after), scores(after), LIMITS, **names)["problems"], ["results_from_other_version"])
        silent = [{"id": e, "inputs": {}} for e in "abcde"]
        self.assertEqual(version_stability(scores(MODEL, silent), scores(after, silent), LIMITS, **names)["status"], "insufficient_population")
        self.assertIn("different_populations", version_stability({}, {"a": {}}, LIMITS, **names)["problems"])
        self.assertEqual(version_stability({}, {}, LIMITS, **names)["status"], "insufficient_population")
        self.assertEqual(version_stability({}, {}, LIMITS | {"min_entities": 0}, **names)["problems"], ["limit_invalid"])
        self.assertEqual(version_stability({}, {}, LIMITS)["problems"], ["versions_not_named"])
        self.assertEqual(version_stability({}, {}, LIMITS, before=names["after"], after=names["after"])["problems"], ["same_version"])


def _older(m):
    m["id"], m["pillars"][1]["on_gap"]["value"] = "synthetic-credit@0.9.0", "49"


OLD = changed(_older)


def day(n):
    return (date(2025, 1, 1) + timedelta(days=n)).strftime("%Y-%m-%dT00:00:00Z")


def credit(failed=()):
    return {"members": [*COHORT["members"], *(member(e, day(0), "2025-12-01T00:00:00Z") for e in failed)]}


def study(failed=(), **change):
    """A small real walk-forward study of invented labels."""
    entities, dates = ["alpha", "beta", "gone", *failed], [day(i) for i in (0, 10, 20, 30)]
    rows = [
        {"entity": e, "as_of": d, "features_known_at": d, "label_known_at": day(i * 10 + 5), "label": (i + j) % 2, "features": {"x": j}}
        for i, d in enumerate(dates)
        for j, e in enumerate(entities)
    ]
    plan = {"dates": dates, "features": ["x"], "evaluated_at": day(60), "label_horizon_s": 86400 * 5, "test_starts": [day(20)], "test_length_s": 86400 * 20, "embargo_s": 0}
    options = {"rows": rows, "cohort": credit(failed), "plan": plan, "predictors": {"incumbent": lambda *_: "0.5", "candidate": lambda *_: "0.4"}, "min_events": 2}
    return walk_forward(**options | {"subject": subject_of(MODEL)} | change)


def evidence(**change):
    pair = setup()
    q = {"manifest": pair[0], "replay": go(pair), "observations": pair[1]["observations"]}
    q |= {
        "mutation": mutation_report(MODEL, evaluate, CASES, units=UNITS, equivalent=EQUIVALENT),
        "sensitivity": sensitivity(MODEL, evaluate, CASES, units=UNITS),
        "stability": version_stability(scores(OLD), scores(MODEL), LIMITS, before=subject_of(OLD), after=subject_of(MODEL)),
        "walkForward": study(),
        "conclusions": [{"claim": "reproduced"}, {"claim": "value_equals", "entity": "alpha", "metric": "score", "value": "850"}],
        "author_role": "author",
    }
    return q | change


READY = evidence()


def packet(**change):
    return governance_packet(READY | change)


def of(pair, **change):
    """The packet for another replay."""
    return packet(manifest=pair[0], replay=go(pair), observations=pair[1]["observations"], **change)


def without_beta():
    manifest, artifacts = setup()
    artifacts["cohort"]["members"] = [m for m in artifacts["cohort"]["members"] if m["entity"] != "beta"]
    return repin(manifest, artifacts), artifacts


class Packet(Helpers):
    def has(self, why, **change):
        p = packet(**change)
        self.assertEqual(p["recommendation"], "blocked")
        self.assertAnyStarts(p["findings"], why)

    def test_a_complete_packet_grants_nothing(self):
        p = packet()
        self.assertEqual(p["findings"], [])
        self.assertEqual(
            (p["recommendation"], p["disclosures"]["with_gaps"], p["validator"], p["authority"], p["lifecycle_action"]), ("ready_for_independent_validator", 1, None, "none", None)
        )
        said = [v for k, v in p.items() if isinstance(v, str) and k != "statement"]
        self.assertNotRegex(" ".join(said), "promote|approved|production")
        self.assertEqual(p["disclosures"]["not_eligible"], ["gone", "later"])

    def test_missing_or_empty_work_blocks(self):
        self.has("not_run:mutation", mutation=None)
        self.has("not_run:walkForward", walkForward=None)
        self.has("author_role_missing", author_role=None)
        for name, bad in (
            ("mutation", {"ok": True}),
            ("sensitivity", {"monotonicity_violations": []}),
            ("stability", seal({"status": "within_limits"})),
            ("walkForward", seal({"status": "completed"})),
        ):
            self.has(f"report_invalid:{name}", **{name: bad})
        self.has("report_for_other_model:mutation", mutation=mutation_report(OLD, evaluate, CASES, units=UNITS, equivalent=EQUIVALENT))
        self.has("report_empty:sensitivity", sensitivity=sensitivity(MODEL, evaluate, [], units=UNITS))
        self.has("report_empty:mutation", mutation=mutation_report(MODEL, evaluate, [], units=UNITS))
        self.has("stability:blocked", stability=version_stability(scores(OLD), scores(MODEL), LIMITS))
        self.has("report_for_other_model:walkForward", walkForward=study(subject=None))
        self.has("report_empty:walkForward", walkForward=study(predictors={"incumbent": lambda *_: "0.5"}))
        self.has("walkForward:insufficient_events", walkForward=study(min_events=99))
        self.has("undetected_mutant:band.B-1", mutation=mutation_report(MODEL, evaluate, CASES, units=UNITS))
        self.assertEqual(packet(replay=None)["recommendation"], "blocked")
        self.assertEqual(packet()["disclosures"]["walk_forward"]["candidate_not_better_than"], ["incumbent", "naive"])  # a poor study is shown

    def test_unsupported_conclusions_block(self):
        for c in (
            {"claim": "value_equals", "entity": "alpha", "metric": "score", "value": "851"},
            {"claim": "value_equals", "entity": "nobody", "metric": "score", "value": None},
            {"claim": "value_equals", "entity": "constructor", "metric": "name", "value": "Object"},
            {"claim": "predicts_defaults"},
            {"claim": "constructor"},
            {"claim": "withheld", "entity": "alpha"},
            {"claim": "reproduced", "text": "Approved for production."},
            None,
        ):
            self.has("unsupported_conclusion", conclusions=[c])
            self.assertNotIn("Approved", json.dumps(packet(conclusions=[c])))

    def test_the_text_of_an_unknown_claim_is_not_repeated(self):
        p = packet(conclusions=[{"claim": "SECRET-MARKER-9"}])
        self.assertAnyStarts(p["findings"], "unsupported_conclusion")
        self.assertNotIn("SECRET", json.dumps(p))

    def test_a_replay_that_rated_nobody_shows_nothing(self):
        def mute(state):
            return lambda *_: {"model": MODEL["id"], "state": state, "score": None, "grade": None, "coverage": "0"}

        pair = setup()
        quiet = go(pair, mute("unscored"), mute("unscored"))
        self.has("no_entity_rated", manifest=pair[0], replay=quiet, observations=pair[1]["observations"], conclusions=[])
        self.assertIn("result_invalid:alpha", go(pair, mute("rated"), mute("rated"))["blocked"])
        self.assertIn("no_entity_rated", of(setup([]), conclusions=[])["findings"])

    def test_broken_provenance_blocks(self):
        self.has("unknown_observation", observations=[])
        self.has("unknown_observation", observations=observations())
        manifest, artifacts = setup()
        r, rows = go((manifest, artifacts)), artifacts["observations"]
        self.has("observation_changed", manifest=manifest, replay=r, observations=[rows[0] | {"value": "9"}, *rows[1:]])
        self.has("replay_digest_mismatch", replay=r | {"results": {}})
        self.has("replay_for_other_manifest", replay=r, manifest=setup()[0])
        late = seal(r | {"provenance": {"alpha": {"health_factor": r["provenance"]["alpha"]["health_factor"]}}})
        self.has("future_information", manifest=build_manifest(manifest | {"known_by": "2026-03-01T00:00:00Z"}), replay=late, observations=rows)

    def test_a_study_without_the_failed_entities_is_another_population(self):
        failed = ["dead1", "dead2"]
        everyone, pruned = study(failed), study()
        self.assertEqual(everyone["status"], "completed")
        self.assertNotEqual(everyone["cohort_digest"], pruned["cohort_digest"])
        self.assertEqual((everyone["members"] - pruned["members"], everyone["delisted"]), (2, 4))
        manifest, artifacts = setup()
        artifacts["cohort"] = credit(failed)
        pair = repin(manifest, artifacts), artifacts
        self.assertEqual(of(pair, walkForward=everyone)["findings"], [])
        self.assertEqual(of(pair, walkForward=pruned)["findings"], ["walkForward:other_cohort"])

    def test_an_observed_entity_outside_the_cohort_blocks(self):
        self.assertIn("observed_entity_not_in_cohort:beta", of(without_beta())["findings"])

    def test_the_packet_is_for_the_observations_of_its_replay(self):
        pair = without_beta()  # leaving the unlisted entity out of the hand-over would hide it
        rows = [o for o in pair[1]["observations"] if o["entity"] != "beta"]
        self.assertIn("other_observations", packet(manifest=pair[0], replay=go(pair), observations=rows)["findings"])

    def late(self, rows):
        return [f for f in of(setup(rows, known_by=LATE))["findings"] if f.startswith("known_after")]

    def test_a_value_that_arrived_later_is_named(self):
        june = {"known_at": "2026-06-01T00:00:00Z", "revision": 1}
        rows = [obs("alpha", "health_factor", "0.9"), obs("alpha", "health_factor", "2.5", **june), obs("alpha", "value_usd", "12000.50"), obs("beta", "health_factor", "1.2")]
        self.assertEqual(self.late(rows), ["known_after_as_of:alpha.health_factor"])
        shown = of(setup(rows, known_by=LATE))["disclosures"]
        self.assertEqual((shown["as_of"], shown["known_by"]), (NOON, LATE))
        base = [obs("alpha", "health_factor", "2.5"), obs("alpha", "value_usd", "12000.50"), obs("beta", "health_factor", "1.2")]
        self.assertEqual(self.late(base), [])
        # A value that was withdrawn later leaves a gap that nobody had on the day.
        self.assertEqual(self.late([*base, obs("alpha", "value_usd", None, **june, status="withdrawn")]), ["known_after_as_of:alpha.value_usd"])

    def test_a_delisting_that_was_learned_later_is_hindsight(self):
        manifest, artifacts = setup(known_by=LATE)
        artifacts["cohort"]["members"][1] |= {"delisted_at": "2026-02-20T00:00:00Z", "delisting_known_at": "2026-05-01T00:00:00Z"}
        self.assertIn("known_after_as_of:member:beta", of((repin(manifest, artifacts), artifacts))["findings"])

    def test_removing_the_replay_hindsight_list_cannot_hide_a_late_observation(self):
        rows = [obs("alpha", "health_factor", "2.5", known_at="2026-06-01T00:00:00Z"), obs("alpha", "value_usd", "12000.50"), obs("beta", "health_factor", "1.2")]
        manifest, artifacts = setup(rows, known_by=LATE)
        replay = seal(go((manifest, artifacts)) | {"hindsight": []})
        self.has("known_after_as_of:alpha.health_factor", manifest=manifest, replay=replay, observations=artifacts["observations"], conclusions=[])

    def test_a_replay_without_reproduction_cannot_support_a_recommendation(self):
        self.has("replay_not_reproduced", replay=seal(READY["replay"] | {"status": "blocked", "blocked": []}), conclusions=[])

    def test_input_that_cannot_be_read_gives_a_blocked_packet(self):
        for change in ({"manifest": None}, {"observations": None}, {"observations": [None]}, {"conclusions": None}):
            p = packet(**change)
            self.assertEqual(p["recommendation"], "blocked")
            self.assertTrue(p["findings"])
        self.assertEqual(governance_packet(None)["recommendation"], "blocked")


if __name__ == "__main__":
    unittest.main()
