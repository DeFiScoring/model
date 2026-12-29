"""Invalid observations cannot authorize the next step."""

import unittest

from dsi_eval.portfolio.resources import resource_verdict
from tests.portfolio.test_research import LIMITS, WEIGHTS, trial


def verdict(*trials, limits=LIMITS):
    return resource_verdict(trials, limits, weights=WEIGHTS, host="h")


class ResourceBinding(unittest.TestCase):
    def test_impossible_measurements_never_pass(self):
        for invalid in ({"peak_bytes": -1}, {"peak_bytes": 100.5}, {"warm": {"ttft_ms_p95": -50}},
                        {"warm": {"ttft_ms_p95": 1400, "wall_ms_p95": 1}}, {"warm": "bad"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(verdict(trial(1), trial(2, **invalid))["verdict"], "defer")

    def test_build_replacement_cannot_pass_or_stop(self):
        other = {"weights_sha256": WEIGHTS, "runtime_sha256": "5" * 64}
        for swap in (0, 100):
            self.assertEqual(verdict(trial(1), trial(2, identity=other, swap_bytes=swap))["verdict"], "defer")

    def test_unregistered_or_repeated_loads_defer(self):
        self.assertEqual(verdict(trial(1), trial(2), trial(3))["verdict"], "defer")
        self.assertEqual(verdict(trial(1), trial(2), trial(2))["verdict"], "defer")

    def test_population_and_gpu_coverage_are_explicit(self):
        same = verdict(trial(1), trial(2))
        self.assertEqual(same, verdict(trial(2), trial(1)))
        self.assertEqual(set(same["by_load"]), {"1", "2"})
        self.assertEqual(verdict(trial(1), trial(2, gpu=None))["verdict"], "go")
        self.assertEqual(verdict(trial(1), trial(2, gpu={"samples": 1, "peak_bytes": None, "utilization_basis_points": 10001}))["verdict"], "defer")
        self.assertEqual(verdict(trial(1), trial(2, warm={"ttft_samples": 21}))["verdict"], "defer")
        limits = {**LIMITS, "registration": {**LIMITS["registration"], "latency_population": "independent"}}
        a = trial(1, warm={"latency_population": "independent"})
        b = trial(2, warm={"latency_population": "independent", "ttft_ms_p95": 1400, "wall_ms_p95": 1})
        self.assertEqual(verdict(a, b, limits=limits)["verdict"], "go")

    def test_repeated_id_and_legacy_evidence_defer(self):
        a = trial(1)
        self.assertEqual(verdict(a, trial(2, measurement_id=a["measurement_id"]))["verdict"], "defer")
        old_limits = {k: v for k, v in LIMITS.items() if k != "registration"}
        self.assertEqual(verdict(a, trial(2), limits=old_limits)["verdict"], "defer")
