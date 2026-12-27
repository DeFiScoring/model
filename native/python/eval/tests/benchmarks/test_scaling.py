"""Cost, replay and seeded stress runs. Translated from test/scaling/scaling.test.mjs."""

import random
import unittest
from fractions import Fraction

from dsi_eval.benchmarks.economics import break_even_hours, decide, per_accepted, sensitivity, yearly_cost
from dsi_eval.benchmarks.replay import decode_ceiling, make_mix, replay, sweep
from dsi_eval.benchmarks.scaling import load_scenario, machine_for, report
from dsi_eval.benchmarks.sheets import load_candidates, load_hosts
from dsi_eval.benchmarks.stress import ANALYTIC, Stream, interval, mean_loss, normal_cdf, simulate, tail_index
from dsi_eval.core.canonical import digest
from tests import legacy
from tests.benchmarks.sheets import UNKNOWN, model
from tests.benchmarks.test_hardware import Case

STRESS, REPLAY, ECONOMICS, CLI = (f"benchmarks/scaling/{n}.mjs" for n in ("stress", "replay", "economics", "cli"))
P = {"drift": 0, "vol": 0.8, "years": 0.25, "barrier": 0.6}
OWN = {
    "price": 3000, "residual_share": 0.25, "years": 3, "active_watts": 100, "idle_watts": 10, "active_hours": 1000, "kwh_price": 0.2, "storage_gb": 100,
    "storage_growth_gb": 100, "storage_gb_price": 0.02, "egress_gb": 0, "egress_gb_price": 0, "review_hours": 10, "review_hourly": 60,
}  # fmt: skip
MODELS = {"a": {"weights_bytes": 60, "own_bytes": 10}, "b": {"weights_bytes": 60, "own_bytes": 10}, "big": {"weights_bytes": 95, "own_bytes": 10}}


def machine(**over):
    return {"memory_bytes": 100, "storage_bytes_per_s": 10, "max_queue": 10, "workers": {"inference": 1, "simulation": 1, "node_io": 1}, "models": MODELS, **over}


def task(name, model_id, at_ms=0, **over):
    return {"id": name, "queue": "inference", "model": model_id, "at_ms": at_ms, "service_ms": 1000, **over}


class Stress(Case):
    def test_the_normal_distribution_matches_published_values(self):
        for x, value, delta in (
            (0, 0.5, 1e-15),
            (1, 0.8413447460685429, 1e-13),
            (-1.959963984540054, 0.025, 1e-13),
            (-3, 0.0013498980316300957, 1e-15),
            (-6, 9.865876450376981e-10, 1e-21),
        ):
            self.assertAlmostEqual(normal_cdf(x), value, delta=delta)
        self.assertAlmostEqual(normal_cdf(3) + normal_cdf(-3), 1, delta=1e-15)

    def test_monte_carlo_agrees_with_the_closed_form_and_repeats_from_its_seed(self):
        for kind in ("terminal", "touch"):
            a = simulate(kind=kind, params=P, seed="s1", tolerance=0.006)
            self.assertEqual((a["converged"], a["analytic_inside"], a["reason"]), (True, True, "converged"), kind)
            self.assertLessEqual(a["half_width"], 0.006)
            self.assertEqual(simulate(kind=kind, params=P, seed="s1", tolerance=0.006), a)
            self.assertNotEqual(simulate(kind=kind, params=P, seed="s2", tolerance=0.006)["estimate"], a["estimate"])
        self.assertGreater(ANALYTIC["touch"](P), ANALYTIC["terminal"](P))

    def test_bad_stress_inputs_are_refused(self):
        good = {"kind": "touch", "params": P, "seed": "s", "tolerance": 0.1}
        for over in ({"barrier": 2}, {"barrier": 1}, {"barrier": 0}, {"vol": 0}, {"years": -1}, {"drift": None}, {"vol": True}):
            self.refuses("bad_stress", simulate, **{**good, "params": {**P, **over}})
        for over in ({"kind": "other"}, {"tolerance": 0}, {"tolerance": float("nan")}, {"steps": 0}):
            self.refuses("bad_stress", simulate, **{**good, **over})

    def test_the_committed_scenario_gives_the_known_numbers(self):
        # Known answers of the old code, so this needs no Node.
        r = simulate(kind="terminal", **load_scenario()["stress"])
        self.assertEqual((r["paths"], r["estimate"], r["reason"]), (32768, 0.13787841796875, "converged"))
        self.assertAlmostEqual(r["analytic"], 0.1407, places=4)

    def test_a_narrow_interval_with_disagreeing_seeds_is_not_convergence(self):
        r = simulate(kind="terminal", params={"drift": 0, "vol": 0.8, "years": 0.25, "barrier": 0.6}, seed="d377", tolerance=0.05, min_paths=400)
        self.assertEqual((r["converged"], r["reason"]), (False, "seeds_disagree"))

    def test_too_few_paths_is_not_convergence_and_no_hit_is_not_no_risk(self):
        r = simulate(kind="terminal", params=P, seed="s", tolerance=1e-4, max_paths=1 << 14)
        self.assertEqual((r["converged"], r["reason"], r["paths"]), (False, "path_limit", 1 << 14))
        self.assertGreater(interval(0, 1000)["high"], 0.003)

    def test_each_block_has_its_own_stream(self):
        keys = [("s", "a", 0), ("s", "a", 1), ("s", "b", 0), ("t", "a", 0)]
        first = [Stream(*k).uniform() for k in keys]
        self.assertEqual(Stream(*keys[0]).uniform(), first[0])
        self.assertEqual(len(set(first)), 4)

    def test_a_heavy_tail_gives_no_mean_instead_of_a_false_interval(self):
        stream = Stream("tail", "pareto", 0)
        heavy = [stream.uniform() ** (-1 / 1.5) for _ in range(20000)]
        light = [stream.uniform() ** (-1 / 6) for _ in range(20000)]
        self.assertLess(abs(tail_index(heavy) - 1.5), 0.4)
        self.assertEqual((mean_loss(heavy)["mean"], mean_loss(heavy)["status"]), (None, "unstable_tail"))
        self.assertEqual(mean_loss(light)["status"], "ok")
        self.assertAlmostEqual(mean_loss(light)["mean"], 6 / 5, delta=0.02)
        for few in ([1, 2, 3], []):
            self.assertEqual(mean_loss(few)["status"], "too_few_losses")


class Replay(Case):
    def test_a_model_that_does_not_fit_is_refused_and_swaps_cost_time(self):
        r = replay([task("1", "a"), task("2", "a"), task("3", "b"), task("4", "big"), task("5", "none")], machine())
        self.assertEqual([x["reason"] for x in r["refused"]], ["memory_overflow", "unknown_model"])
        self.assertEqual((r["swaps"], r["load_ms"], r["span_ms"], r["peak_bytes"]), (2, 12000, 15000, 70))
        mixed = [task("1", "a"), task("2", "b"), task("3", "a")]
        self.assertEqual(replay(mixed, machine())["swaps"], 3)
        self.assertEqual(replay(mixed, machine(memory_bytes=140))["swaps"], 2, "both stay resident when they fit")
        self.assertEqual(replay([task("1", "a")], machine(storage_bytes_per_s=1))["load_ms"], 60000, "slow storage")
        self.refuses("independent_machines_cannot_pool", replay, [], [machine(), machine()])
        self.refuses("independent_machines_cannot_pool", replay, [], (machine(),))

    def test_a_bad_machine_and_an_unknown_queue_are_refused(self):
        self.refuses("bad_machine", replay, [], machine(workers={"inference": 1}))
        self.refuses("bad_machine", replay, [], machine(workers={"inference": 1, "simulation": -1, "node_io": 1}))
        self.refuses("bad_machine", replay, [], machine(storage_bytes_per_s=0))
        self.assertEqual(replay([task("1", "a", queue="other")], machine())["refused"], [{"id": "1", "queue": "other", "reason": "unknown_queue"}])

    def test_two_requests_share_weights_and_wait_when_memory_is_full(self):
        two, tasks = {"inference": 2, "simulation": 1, "node_io": 1}, [task("1", "a"), task("2", "a")]
        self.assertEqual(replay(tasks, machine(workers=two, memory_bytes=80))["peak_bytes"], 80)
        tight = replay(tasks, machine(workers=two, memory_bytes=79))
        self.assertEqual((tight["peak_bytes"], tight["queues"]["inference"]["done"], tight["queues"]["inference"]["wait_ms_p95"] > 0), (70, 2, True))

    def test_a_flooded_simulation_queue_does_not_delay_inference(self):
        flood = [{"id": f"s{i}", "queue": "simulation", "at_ms": 0, "service_ms": 5000} for i in range(30)]
        alone, both = replay([task("1", "a")], machine()), replay([task("1", "a"), *flood], machine())
        self.assertEqual(both["queues"]["inference"], {**alone["queues"]["inference"], "utilization": both["queues"]["inference"]["utilization"]})
        self.assertEqual(both["queues"]["simulation"]["refused"], 20)
        idle = machine(workers={"inference": 1, "simulation": 0, "node_io": 1})
        self.assertEqual(replay(flood[:1], idle)["refused"][0]["reason"], "no_worker")

    def test_the_sweep_keeps_the_tasks_and_finds_where_the_queue_saturates(self):
        mix = {"seed": "m", "hours": 1, "per_hour": 100, "shapes": [{"name": "x", "queue": "inference", "share": 1, "service_ms": 10000, "model": "a"}]}
        tasks = make_mix(mix)
        self.assertEqual(make_mix(mix), tasks)
        s = sweep(tasks=tasks, machine=machine(max_queue=1000), levels=[0.5, 1, 4, 16], max_wait_p95_ms=60000)
        self.assertGreater(s["saturates_at"], 0.5)
        self.assertIn("inference", s["bottleneck"])
        self.assertTrue(all(r["queues"]["inference"]["done"] == 100 for r in s["rows"]))


class Economics(Case):
    def test_yearly_cost_counts_idle_power_growth_and_review_and_fills_no_gap(self):
        c = yearly_cost(OWN, "owned")
        self.assertEqual(c["parts"], {"depreciation": 750, "energy": Fraction("35.52"), "rental": 0, "storage": 36, "egress": 0, "review": 600})
        self.assertEqual(per_accepted(c, 10), c["total"] / 10)
        self.assertIsNone(per_accepted(c, 0))
        gap = yearly_cost({**OWN, "idle_watts": None, "review_hours": None}, "owned")
        self.assertEqual((gap["total"], gap["missing"], per_accepted(gap, 10)), (None, ["idle_watts", "review_hours"], None))
        self.assertEqual(yearly_cost({**OWN, "hourly": 2, "egress_gb": 10, "egress_gb_price": 0.1}, "hourly")["parts"]["rental"], 2000)
        self.refuses("unknown_kind", yearly_cost, OWN, "leased")

    def test_impossible_cost_inputs_are_unknown(self):
        for name, value in (("years", 0), ("residual_share", 1.5), ("active_hours", 9000), ("price", -1), ("price", True), ("price", float("nan"))):
            c = yearly_cost({**OWN, name: value}, "owned")
            self.assertEqual((c["total"], c["missing"]), (None, [name]))

    def test_break_even_uses_equal_accepted_work_and_can_be_never(self):
        b = {"price": 3000, "residual_share": 0, "years": 3, "active_watts": 0, "idle_watts": 0, "kwh_price": 0, "hourly": 2, "speed_ratio": 1}
        self.assertEqual(break_even_hours(b), {"hours": 500, "status": "known"})
        self.assertEqual(break_even_hours({**b, "speed_ratio": 4})["hours"], 2000)
        for over in ({"hourly": 0.1}, {"kwh_price": 5, "active_watts": 1000}, {"hourly": 0}):
            self.assertEqual(break_even_hours({**b, **over}), {"hours": None, "status": "never_within_a_year"})
        for over in ({"price": None}, {"years": 0}, {"speed_ratio": 0}, {"residual_share": 2}):
            self.assertEqual(break_even_hours({**b, **over}), {"hours": None, "status": "unknown"})
        s = sensitivity(lambda x: break_even_hours(x)["hours"], b, {"hourly": [1, 4]})
        self.assertEqual(s["rows"], [{"input": "hourly", "low": 1, "high": 4, "at_low": 1000, "at_high": 250}])

    def test_a_purchase_needs_every_reason_and_speed_is_none(self):
        every = {
            "all_measured": True,
            "quality_parity": True,
            "bottleneck": "inference",
            "current_cost": 10,
            "proposed_cost": 5,
            "service_benefit": None,
            "software_fixes_tried": True,
        }
        self.assertEqual(decide(every), {"action": "buy", "missing": [], "needs": "human_approval"})
        self.assertEqual(decide({**every, "software_fixes_tried": False})["action"], "optimize")
        self.assertEqual(decide({**every, "proposed_cost": 11, "service_benefit": "private work can run locally"})["action"], "buy")
        for over in (
            {"quality_parity": False},
            {"quality_parity": 1},
            {"bottleneck": None},
            {"all_measured": False},
            {"proposed_cost": 11},
            {"proposed_cost": 10},
            {"current_cost": None},
        ):
            self.assertEqual(decide({**every, **over, "token_rate": 1000})["action"], "defer", over)


class Report(Case):
    def test_the_committed_report_is_assumed_defers_and_leaves_unknown_hosts_unknown(self):
        r = report()
        self.assertEqual((r["evidence"], r["decision"]["action"], r["tasks"]), ("assumed", "defer", 480))
        rows = {h["host"]: h for h in r["hosts"]}
        old = rows["existing-workstation"]
        self.assertEqual((old["replay"], old["break_even"], old["memory"]), (None, None, "unknown"))
        self.assertIsNone(rows["mac-studio-m5-max-128"]["break_even"], "no price, no break-even")
        scenario, candidates, hosts = load_scenario(), load_candidates()["candidates"], load_hosts()["hosts"]
        self.assertIsNone(machine_for(hosts[0], candidates, scenario))
        self.assertIsNone(decode_ceiling(candidates[0], hosts[0]))

    def test_a_model_with_an_unknown_cache_is_not_placed_as_if_it_had_none(self):
        placed = machine_for(load_hosts()["hosts"][1], [model(), model(id="other", kv_bytes_per_token=UNKNOWN)], load_scenario())
        self.assertEqual(list(placed["models"]), ["synthetic"])
        no_active = model(parameters={"total": {"v": 1}, "active": UNKNOWN})
        self.assertIsNone(decode_ceiling(no_active, {"bandwidth_bytes_per_s": {"v": 1}}))


@unittest.skipUnless(legacy.available(), "needs Node and the old code")
class AgainstLegacy(Case):
    def close(self, mine, old, at=""):
        """Equal, but the exact break-even hours may differ from the old doubles in their last digit."""
        if isinstance(old, dict):
            self.assertEqual(set(mine), set(old), at)
            for key in old:
                self.close(mine[key], old[key], f"{at}.{key}")
        elif isinstance(old, list):
            self.assertEqual(len(mine), len(old), at)
            for i, value in enumerate(old):
                self.close(mine[i], value, f"{at}.{i}")
        elif at.endswith(".hours") and old is not None:
            self.assertAlmostEqual(mine, old, delta=old * 1e-14)
        else:
            self.assertEqual(digest(mine), digest(old), at)

    def test_the_report_is_the_same(self):
        self.close(report(), legacy.one(CLI, "report"))

    def test_simulations_are_the_same(self):
        params = [P, {"drift": 0.3, "vol": 0.4, "years": 1, "barrier": 0.8}, {"drift": -0.2, "vol": 1.2, "years": 0.1, "barrier": 0.5}]
        inputs = [
            {"kind": k, "params": p, "seed": s, "steps": 3, "tolerance": t, "max_paths": 1 << 13, "min_paths": 5000}
            for k in ("terminal", "touch")
            for p in params
            for s, t in (("x", 0.02), (7, 0.001))
        ]
        for given, old in zip(inputs, legacy.call([{"module": STRESS, "export": "simulate", "args": [i]} for i in inputs]), strict=True):
            mine = simulate(**given)
            self.assertAlmostEqual(mine.pop("analytic"), old["ok"].pop("analytic"), delta=1e-15)
            self.assertEqual(digest(mine), digest(old["ok"]))

    def test_random_replays_are_the_same(self):
        rng, cases = random.Random(32), []  # noqa: S311
        for _ in range(150):
            m = machine(
                memory_bytes=rng.choice([70, 80, 100, 140, 300]),
                max_queue=rng.choice([1, 3, 10]),
                workers={q: rng.choice([0, 1, 2]) for q in ("inference", "simulation", "node_io")},
            )
            tasks = [
                task(
                    str(i),
                    rng.choice(["a", "b", "big", "none"]),
                    rng.randrange(0, 9000, 500),
                    service_ms=rng.choice([0, 700, 1000.5]),
                    queue=rng.choice(["inference", "inference", "simulation", "node_io", "other"]),
                )
                for i in range(rng.randrange(0, 25))
            ]
            for t in tasks:  # the old code also counted the model of a task in another queue as in use
                if t["queue"] != "inference":
                    del t["model"]
            cases.append((tasks, m))
        for (tasks, m), old in zip(cases, legacy.call([{"module": REPLAY, "export": "replay", "args": list(c)} for c in cases]), strict=True):
            self.assertEqual(digest(replay(tasks, m)), digest(old["ok"]))

    def test_yearly_costs_are_the_same_within_rounding(self):
        rng, cases = random.Random(11), []  # noqa: S311
        for _ in range(200):
            x = {k: round(rng.uniform(0.01, 0.99) * (1 if k == "residual_share" else 1000), 3) for k in (*OWN, "hourly")}
            for k in rng.sample(sorted(x), rng.randrange(0, 3)):
                x[k] = rng.choice([None, 0, -1]) if k != "years" else None
            cases.append((x, rng.choice(["owned", "hourly"])))
        for (x, kind), old in zip(cases, legacy.call([{"module": ECONOMICS, "export": "yearlyCost", "args": list(c)} for c in cases]), strict=True):
            mine, was = yearly_cost(x, kind), old["ok"]
            self.assertEqual((mine["missing"], mine["total"] is None), (was["missing"], was["total"] is None))
            if mine["total"] is not None:
                self.assertAlmostEqual(float(mine["total"]), was["total"], delta=1e-9 * max(1, was["total"]))


if __name__ == "__main__":
    unittest.main()
