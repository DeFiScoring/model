"""A load sweep reconciles loss, preserves schedule identity and cannot qualify a model."""

import unittest
from unittest.mock import patch

from dsi_eval.benchmarks import mixed
from dsi_eval.core.canonical import digest
from dsi_eval.core.errors import DsiError


def observation(work):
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
            "attempts": int(job["id"] < 4),
            "tokens_charged": 45 if job["id"] == 0 else 0,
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
        "ledger_reservations": 4,
        "ledger_settlements": 4,
        "outcomes": {"completed": 31, "cancelled": 1},
        "host_fingerprint": digest("host"),
        "model_digest": digest("standin"),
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
            report = mixed.measure(spec, {})
        one, two, eight = report["sweeps"]
        self.assertEqual((len(one["runs"]), len(two["runs"]), eight["state"]), (6, 6, "skipped"))
        self.assertIsNone(report["observed_operating_range"])
        self.assertIsNone(report["cost_per_accepted_micros"])
        self.assertEqual(one["runs"][0]["submitted"], 32)
        self.assertEqual(one["runs"][0]["timing"]["first_token_ms"]["samples"], 0)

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
            result["measurements"][0][field] += 1
            with self.subTest(field=field), self.assertRaisesRegex(DsiError, "mixed_unreconciled_totals"):
                mixed._check_rows(work, result)

    def test_mixed_sweep_refuses_runtime_substitution(self):
        spec = {"synthetic": True, "loads": [1, 2], "repeats": 3, "memory_budget_bytes": 240 * 1024**2}

        def replay(_, work):
            return {**observation(work), "runtime_sha256": digest(work["parallel"])}

        with patch.object(mixed, "NativeBench") as adapter:
            adapter.return_value.call.side_effect = replay
            with self.assertRaisesRegex(DsiError, "mixed_host_or_model_changed"):
                mixed.measure(spec, {})
