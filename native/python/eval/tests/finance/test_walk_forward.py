import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

from dsi_eval.finance.walk_forward import auc, brier, folds, row_problems, survivorship_gaps, walk_forward
from tests.finance.fixtures import member

DAY = 86_400


def iso(n):
    return (date(2025, 1, 1) + timedelta(days=n)).strftime("%Y-%m-%dT00:00:00Z")


# Twenty invented entities seen every 10 days. Labels are known 30 days later.
NAMES = [f"e{i:02d}" for i in range(20)]
COHORT = {"members": [member(e, iso(0), iso(95) if i == 3 else None) for i, e in enumerate(NAMES)]}
DATES = [iso(d) for d in range(0, 200, 10)]
PLAN = {
    "dates": DATES,
    "features": ["risk"],
    "evaluated_at": iso(400),
    "label_horizon_s": 30 * DAY,
    "test_starts": [iso(100), iso(150)],
    "test_length_s": 50 * DAY,
    "embargo_s": 5 * DAY,
}


def happens(i, d):
    return int((i * 7 + d // 10) % (2 if d >= 150 else 5) == 0)


def make():
    rows = []
    for d in range(0, 200, 10):
        for i, e in enumerate(NAMES):
            if i == 3 and d >= 95:
                continue
            row = {"entity": e, "as_of": iso(d), "features_known_at": iso(d), "label_known_at": iso(d + 30), "label": happens(i, d)}
            rows.append(row | {"window": "stress" if d >= 150 else "quiet", "features": {"risk": i}})
    return rows


def incumbent(*_):
    return "0.2"


def study(**change):
    options = {"rows": make(), "cohort": COHORT, "plan": PLAN, "predictors": {"incumbent": incumbent}, "min_events": 5}
    return walk_forward(**options | change)


def split(rows, **change):
    return folds(rows, **{k: PLAN[k] for k in ("test_starts", "test_length_s", "embargo_s")} | change)


class WalkForward(unittest.TestCase):
    def test_training_uses_only_labels_known_before_the_window(self):
        rows = make()
        f = split(rows)[0]
        self.assertTrue(f.train and f.embargoed)
        self.assertLessEqual(max(r["label_known_at"] for r in f.train), iso(95))
        self.assertEqual(len(f.train) + f.embargoed, sum(r["as_of"] < iso(100) for r in rows))
        self.assertGreater(len(split(rows, embargo_s=0)[0].train), len(f.train))
        # A label that is known exactly one embargo before the window is still used, and one second later it is not.
        newest = [max(r["label_known_at"] for r in split(rows, embargo_s=e)[0].train) for e in (10 * DAY, 10 * DAY + 1)]
        self.assertEqual(newest, [iso(90), iso(80)])
        for bad in ({"embargo_s": None}, {"embargo_s": True}, {"test_starts": [iso(100), iso(120)]}, {"test_starts": []}, {"test_length_s": 0}):
            with self.assertRaises(TypeError):
                split(rows, **bad)

    def test_rows_with_impossible_times_are_refused(self):
        rows = make()

        def first(*bad):
            return row_problems(list(bad), iso(400), 30 * DAY)[0].split(":")[0]

        self.assertEqual((row_problems(rows, iso(400), 30 * DAY), survivorship_gaps(rows, COHORT, DATES)), ([], []))
        self.assertEqual(first(rows[0] | {"features_known_at": iso(1)}), "future_feature")
        self.assertEqual(first(rows[0] | {"label_known_at": iso(0)}), "label_time_invalid")
        self.assertEqual(first(rows[0], rows[0]), "duplicate_row")
        self.assertEqual(first(rows[0] | {"label": True}), "label_invalid")
        self.assertEqual(first(rows[0] | {"features": None}), "features_missing")
        survivors = [r for r in rows if r["entity"] != "e03"]
        self.assertEqual(len(survivorship_gaps(survivors, COHORT, DATES)), 10)
        self.assertEqual(study(rows=survivors)["status"], "blocked")
        self.assertIn("incumbent_baseline_missing", study(predictors={"candidate": incumbent})["problems"])

    def test_quiet_and_stress_windows_are_reported_apart(self):
        def perfect(_, row):
            seen = datetime.fromisoformat(row["as_of"]).astimezone(UTC).date()
            return str(happens(row["features"]["risk"], (seen - date(2025, 1, 1)).days))

        r = study(predictors={"incumbent": incumbent, "perfect": perfect})
        self.assertEqual((r["status"], list(r["windows"])), ("completed", ["quiet", "stress"]))
        for w in (r["overall"], *r["windows"].values()):
            self.assertEqual((w["status"], list(w["metrics"])), ("measured", ["incumbent", "naive", "perfect"]))
            self.assertEqual(w["metrics"]["perfect"], {"brier": "0.000000", "auc": "1.000000"})
            self.assertEqual(w["metrics"]["incumbent"]["auc"], "0.500000")
        quiet, stress = (float(r["windows"][w]["metrics"]["incumbent"]["brier"]) for w in ("quiet", "stress"))
        self.assertGreater(stress, quiet)

    def test_a_predictor_sees_nothing_about_the_label(self):
        def nosy(train, row):
            self.assertEqual((list(row), list(train[0])), (["entity", "as_of", "features"], ["entity", "as_of", "features", "label"]))
            row["features"]["risk"] = train[0]["label"] = None  # it gets copies
            return "0.1"

        before = make()
        self.assertEqual(study(rows=before, predictors={"incumbent": nosy}, min_events=1)["status"], "completed")
        self.assertEqual(before, make())

    def test_missing_dates_labels_or_members_block(self):
        rows = make()

        def why(**change):
            return study(**{"rows": rows} | change)["problems"]

        def starts(found, text):
            self.assertTrue(any(x.startswith(text) for x in found), text)

        self.assertEqual(why(), [])
        self.assertIn(f"survivorship:missing:e00@{iso(110)}", why(rows=[r for r in rows if r["as_of"] != iso(110)]))
        self.assertIn("survivorship:dates_undeclared", why(plan=PLAN | {"dates": None}))
        self.assertIn(f"survivorship:not_in_cohort:stranger@{iso(0)}", why(rows=[*rows, rows[0] | {"entity": "stranger"}]))
        self.assertIn(f"survivorship:undeclared_date:{iso(1)}", why(rows=[*rows, rows[0] | {"as_of": iso(1), "features_known_at": iso(1)}]))
        self.assertIn(f"label_overdue:e05@{iso(0)}", why(rows=[r | {"label": None} if r["entity"] == "e05" else r for r in rows]))
        starts(why(plan=PLAN | {"evaluated_at": iso(150)}), "label_from_the_future")
        starts(why(rows=[r | {"label": None, "label_known_at": "2099-01-01T00:00:00Z"} if r["label"] else r for r in rows]), "label_after_horizon")
        self.assertIn("label_horizon_undeclared", why(plan=PLAN | {"label_horizon_s": None}))
        broken = deepcopy(COHORT)
        broken["members"][3]["delisted_at"] = "2025-04-06"
        self.assertIn("survivorship:cohort_interval_invalid:e03", why(cohort=broken, rows=[r for r in rows if r["entity"] != "e03"]))
        self.assertIn("reserved_predictor_name:naive", why(predictors={"incumbent": incumbent, "naive": incumbent}))
        for bad in ("-7", "1.01", None, 0.5, "high"):
            self.assertEqual(why(predictors={"incumbent": lambda *_, bad=bad: bad}), ["probability_invalid:incumbent"])
        self.assertIn("feature_missing:none", why(plan=PLAN | {"features": ["risk", "none"]}))
        self.assertIn("min_events_undeclared", why(min_events=None))

    def test_a_constant_baseline_has_no_ranking_skill(self):
        self.assertEqual(study()["overall"]["metrics"]["naive"]["auc"], "0.500000")

    def test_too_few_events_or_a_missing_class_gives_no_number(self):
        r = study(rows=[x | {"label": 0} for x in make()], min_events=1)
        self.assertEqual((r["overall"]["status"], r["overall"]["metrics"]), ("insufficient_events", None))
        unknown = [x | {"label": None} if x["label_known_at"] > iso(125) else x for x in make()]
        self.assertEqual(study(rows=unknown, plan=PLAN | {"evaluated_at": iso(125)}, min_events=1)["status"], "no_usable_fold")
        self.assertIsNone(auc([("0.1", 1)]))
        self.assertEqual(str(auc([("0.1", 1), ("0.1", 0), ("0.05", 0)])), "3/4")
        self.assertIsNone(auc([("0.9", 1, 0), ("0.1", 0, 1)]))  # never across two folds
        self.assertEqual(str(brier([("0.5", 1), ("0", 0)])), "1/8")
