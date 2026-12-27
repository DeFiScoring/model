import unittest

from dsi_eval.core.canonical import digest
from dsi_eval.core.prng import Rng
from dsi_eval.monitoring.agent_drift import IDENTITIES, agent_drift, fisher_worse, mix_change, rank_worse
from tests import legacy

MODULE = "src/validation/monitoring/agent-drift.mjs"
PARTS = {k: digest(k) for k in IDENTITIES}


def rows(seed, n, *, fail=0.03, cite=0.03, refuse=0.1, unsupported=0.03, latency=1, memory=1, kinds=("a", "a", "b", "c")):
    """Invented observations with known rates."""
    r, out = Rng(seed), []

    def ok(chance):
        return not r.unit() < chance

    for _ in range(n):
        provider = ok(fail)
        answered = ok(refuse) if provider else None
        kind = r.pick(kinds)
        row = {"kind": kind, "provider_ok": provider, "answered": answered, "supported": ok(unsupported) if answered else None, "citations_ok": ok(cite) if answered else None}
        row |= {"latency_ms": latency * (200 + 400 * r.unit() ** 3), "peak_bytes": int(memory * (1e9 + 1e8 * r.unit()) + 0.5), "tokens": r.int(200, 900), "cost_usd": 0}
        out.append(row)
    return out


def check(reference, recent, serving=PARTS, **options):
    return agent_drift(evaluated=PARTS, serving=serving, reference=reference, recent=recent, **options)


def run(seed="x", n=400, serving=PARTS, **change):
    return check(rows(f"ref:{seed}", n), rows(f"new:{seed}", n, **change), serving)


def names(d):
    return [f"{e['part']}:{e['change']}" for e in d["events"]]


def part(d, name):
    return next(t for t in d["tests"] if t["name"] == name)


class AgentDrift(unittest.TestCase):
    def test_hand_worked_values(self):
        self.assertAlmostEqual(fisher_worse(1, 10, 8, 10), 0.0027, delta=0.0001)
        self.assertEqual(fisher_worse(0, 5, 0, 5), 1)
        self.assertAlmostEqual(fisher_worse(0, 3, 3, 3), 0.05, delta=1e-9)
        self.assertEqual(rank_worse([1, 1, 1], [1, 1, 1]), 1)
        self.assertLess(rank_worse(range(1, 9), range(11, 19)), 0.001)
        self.assertGreater(rank_worse(range(11, 16), range(1, 6)), 0.98)
        self.assertAlmostEqual(mix_change(["a"] * 50 + ["b"] * 50, ["a"] * 70 + ["b"] * 30)[0], 0.0039, delta=0.0006)
        self.assertEqual(mix_change(["a"] * 5 + ["b"] * 5, ["a"] * 5 + ["b"] * 5)[0], 1)

    def test_any_changed_or_unknown_part_asks_for_a_new_qualification(self):
        self.assertEqual(run()["status"], "no_change_shown")
        for k in IDENTITIES:
            d = run(serving=PARTS | {k: digest("other")})
            self.assertEqual((d["status"], names(d)), ("requalify", [f"{k}:changed"]))
            self.assertEqual(names(run(serving=PARTS | {k: None})), [f"{k}:unknown"])

    def test_each_injected_fault_is_found_and_only_that_one(self):
        for change, name in (
            ({"fail": 0.2}, "provider_failure:worse"),
            ({"cite": 0.18}, "citation_broken:worse"),
            ({"refuse": 0.35}, "refusal:worse"),
            ({"unsupported": 0.18}, "unsupported_answer:worse"),
            ({"latency": 1.8}, "latency_ms:worse"),
            ({"memory": 1.5}, "peak_bytes:worse"),
            ({"kinds": ["b", "c", "c", "c"]}, "task_mix:changed"),
            ({"kinds": ["a", "a", "b", "z"]}, "task_mix:new_kind"),
        ):
            d = run(**change)
            self.assertEqual((names(d), d["status"]), ([name], "investigate"))

    def test_an_improvement_or_a_small_change_is_no_alert(self):
        self.assertEqual(names(run(refuse=0.0, latency=0.5, memory=0.7)), [])
        d = check(rows("a", 3000), rows("b", 3000, memory=1.1))
        self.assertEqual(names(d), [])
        self.assertLess(part(d, "peak_bytes")["p"], 1e-6)  # certain, but too small to matter

    def test_missing_observations_are_said(self):
        recent = [r if i % 4 else r | {"citations_ok": None} for i, r in enumerate(rows("n", 400))]
        self.assertEqual(names(check(rows("r", 400), recent)), ["citation_broken:not_observed"])
        self.assertEqual(names(check(rows("r", 400), [r | {"peak_bytes": None} for r in rows("n", 400)])), ["peak_bytes:not_observed"])
        self.assertEqual(run("s", 30, fail=0.5)["status"], "not_enough_data")
        self.assertEqual(check([], [])["status"], "not_enough_data")
        for bad in ({"min_rows": 3}, {"min_rows": True}, {"alpha": 0}, {"alpha": 1}):
            with self.assertRaises(TypeError):
                check([], [], **bad)

    def test_false_alarms_stay_near_the_stated_level_and_the_detectable_rate_is_detected(self):
        alarms = sum(bool(run(f"quiet{i}", 200)["events"]) for i in range(400))
        self.assertLessEqual(alarms, 10)  # 1% stated
        rate = part(run("power", 300), "provider_failure")["detectable"]
        self.assertTrue(0.05 < rate < 0.3, rate)
        found = sum("provider_failure:worse" in names(check(rows(f"p:{i}", 300), rows(f"q:{i}", 300, fail=rate))) for i in range(100))
        self.assertGreaterEqual(found, 85)

    def test_medians_rates_and_window_sizes_are_exact(self):
        def make(n, bad, ms=(1,)):
            fixed = {"kind": "a", "answered": True, "supported": True, "citations_ok": True, "peak_bytes": 1, "tokens": 1, "cost_usd": 0}
            return [fixed | {"provider_ok": i >= bad, "latency_ms": ms[i % len(ms)]} for i in range(n)]

        self.assertEqual(part(check(make(100, 0, (10, 20)), make(100, 0, (10, 30))), "latency_ms")["median"], [15, 20])
        d = part(check(make(1000, 500), make(1000, 515)), "provider_failure")
        self.assertEqual((d["rate"], d["status"]), ([0.5, 0.515], "no_change_shown"))
        # From 50% to 51.8%: certain with 20,000 rows, and still below the margin.
        big = part(check(make(20_000, 10_000), make(20_000, 10_360)), "provider_failure")
        self.assertLess(big["p"], 0.0005)
        self.assertEqual(big["status"], "no_change_shown")
        for a, b in ((49, 100), (100, 49)):
            self.assertEqual(part(check(make(a, 0), make(b, 0)), "provider_failure")["status"], "too_few_rows")
        self.assertEqual(part(check(make(50, 0), make(50, 0)), "provider_failure")["status"], "no_change_shown")

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_reports_are_those_of_the_old_code(self):
        g, cases = Rng("drift"), []
        for i in range(120):
            change = {k: g.pick([0.0, 0.03, 0.1, 0.3]) for k in ("fail", "cite", "refuse", "unsupported")} | {k: g.pick([0.9, 1, 1.3]) for k in ("latency", "memory")}
            serving = PARTS | ({g.pick(IDENTITIES): g.pick([None, digest("other")])} if g.int(0, 3) == 0 else {})
            kinds = g.pick([("a", "a", "b", "c"), ("b", "c", "c"), ("a", "b", "z", "é", "\U0001f600")])
            cases.append({"evaluated": PARTS, "serving": serving, "reference": rows(f"r{i}", g.int(40, 160)), "recent": rows(f"n{i}", g.int(40, 160), kinds=kinds, **change)})
        got = legacy.call([{"module": MODULE, "export": "agentDrift", "args": [c]} for c in cases])
        for c, old in zip(cases, got, strict=True):
            self.assertEqual(old["ok"]["digest"], agent_drift(**c)["digest"])
