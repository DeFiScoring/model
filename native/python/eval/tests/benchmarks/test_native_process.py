"""A native runner reply must belong to the exact benchmark attempt."""

import unittest
from pathlib import Path
from unittest.mock import patch

from dsi_eval.benchmarks import native
from dsi_eval.core.canonical import digest, seal
from dsi_eval.core.errors import DsiError
from dsi_eval.runner.process import ProcessFailure


class NativeProcess(unittest.TestCase):
    def setUp(self):
        self.binary = {
            "schema": native.PROTOCOL,
            "executable": "/no/such/binary",
            "timeout_ms": 1000,
            "executable_sha256": "1" * 64,
            "runtime_sha256": "2" * 64,
            "worker_sha256": "3" * 64,
        }
        self.port = native.NativeBench(self.binary)

    def test_absent_process_is_unavailable_for_every_route(self):
        for action in native.ACTIONS:
            with self.subTest(action=action), self.assertRaisesRegex(DsiError, "benchmark_process_unavailable"):
                self.port.call(action, {})

    def reply(self, request, **changes):
        result = {
            "submitted": 1,
            "outcomes": {"completed": 1},
            "ledger_reservations": 1,
            "ledger_settlements": 1,
            "tokens_charged": 9,
            "parallel": 1,
            "context_tokens": 2048,
            "model_digest": digest({"model": "bench-control", "reply": "stand-in"}),
            "open_reservations": 0,
            "measurements": [{"index": 0, "wall_ms": 0, "prompt_tokens": 8, "output_tokens": 1}],
        }
        return seal(
            {
                "schema": native.PROTOCOL,
                "request_id": request["request_id"],
                "request_digest": digest(request),
                "action": request["action"],
                "source": "scripted",
                "wall_ms": 0,
                "process_peak_bytes": 100,
                "gpu_peak_bytes": None,
                "worker_sha256": self.binary["worker_sha256"],
                "runtime_sha256": self.binary["runtime_sha256"],
                "result": result,
                **changes,
            }
        )

    def test_each_control_has_no_measured_acceptance(self):
        for action in ("runtime", "reliability", "rates", "specialists"):
            with (
                self.subTest(action=action),
                patch.object(native.NativeBench, "_checked_command"),
                patch.object(native, "call_json", side_effect=lambda _, request, **limits: self.reply(request)),
            ):
                answer = self.port.call(action, {})
                self.assertEqual(answer["source"], "scripted")
                self.assertIsNone(answer["accepted_tasks"])

    def test_identity_replay_timing_and_unaccounted_work_fail(self):
        for changes in ({"request_id": "old"}, {"runtime_sha256": "4" * 64}, {"process_peak_bytes": -1}, {"gpu_peak_bytes": 0}, {"result": {"submitted": 1, "outcomes": {}}}):
            with (
                self.subTest(changes=changes),
                patch.object(native.NativeBench, "_checked_command"),
                patch.object(native, "call_json", side_effect=lambda _, request, changes=changes, **limits: self.reply(request, **changes)),
                self.assertRaises(DsiError),
            ):
                self.port.call("rates", {})

    def test_cpu_coverage_refuses_impossible_durations_and_capacity(self):
        for changes in (
            {"cpu_ms": -1, "visible_cpus": 4},
            {"cpu_ms": 100_000, "visible_cpus": 1},
            {"cpu_ms": 0, "visible_cpus": True},
            {"cpu_ms": 0, "visible_cpus": 0},
        ):
            with (
                self.subTest(changes=changes),
                patch.object(native.NativeBench, "_checked_command"),
                patch.object(native, "call_json", side_effect=lambda _, request, changes=changes, **limits: self.reply(request, **changes)),
                self.assertRaisesRegex(DsiError, "impossible_process_measurement"),
            ):
                self.port.call("runtime", {})

    def test_worker_scratch_is_private_and_cleaned_after_timeout(self):
        directories = []

        def timeout(_, request, **limits):
            scratch = Path(limits["env"]["TMPDIR"])
            self.assertEqual(set(limits["env"]), {"TMPDIR"})
            self.assertTrue(scratch.is_absolute())
            self.assertTrue(scratch.is_dir())
            directories.append(scratch)
            (scratch / "unfinished.jsonl").write_text("synthetic\n", "utf-8")
            raise ProcessFailure("tool_timeout")

        with (
            patch.object(native.NativeBench, "_checked_command"),
            patch.object(native, "call_json", side_effect=timeout),
            self.assertRaisesRegex(DsiError, "benchmark_tool_timeout"),
        ):
            self.port.call("mixed", {})

        self.assertEqual(len(directories), 1)
        self.assertFalse(directories[0].exists())

    def test_unavailable_scratch_refuses_before_launch(self):
        with (
            patch.object(native.NativeBench, "_checked_command"),
            patch.object(native, "TemporaryDirectory", side_effect=OSError),
            patch.object(native, "call_json") as launch,
            self.assertRaisesRegex(DsiError, "benchmark_scratch_unavailable"),
        ):
            self.port.call("mixed", {})

        launch.assert_not_called()

    def test_process_failures_are_typed(self):
        for code in ("tool_output", "tool_timeout", "tool_failed", "output_too_large"):
            with (
                self.subTest(code=code),
                patch.object(native.NativeBench, "_checked_command"),
                patch.object(native, "call_json", side_effect=ProcessFailure(code)),
                self.assertRaisesRegex(DsiError, f"benchmark_{code}"),
            ):
                self.port.call("specialists", {})
