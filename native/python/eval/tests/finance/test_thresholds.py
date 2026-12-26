import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from dsi_eval.core.canonical import digest, loads
from dsi_eval.core.errors import ROOT
from dsi_eval.finance import upstream
from dsi_eval.finance.thresholds import product as pinned
from dsi_eval.finance.thresholds.check import PILLAR_VALUES, base_scores, coverages, pillar_ties, scores_near_80, threshold_counts
from dsi_eval.finance.thresholds.reference import PENALTY, WEIGHTS, base_score, portfolio_pillar, size_band, spread_band, units_to_exceed
from dsi_eval.finance.thresholds.scenarios import SCENARIOS, changed_under_one_version, minimal_ties, run_scenarios, version_migrations
from tests import legacy

CLONE = os.environ.get("DSI_WEBSITE_REPO")
FOLDER = "src/validation/thresholds/"


def cents(p):
    if not p["success"]:
        return 0, 100
    total, tokens = round(p["portfolioFiat"] * 100), p["chains"][0]["tokens"]
    return (round(tokens[0]["valueFiat"] * 100) if tokens else total), total


class Stub:
    """An exact product, made from the reference. It is a stub: it proves the checks and nothing about the website."""

    def __init__(self, pillar=None, penalty=None, coverage=None):
        self.pillar, self.penalty, self.coverage = pillar, penalty, coverage

    def pillar_portfolio_health(self, p):
        return self.pillar(p) if self.pillar else portfolio_pillar(*cents(p), p["activeChains"])

    def coverage_of(self, pillars):
        return self.coverage or sum(WEIGHTS[k] for k in pillars) / 100

    def compute_wallet_score(self, read, *, model, now_ms):
        top, total = cents(read["portfolio"])
        value = self.pillar_portfolio_health(read["portfolio"]) if read["portfolio"]["success"] else portfolio_pillar(0, 100, 1)
        fined = (self.penalty or PENALTY[model])(top, total)
        adjustments = [{"name": "over_concentrated"}] if fined else []
        return {"score": base_score([50, value, 50, 50, 50]) - (50 if fined else 0), "adjustments": adjustments, "pillars": {"portfolio_health": {"value": value}}}


def binary(p):
    """The same rule in doubles, as a product would write it."""
    whole = p["portfolioFiat"]
    share = p["chains"][0]["tokens"][0]["valueFiat"] / whole
    spread = next((v for limit, v in ((0.95, 20), (0.8, 45), (0.6, 65), (0.4, 80)) if share > limit), 95)
    size = next((v for limit, v in ((50, 10), (250, 35), (1000, 60), (10000, 80)) if whole < limit), 95)
    return (spread + size + 1) // 2


class Thresholds(unittest.TestCase):
    def test_hand_worked_expectations(self):
        shares = [(79, 100), (80, 100), (8001, 10000), (95, 100), (9501, 10000), (100, 100), (40, 100), (4001, 10000), (60, 100)]
        self.assertEqual([spread_band(*s) for s in shares], [65, 65, 45, 45, 20, 20, 95, 80, 80])
        self.assertEqual([base_score(v) for v in ([50] * 5, [0] * 5, [95, 100, 100, 100, 100])], [575, 300, 840])  # 300 + 5.5 x 98.25 = 840.375
        self.assertEqual((portfolio_pillar(1, 1_000_000, 3), portfolio_pillar(81, 100, 1)), (100, 28))  # capped, and 27.5 goes up
        old, new = PENALTY["2026.11"], PENALTY["2026.12"]
        self.assertEqual([old(8004, 10000), old(8005, 10000), new(8000, 10000), new(80001, 100000)], [False, True, False, True])
        self.assertEqual([units_to_exceed([1, 1, 1], 1, 3), units_to_exceed([1, 1], 1, 2), units_to_exceed([3, 1, 1], 1, 2), units_to_exceed([], 1, 2)], [2, 2, 1, None])

    def test_binary_division_differs_on_ties_only(self):
        for r in pillar_ties(Stub(), max_cents=100_000)["limits"].values():
            self.assertEqual((r["wrong_on_tie"], r["wrong_beside"]), (0, 0))
        found = pillar_ties(Stub(binary), max_cents=100_000)
        limits = found["limits"]
        self.assertTrue(0 < limits["80"]["wrong_on_tie"] < limits["95"]["wrong_on_tie"])
        self.assertEqual({r["wrong_beside"] for r in limits.values()}, {0})
        self.assertEqual(len(found["examples"]), 5)

    def test_a_wrong_limit_weight_or_rounding_is_found(self):
        def shifted(p):
            top, total = cents(p)
            return portfolio_pillar(top - 1, total, 1)

        self.assertGreater(pillar_ties(Stub(shifted), max_cents=100_000)["limits"]["60"]["wrong_beside"], 0)
        right = base_scores(lambda *v: base_score(v))
        self.assertEqual(right["wrong"], 0)
        self.assertGreater(right["cases"], 90_000)
        self.assertGreater(base_scores(lambda a, b, c, d, e: int(300 + (0.35 * a + 0.25 * b + 0.15 * c + 0.1 * d + 0.15 * e) * 5.5))["wrong"], 0)
        self.assertGreater(base_scores(lambda a, b, c, d, e: base_score([a, b, d, c, e]))["wrong"], 0)
        self.assertEqual(coverages(Stub()), {"cases": 32, "wrong": 0})
        self.assertGreater(coverages(Stub(coverage=1))["wrong"], 0)

    def test_each_version_is_judged_by_its_own_rule(self):
        def kinds(p, model, totals=(10_000, 700_000)):
            return scores_near_80(p, model, totals=totals)["kinds"]

        for model in PENALTY:
            for k in kinds(Stub(), model).values():
                self.assertEqual((k["wrong_pillar"], k["wrong_penalty"], k["wrong_score"]), (0, 0, 0))
        self.assertEqual([kinds(Stub(), m)["at_80_04"]["pillar_and_penalty_disagree"] for m in PENALTY], [2, 0])
        self.assertEqual(
            {k: v["pillar_and_penalty_disagree"] for k, v in kinds(Stub(), "2026.12", [10_000]).items()},
            dict.fromkeys(("at_80_00", "one_cent_above_80", "at_80_04", "at_80_05", "at_80_06"), 0),
        )
        tops = []
        kinds(Stub(penalty=lambda top, total: bool(tops.append((top, total)))), "2026.12", [10_000, 150])  # a share that is not a whole cent is left out
        self.assertEqual(tops, [(8000, 10_000), (8001, 10_000), (8004, 10_000), (8005, 10_000), (8006, 10_000), (120, 150), (121, 150)])
        self.assertEqual((PILLAR_VALUES["ph"][:5], PILLAR_VALUES["ph"][-1]), ([15, 20, 25, 28, 33], 100))
        swapped = kinds(Stub(penalty=PENALTY["2026.11"]), "2026.12")
        self.assertEqual((swapped["at_80_04"]["wrong_penalty"], swapped["at_80_04"]["max_points"], swapped["at_80_06"]["wrong_penalty"]), (2, 50, 0))

    def test_threshold_counts(self):
        def right(weights, share):
            return units_to_exceed([round(w * 100) for w in weights], 1, round(1 / share))

        def floating(weights, share):
            ordered, running = sorted(weights, reverse=True), 0.0
            whole = 0.0
            for w in ordered:
                whole += w
            for i, w in enumerate(ordered, 1):
                running += w
                if running / whole > share:
                    return i
            return None

        exact, off = (threshold_counts(f, seed="t", n=200) for f in (right, floating))
        self.assertEqual((exact["equal_weights"], exact["random_weights"]), ({"cases": 4720, "wrong": 0}, {"cases": 200, "wrong": 0}))
        self.assertGreater(off["equal_weights"]["wrong"], 0)
        self.assertEqual(off["random_weights"]["wrong"], 0)

    def test_the_scenarios_show_a_change_of_version_and_one_without(self):
        rows = run_scenarios(Stub())

        def of(name):
            return [r["score"] for r in rows if r["id"] == name]

        self.assertEqual(len(rows), 2 * len(SCENARIOS))
        self.assertTrue(all(r["agrees"] for r in rows if r["exact"] is not None))
        self.assertEqual([of("at-80"), of("above-80"), of("above-80.05")], [[575, 575], [561, 511], [511, 511]])
        self.assertEqual([of("revision-on-the-day"), of("revision-after-the-correction")], [[575, 575], [511, 511]])  # a correction does not reach back
        self.assertEqual([m["id"] for m in version_migrations(rows)], ["above-80", "huge-above-80"])
        self.assertEqual(changed_under_one_version(rows, rows), [])
        later = [r | {"score": r["score"] - 58} if (r["id"], r["model"]) == ("at-80", "2026.11") else r for r in rows]
        self.assertEqual(changed_under_one_version(rows, later), [{"id": "at-80", "model": "2026.11", "before": 575, "after": 517}])

    def test_the_smallest_wrong_tie_is_found(self):
        self.assertEqual(set(minimal_ties(Stub(), max_cents=10_000).values()), {None})

        def off(p):
            top, total = cents(p)
            return portfolio_pillar(top + (total >= 60), total, 1)

        self.assertEqual(minimal_ties(Stub(off), max_cents=10_000)["80"], {"top_cents": 48, "total_cents": 60, "pillar": 28, "exact": 38})

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_the_rules_are_those_of_the_old_code(self):
        def call(name, *args, **more):
            return {"module": FOLDER + "reference.mjs", "export": name, "args": list(args)} | more

        amounts = [
            (top, total)
            for total in (20, 60, 100, 4_999, 5_000, 24_999, 25_000, 99_999, 100_000, 999_999, 1_000_000, 2_000_000)
            for top in range(0, total + 1, max(1, total // 40))
        ]
        calls, want = [], []
        for top, total in amounts:
            calls += [call("spreadBand", top, total), call("sizeBand", total), *(call("portfolioPillar", top, total, c) for c in (1, 2, 3))]
            want += [spread_band(top, total), size_band(total), *(portfolio_pillar(top, total, c) for c in (1, 2, 3))]
            calls += [{"module": FOLDER + "reference.mjs", "export": "PENALTY", "then": [[m, [top, total]]]} for m in PENALTY]
            want += [PENALTY[m](top, total) for m in PENALTY]
        for v in range(101):
            calls += [call("baseScore", [v, 100 - v, 50, v, 7]), call("unitsToExceed", [v, 1, 5, 9], 1, 3)]
            want += [base_score([v, 100 - v, 50, v, 7]), units_to_exceed([v, 1, 5, 9], 1, 3)]
        self.assertEqual([r["ok"] for r in legacy.call(calls)], want)
        old = legacy.call([{"module": FOLDER + "scenarios.mjs", "export": "SCENARIOS"}, {"module": FOLDER + "check.mjs", "export": "PILLAR_VALUES"}])
        self.assertEqual(digest([{k: s[k] for k in ("id", "what", "input")} for s in old[0]["ok"]]), digest([{"id": s.id, "what": s.what, "input": s.input} for s in SCENARIOS]))
        self.assertEqual(old[1]["ok"], PILLAR_VALUES)
        pins = legacy.call([{"module": FOLDER + "product.mjs", "export": "PIN"}, {"module": "src/validation/upstream.mjs", "export": "PIN"}])
        self.assertEqual(pins[0]["ok"], {"commit": pinned.COMMIT, "files": pinned.FILES})
        self.assertEqual(pins[1]["ok"], {"commit": upstream.COMMIT, "model": upstream.MODEL, "files": upstream.FILES})


def old_child(root):
    """The child process of the old module: no write access and no network. It is what runs the website's code."""
    allowed = [f"--allow-fs-read={root}/*", f"--allow-fs-read={ROOT}/*"]
    argv = ["node", "--permission", *allowed, "--no-warnings", str(ROOT / FOLDER / "product.mjs"), "--child", str(root)]
    return loads(subprocess.run(argv, capture_output=True, check=True, timeout=120, env={"TZ": "UTC", "PATH": os.environ["PATH"]}).stdout)


class Product(unittest.TestCase):
    ROWS = {"scenarios": [{"id": "a", "model": "2026.11", "score": 1}]}

    def checked(self, commit=pinned.COMMIT, run=None, digests=None):
        with mock.patch.multiple(pinned, file_digests=lambda *_: digests or dict(pinned.FILES), tree=mock.MagicMock()):
            return pinned.check_product(Path("x"), commit, run=run)

    def test_refusals_and_absence(self):
        self.assertEqual(pinned.check_product(None), {"status": "unavailable", "reason": "no_website_clone"})
        self.assertEqual(self.checked(), {"status": "unavailable", "reason": "no_runner"})
        for commit in ("main", None, pinned.COMMIT[:12], pinned.COMMIT + "\n"):
            self.assertEqual(pinned.check_product(Path("x"), commit, run=dict), {"status": "refused", "reason": "commit_not_full"})
        self.assertEqual(pinned.check_product(Path("/no-such-clone"), run=dict)["reason"], "commit_not_readable")

        def broken(_):
            raise RuntimeError("secret text")

        self.assertEqual(self.checked(run=broken), {"status": "refused", "reason": "product_did_not_run"})
        self.assertEqual(self.checked(run=lambda _: {"a": float("nan")})["reason"], "product_did_not_run")

    def test_the_report_says_whether_the_code_is_the_pinned_one(self):
        r = self.checked(run=lambda _: self.ROWS)
        self.assertEqual((r["status"], r["same_code_as_pin"], r["results_digest"]), ("completed", True, digest(self.ROWS)))
        other = self.checked(run=lambda _: self.ROWS, digests=pinned.FILES | {"worker/lib/concentration.js": "0" * 64})
        self.assertEqual((other["same_score_code_as_pin"], other["same_code_as_pin"]), (True, False))

    def test_a_change_under_one_version_is_reported(self):
        results = iter([self.ROWS, {"scenarios": [self.ROWS["scenarios"][0] | {"score": 2}]}])
        with mock.patch.multiple(pinned, file_digests=lambda *_: dict(pinned.FILES), tree=mock.MagicMock()):
            r = pinned.compare_commits(Path("x"), "1" * 40, run=lambda _: next(results))
        self.assertEqual((r["status"], r["changed"]), ("changed_under_one_version", [{"id": "a", "model": "2026.11", "before": 1, "after": 2}]))
        self.assertEqual(pinned.compare_commits(None, "1" * 40)["status"], "unavailable")
        self.assertEqual(pinned.compare_commits(Path("x"), None, run=dict)["reason"], "commit_not_full")

    @unittest.skipUnless(CLONE and legacy.available(), "set DSI_WEBSITE_REPO to run")
    def test_the_product_at_the_pinned_website_commit(self):
        r = pinned.check_product(Path(CLONE), run=old_child)
        self.assertEqual((r["status"], r["same_score_code_as_pin"], r["same_code_as_pin"]), ("completed", True, True))
        self.assertEqual(r["results"]["base_score"]["wrong"], 0)
        self.assertEqual({x["wrong_beside"] for x in r["results"]["pillar_bands"]["limits"].values()}, {0})
        self.assertEqual(r["digest"], legacy.one(FOLDER + "product.mjs", "checkProduct", CLONE)["digest"])

    @unittest.skipUnless(CLONE and legacy.available(), "set DSI_WEBSITE_REPO to run")
    def test_a_served_version_that_changed_between_two_commits(self):
        r = pinned.compare_commits(Path(CLONE), "7c638794f5a8fa9101e690931517721b9c13602c", run=old_child)
        self.assertEqual(r["status"], "changed_under_one_version")
        self.assertEqual([(c["id"], c["before"], c["after"]) for c in r["changed"]], [("debt-without-health-factor", 644, 586)] * 2)
        for commit in ("main", None, "1" * 40):
            self.assertEqual(pinned.compare_commits(Path(CLONE), commit, run=old_child)["status"], "refused")
