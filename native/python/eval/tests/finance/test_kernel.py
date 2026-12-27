"""Assertions of the old kernel tests that `tests/core` does not have."""

import math
import unittest
from fractions import Fraction

from dsi_eval.core import exact as x
from dsi_eval.core.canonical import CanonicalError, canonical, digest, seal, sealed
from dsi_eval.core.prng import Rng
from dsi_eval.core.stats import cluster_bootstrap_mean, flawless_n, sign_test, wilson
from dsi_eval.core.times import utc_ms


class Canonical(unittest.TestCase):
    def test_key_order_is_irrelevant_and_other_values_are_refused(self):
        self.assertEqual(digest({"a": 1, "b": [2, {"c": 3, "d": 4}]}), digest({"b": [2, {"d": 4, "c": 3}], "a": 1}))
        for bad in (math.nan, math.inf, {1}, object(), b"x", lambda: 1, 2**53):
            with self.assertRaises(CanonicalError):
                canonical({"a": bad})
        loop = {}
        loop["self"] = loop
        with self.assertRaises((CanonicalError, RecursionError)):
            canonical(loop)
        shared = {"x": 1}
        self.assertEqual(canonical([shared, shared]), '[{"x":1},{"x":1}]')

    def test_a_seal_detects_a_later_change(self):
        s = seal({"v": 1})
        self.assertTrue(sealed(s))
        for bad in ({**s, "v": 2}, {**s, "extra": 1}, {"v": 1}, {**s, "v": True}):
            self.assertFalse(sealed(bad))

    def test_strict_time(self):
        self.assertEqual(utc_ms("2026-02-28T00:00:00Z"), 1772236800000)
        for bad in ("2026-02-30T00:00:00Z", "2026-02-28", "2026-02-28T00:00:00+01:00", 5, None, "2026-02-28T00:00:00Z\n", "２026-02-28T00:00:00Z"):
            self.assertIsNone(utc_ms(bad))


class Numbers(unittest.TestCase):
    def test_exact_numbers(self):
        q = x.exact
        self.assertEqual(q("0.1") + q("0.2"), q("0.3"))
        self.assertNotEqual(x.from_double(0.1), q("0.1"))
        for bad in (0.1, "1e3", True, "1\n", "٣"):
            self.assertFalse(x.is_exact(bad), repr(bad))
        with self.assertRaises(ZeroDivisionError):
            q("1/0")
        self.assertEqual((x.floor(q("-7/2")), x.ceil(q("-7/2"))), (-4, -3))
        self.assertEqual((x.round_to(q("-5/2")), x.round_to(q("5/2")), x.round_to(q("-5/2"), "half_away")), (-2, 3, -3))
        self.assertEqual((x.fixed(q("-1/200"), 2, "half_away"), x.fixed(q("1.005"), 2)), ("-0.01", "1.01"))

    def test_exact_square_roots(self):
        self.assertEqual([x.sqrt_fixed("2", 10), x.sqrt_fixed("0.25", 0), x.sqrt_fixed("0", 3)], ["1.4142135624", "1", "0.000"])
        for i in range(2000):
            r = int(x.sqrt_fixed(i * i, 0))
            self.assertEqual(r, i)
        with self.assertRaises(ValueError):
            x.sqrt_fixed("-1", 2)

    def test_the_generator(self):
        a, b = Rng("s"), Rng("s")
        self.assertEqual([a.int(0, 9) for _ in range(50)], [b.int(0, 9) for _ in range(50)])
        g = Rng("cover")
        self.assertEqual({g.int(3, 7) for _ in range(500)}, {3, 4, 5, 6, 7})
        with self.assertRaises(ValueError):
            Rng("x").int(2, 1)


class Statistics(unittest.TestCase):
    def test_wilson_bounds_and_published_sample_sizes(self):
        for target, n in ((0.5, 4), (0.7, 9), (0.8, 16), (0.85, 22), (0.9, 35), (0.95, 73), (0.99, 381)):
            self.assertEqual(flawless_n(target), n)
        self.assertIsNone(flawless_n(1))
        for bad in ((0, 0), (5, 4), (1.5, 4), (True, 4)):
            self.assertIsNone(wilson(*bad))

    def test_the_sign_test(self):
        self.assertEqual([sign_test(0, 0), sign_test(5, 0), sign_test(3, 3), sign_test(8, 2)], [1, 0.0625, 1, 0.109375])
        for bad in ((-1, 5), (5, -5), (1.5, 2)):
            with self.assertRaises(TypeError):
                sign_test(*bad)
        p = sign_test(500, 700)  # between the bounds of a normal approximation
        self.assertTrue(5e-9 < p < 1.2e-8)
        self.assertTrue(0 < sign_test(400, 800) < 1e-28)
        self.assertEqual(sign_test(600, 600), 1)

    def test_the_bootstrap_draws_whole_families(self):
        few = [{"family": f"f{i % 3}", "value": i % 2} for i in range(100)]
        self.assertIsNone(cluster_bootstrap_mean(few, seed=1)["ci"])
        siblings = [{"family": f"f{i % 20}", "value": 1 if i % 20 < 10 else 0} for i in range(200)]
        alone = [r | {"family": f"u{i}"} for i, r in enumerate(siblings)]

        def width(rows):
            low, high = cluster_bootstrap_mean(rows, seed=1)["ci"]
            return high - low

        self.assertGreater(width(siblings), 2 * width(alone))
        self.assertEqual(cluster_bootstrap_mean(siblings, seed=1), cluster_bootstrap_mean(siblings, seed=1))
        with self.assertRaises(TypeError):
            cluster_bootstrap_mean(siblings, seed=None)

    def test_the_bootstrap_refuses_unusable_input(self):
        rows = [{"family": f"f{i}", "value": i} for i in range(12)]
        for bad in (math.nan, "1", None, math.inf, True):
            with self.assertRaises(TypeError):
                cluster_bootstrap_mean([*rows, {"family": "x", "value": bad}], seed=1)
        for options in ({"reps": 0}, {"min_families": 0}, {"level": 1}):
            with self.assertRaises(TypeError):
                cluster_bootstrap_mean(rows, seed=1, **options)

    def test_a_sum_is_a_fraction(self):
        from dsi_eval.finance.values import total

        self.assertEqual(total(["0.1"] * 10), Fraction(1))
