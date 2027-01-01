"""A load sweep reconciles loss, preserves schedule identity and cannot qualify a model."""

import unittest
from unittest.mock import patch

from dsi_eval.benchmarks import mixed, native
from dsi_eval.core.canonical import digest
from dsi_eval.core.errors import DsiError

IDENTITY = {
    "host_fingerprint": digest("host"),
    "visible_cpus": 4,
    "cpu_quota_millicores": 4000,
    "memory_ceiling_bytes": 4 * 1024**3,
    "model_digest": native.MIXED_MODEL,
    "quantization": None,
    "fixture_policy_sha256": digest("independent test fixture"),
}
PROCESS = {
    "mixed_identity": IDENTITY,
    "executable_sha256": digest("executable"),
    "runtime_sha256": digest("runtime"),
    "worker_sha256": digest("worker"),
}


def observation(work):
    charged = next(j["id"] for j in work["jobs"] if j["kind"] == "generation")
    rows = [
        {
            **job,
            "status": "cancelled" if job["cancel_after_ms"] is not None else "completed",
            "checked": job["cancel_after_ms"] is None,
            "wall_ms": 4,
            "admission_delay_ms": 0,
            "queue_ms": 1,
            "service_ms": 3,
            "first_token_ms": None,
            "cancel_to_return_ms": None,
            "attempts": int(job["id"] == charged),
            "tokens_charged": 45 if job["id"] == charged else 0,
        }
        for job in work["jobs"]
    ]
    result = {
        "schedule_digest": digest(work["jobs"]),
        "measurements": rows,
        "open_reservations": 0,
        "tokens_charged": 45,
        "work_ms": 6500,
        "work_cpu_ms": 110,
        "warmup_ms": 10 if work.get("warm") else None,
        "ledger_reservations": 1,
        "ledger_settlements": 1,
        "outcomes": {"completed": 31, "cancelled": 1},
        "mixed_identity": dict(IDENTITY),
        "lookup_requests": 32,
        "lookup_queries": 32,
    }
    return {
        "result": result,
        "digest": digest(result),
        "process_peak_bytes": 4_000_000,
        "process_cpu_ms": 120,
        "visible_cpus": 4,
        "worker_ms": 6600,
        "external_ms": 6700,
        "worker_sha256": digest("worker"),
        "runtime_sha256": digest("runtime"),
    }


class MixedWorkload(unittest.TestCase):
    def test_seed_window_and_all_loads_share_the_same_cases(self):
        plan = mixed.schedule(299)
        self.assertEqual(plan, mixed.schedule(299))
        self.assertNotEqual(plan, mixed.schedule(300))
        self.assertEqual({row["phase"] for row in plan}, set(mixed.PHASES))
        self.assertEqual({row["kind"] for row in plan}, set(mixed.KINDS))
        self.assertEqual(len([row for row in plan if row["cancel_after_ms"]]), 1)

    def test_cold_warm_repetitions_memory_preflight_and_unknown_model_capacity(self):
        spec = {"synthetic": True, "loads": [8, 1, 2], "repeats": 3, "memory_budget_bytes": 240 * 1024**2}
        with patch.object(mixed, "NativeBench") as adapter:
            adapter.return_value.call.side_effect = lambda _, work: observation(work)
            report = mixed.measure(spec, PROCESS)
        one, two, eight = report["sweeps"]
        self.assertEqual((len(one["runs"]), len(two["runs"]), eight["state"]), (6, 6, "skipped"))
        self.assertIsNone(report["observed_operating_range"])
        self.assertIsNone(report["cost_per_accepted_micros"])
        self.assertEqual(one["runs"][0]["submitted"], 32)
        self.assertEqual(one["runs"][0]["timing"]["first_token_ms"]["samples"], 0)
        self.assertEqual(one["runs"][0]["plateau"], {"window_ms": 1800, "submitted": 12, "verified_inside_window": 11, "fixture_verified_per_second": 6.111})
        self.assertEqual(report["plan"]["identity"], IDENTITY)

    def test_missing_work_fake_acceptance_and_leaked_resources_do_not_reconcile(self):
        work = {"jobs": mixed.schedule(299)}
        for problem in ("lost", "checked", "open", "wrong_counts"):
            result = observation(work)["result"]
            if problem == "lost":
                result["measurements"].pop()
            elif problem == "checked":
                next(row for row in result["measurements"] if row["status"] == "cancelled")["checked"] = True
            elif problem == "open":
                result["open_reservations"] = 1
            else:
                result["outcomes"]["cancelled"] = 0
            with self.subTest(problem=problem), self.assertRaises(DsiError):
                mixed._check_rows(work, result)

    def test_latency_cannot_exceed_its_clock_or_elapsed_parent(self):
        work = {"jobs": mixed.schedule(299)}
        for change in (
            {"queue_ms": 8},
            {"first_token_ms": 100},
            {"cancel_to_return_ms": 50},
            {"wall_ms": 20_000},
            {"queue_ms": None, "service_ms": None},
        ):
            result = observation(work)["result"]
            result["measurements"][0].update(change)
            with self.subTest(change=change), self.assertRaises(DsiError):
                mixed._check_rows(work, result)
        result = observation(work)["result"]
        result["work_ms"] = 20
        with self.assertRaises(DsiError):
            mixed._check_rows(work, result)

    def test_tokens_and_attempts_reconcile_across_the_workload(self):
        work = {"jobs": mixed.schedule(299)}
        for field in ("tokens_charged", "attempts"):
            result = observation(work)["result"]
            row = next(r for r in result["measurements"] if r["kind"] == "review")
            row["attempts"] = 1
            if field == "tokens_charged":
                result["ledger_reservations"] += 1
                result["ledger_settlements"] += 1
            row[field] += 1
            with self.subTest(field=field), self.assertRaisesRegex(DsiError, "mixed_unreconciled_totals"):
                mixed._check_rows(work, result)

    def test_mixed_sweep_refuses_runtime_substitution(self):
        spec = {"synthetic": True, "loads": [1, 2], "repeats": 3, "memory_budget_bytes": 240 * 1024**2}

        def replay(_, work):
            return {**observation(work), "runtime_sha256": digest(work["parallel"])}

        with patch.object(mixed, "NativeBench") as adapter:
            adapter.return_value.call.side_effect = replay
            with self.assertRaisesRegex(DsiError, "mixed_host_or_model_changed"):
                mixed.measure(spec, PROCESS)

    def test_completed_work_cannot_exceed_its_deadline_or_model_attempts(self):
        work = {"jobs": mixed.schedule(299)}
        for problem in ("deadline", "attempts", "nonfinite"):
            result = observation(work)["result"]
            row = next(r for r in result["measurements"] if r["kind"] == "lookup")
            if problem == "deadline":
                row["service_ms"] = 900
                row["wall_ms"] = 901
            elif problem == "attempts":
                row["attempts"] += 1
                result["ledger_reservations"] += 1
                result["ledger_settlements"] += 1
            else:
                row["admission_delay_ms"] = float("nan")
            with self.subTest(problem=problem), self.assertRaises(DsiError):
                mixed._check_rows(work, result)

    def test_every_load_must_match_the_predeclared_host(self):
        spec = {"synthetic": True, "loads": [1, 2], "memory_budget_bytes": 240 * 1024**2}
        with patch.object(mixed, "NativeBench") as adapter:
            adapter.return_value.call.side_effect = lambda _, work: observation(work)
            with self.assertRaisesRegex(DsiError, "missing_mixed_registration"):
                mixed.measure(spec, {})
            adapter.return_value.call.assert_not_called()
        for field, value in (("visible_cpus", True), ("host_fingerprint", digest("substituted")), ("fixture_policy_sha256", digest("different test"))):

            def replay(_, work, field=field, value=value):
                reply = observation(work)
                reply["result"]["mixed_identity"][field] = value
                return reply

            with self.subTest(field=field), patch.object(mixed, "NativeBench") as adapter:
                adapter.return_value.call.side_effect = replay
                with self.assertRaisesRegex(DsiError, "mixed_host_or_model_changed"):
                    mixed.measure(spec, PROCESS)
