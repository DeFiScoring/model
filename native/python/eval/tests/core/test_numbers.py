import math
import random
import unittest
from fractions import Fraction

from dsi_eval.core import exact, stats
from dsi_eval.core.canonical import digest
from dsi_eval.core.prng import Rng
from tests import legacy

Q, STATS, PRNG = "src/validation/kernel/rational.mjs", "src/validation/kernel/stats.mjs", "src/validation/kernel/prng.mjs"
KNOWN = {"next": [6097468846081011741, 15606703540089592628, 15710796332328959323], "digits": [1, 8, 3, 2, 7, 4, 4, 2, 1, 6, 2, 4], "shuffle": [3, 4, 0, 6, 2, 1, 7, 5]}


class Exact(unittest.TestCase):
    def test_what_is_not_exact_is_refused(self):
        for value in (0.1, True, None, "1e3", " 1", "1.", ".5", "٣", "1/2/3", "", float("nan"), 2.0**60):
            with self.subTest(repr(value)):
                self.assertFalse(exact.is_exact(value))
        self.assertFalse(exact.is_exact("1/0"))
        self.assertEqual(exact.exact("-0.25"), Fraction(-1, 4))
        self.assertEqual(exact.exact(3.0), 3)
        self.assertEqual(exact.from_double(0.1), Fraction(3602879701896397, 36028797018963968))

    def test_ties_by_hand(self):
        half = Fraction(1, 2)
        self.assertEqual([exact.round_to(k + half) for k in (-3, -2, -1, 0, 1)], [-2, -1, 0, 1, 2])
        self.assertEqual([exact.round_to(k + half, "half_away") for k in (-3, -2, -1, 0, 1)], [-3, -2, -1, 1, 2])
        self.assertEqual(exact.fixed(Fraction(-1, 200), 2), "0.00")
        self.assertEqual(exact.fixed(Fraction(-1, 200), 2, "half_away"), "-0.01")
        self.assertEqual(exact.fixed(Fraction(1, 3), 0), "0")
        self.assertEqual(exact.sqrt_fixed(2, 10), "1.4142135624")
        self.assertEqual(exact.sqrt_fixed("0.0625", 1), "0.3")
        with self.assertRaises(ValueError):
            exact.sqrt_fixed(-1, 2)

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_random_numbers_match_the_reference(self):
        g, calls, own = random.Random(7), [], []  # noqa: S311
        for _ in range(1500):
            x, places = Fraction(g.randint(-(10 ** g.randint(1, 30)), 10**20), g.randint(1, 10 ** g.randint(1, 25))), g.randint(0, 12)
            mode = g.choice(["half_up", "half_away", "down", "up"])
            calls.append({"module": Q, "export": "q", "args": [str(x)], "then": [["toFixed", [places, mode]]]})
            own.append(exact.fixed(x, places, mode))
            calls.append({"module": Q, "export": "sqrtFixed", "args": [str(abs(x)), places]})
            own.append(exact.sqrt_fixed(abs(x), places))
        self.assertEqual([r["ok"] for r in legacy.call(calls)], own)


class Seeds(unittest.TestCase):
    def test_known_stream(self):
        g = Rng("dsi")
        self.assertEqual([g.next() for _ in range(3)], KNOWN["next"])
        g = Rng("dsi")
        self.assertEqual([g.int(0, 9) for _ in range(12)], KNOWN["digits"])
        self.assertEqual(Rng("dsi").shuffle(range(8)), KNOWN["shuffle"])
        for lo, hi in ((1, 0), (0, 2**64)):
            with self.assertRaises(ValueError):
                Rng(1).int(lo, hi)
        with self.assertRaises(ValueError):
            Rng(1).pick([])

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_the_constants_come_from_the_reference(self):
        big = [int(r["ok"]["$big"]) for r in legacy.call([{"module": PRNG, "export": "rng", "args": ["dsi"], "then": [["next", []]]}])]
        self.assertEqual(big, KNOWN["next"][:1])
        self.assertEqual(legacy.one(PRNG, "rng", "dsi", then=[["shuffle", [list(range(8))]]]), KNOWN["shuffle"])
        self.assertEqual(legacy.one(PRNG, "rng", "dsi", then=[["unit", []]]), Rng("dsi").unit())


class Stats(unittest.TestCase):
    def test_by_hand(self):
        self.assertIsNone(stats.wilson(1, 0))
        self.assertIsNone(stats.wilson(True, 2))
        self.assertIsNone(stats.wilson(3, 2))
        self.assertEqual(stats.sign_test(0, 0), 1)
        self.assertEqual(stats.sign_test(6, 0), 0.03125)
        self.assertEqual(stats.sign_test(9, 1), 22 / 1024)
        self.assertEqual(stats.flawless_n(0.9), 35)
        self.assertIsNone(stats.flawless_n(1))
        self.assertEqual(stats.quantile([1, 2, 3, 4], 0.5), 2)
        self.assertIsNone(stats.quantile([], 0.5))
        few = stats.cluster_bootstrap_mean([{"family": "a", "value": 1}] * 40, seed=1)
        self.assertEqual((few["ci"], few["reason"]), (None, "too_few_families"))
        for bad in ({"seed": None}, {"seed": 1, "reps": 99}, {"seed": 1, "level": 1}, {"seed": 1, "min_families": 1}):
            with self.assertRaises(TypeError):
                stats.cluster_bootstrap_mean([], **bad)
        with self.assertRaises(TypeError):
            stats.cluster_bootstrap_mean([{"family": "a", "value": math.nan}], seed=1)

    @unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
    def test_match_the_reference_to_the_last_bit(self):
        g, calls, own = random.Random(11), [], []  # noqa: S311
        for _ in range(600):
            n = g.randint(1, 5000)
            k = g.randint(0, n)
            calls.append({"module": STATS, "export": "wilson", "args": [k, n]})
            own.append(stats.wilson(k, n))
            a, b = g.randint(0, 60), g.randint(0, 60)
            calls.append({"module": STATS, "export": "signTest", "args": [a, b]})
            own.append(stats.sign_test(a, b))
        rows = [{"family": f"f{g.randint(0, 25)}", "value": g.random()} for _ in range(300)]
        calls.append({"module": STATS, "export": "clusterBootstrapMean", "args": [rows, {"seed": "s", "reps": 500}]})
        own.append(stats.cluster_bootstrap_mean(rows, seed="s", reps=500))
        self.assertEqual(digest([r["ok"] for r in legacy.call(calls)]), digest(own))
