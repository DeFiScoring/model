"""Inventory, runtime bench and reliability checks. The servers here are stubs with real processes, not models.

Translated from the later cases of test/hardware/hardware.test.mjs.
"""

import copy
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dsi_eval.benchmarks import __main__ as command
from dsi_eval.benchmarks import inventory as inventory_module
from dsi_eval.benchmarks import reliability as checks
from dsi_eval.benchmarks import runtime, served
from dsi_eval.benchmarks.inventory import inventory
from dsi_eval.benchmarks.reliability import CHECKS, reliability
from dsi_eval.core.canonical import digest, sealed, sha256
from dsi_eval.core.errors import ROOT, DsiError
from tests import legacy
from tests.benchmarks.stub_runtime import StubRuntime, end_left, spec
from tests.benchmarks.test_hardware import Case

LINUX = sys.platform == "linux"


def committed(name):
    return json.loads((ROOT / "benchmarks" / name).read_bytes())


def program(folder, name, text):
    file = Path(folder, name)
    file.write_text(f"#!/bin/sh\n{text}\n")
    file.chmod(0o700)


class Inventory(Case):
    def setUp(self):
        self.bin, self.weights = (self.enterContext(tempfile.TemporaryDirectory()) for _ in range(2))
        self.known = {"id": "one", "licence": {"reviewed": False}, "files": [{"sha256": sha256("w")}, {"sha256": None}]}

    def read(self, *folders, **over):
        return inventory(folders, **{"env": {"PATH": self.bin}, "candidates": [self.known], **over})

    def test_a_runtime_and_a_model_file_are_shown_without_approval_or_folder(self):
        program(self.bin, "llama-server", "echo 'version: 7' >&2")
        Path(self.weights, "a.gguf").write_text("w")
        Path(self.weights, "notes.txt").write_text("w")
        got = self.read(self.weights)
        rows = [(r["name"], r["installed"], r.get("version")) for r in got["runtimes"]]
        self.assertEqual(rows, [("llama-server", True, "version: 7"), ("mlx_lm.server", False, None), ("vllm", False, None), ("ollama", False, None)])
        self.assertEqual(got["models"], [{"file": "a.gguf", "size_bytes": 1, "sha256": sha256("w"), "candidate": "one", "approved": False}])
        self.assertNotIn(self.weights, json.dumps(got))
        self.assertNotIn(self.bin, json.dumps(got))

    def test_only_a_known_file_with_a_reviewed_licence_is_approved(self):
        Path(self.weights, "a.gguf").write_text("w")
        Path(self.weights, "b.safetensors").write_text("other")
        for reviewed, wanted in ((True, True), ("yes", False), (False, False), ('{"kind":"a","n":9007199254740993}', False), (None, False)):
            self.known["licence"]["reviewed"] = reviewed
            self.assertEqual([m["approved"] for m in self.read(self.weights)["models"]], [wanted, False], reviewed)

    def test_folders_are_searched_to_a_depth_and_links_are_not_followed(self):
        deep = Path(self.weights, "1/2/3/4")
        deep.mkdir(parents=True)
        (deep / "too-deep.gguf").write_text("x")
        (deep.parent / "deep.gguf").write_text("x")
        Path(self.weights, "link.gguf").symlink_to(deep / "too-deep.gguf")
        Path(self.weights, "loop").symlink_to(self.weights)
        self.assertEqual([m["file"] for m in self.read(self.weights, "/nonexistent")["models"]], ["deep.gguf"])

    def test_programs_come_from_absolute_folders_only_and_may_fail(self):
        program(self.bin, "ollama", "echo 'not a version'; exit 3")
        program(self.bin, "vllm", f"printf '\\n  %s\\n' {'v' * 300}")
        Path(self.bin, "mlx_lm.server").write_text("not executable")
        got = {r["name"]: r for r in self.read()["runtimes"]}
        self.assertEqual((got["ollama"]["installed"], got["ollama"]["version"], got["vllm"]["version"]), (True, None, "v" * 200))
        self.assertFalse(got["mlx_lm.server"]["installed"])
        relative = os.path.relpath(self.bin)
        self.assertFalse(any(r["installed"] for r in self.read(env={"PATH": relative})["runtimes"]))
        self.assertFalse(any(r["installed"] for r in self.read(env={})["runtimes"]))

    def test_an_accelerator_is_read_or_unknown_but_never_absent(self):
        self.assertEqual(self.read()["accelerators"], {"state": "no_tool_found", "list": []})
        program(self.bin, "nvidia-smi", "echo 'Made-up card, 24 MiB'")
        self.assertEqual(self.read()["accelerators"], {"state": "read", "list": ["Made-up card, 24 MiB"]})
        program(self.bin, "nvidia-smi", "echo 'no driver'; exit 9")
        self.assertEqual(self.read()["accelerators"], {"state": "tool_failed", "list": []})
        self.assertEqual(inventory_module._accelerators([], "darwin")["state"], "shared_with_processor")

    def test_the_memory_limit_counts_only_below_the_memory(self):
        file = Path(self.weights, "limit")
        with mock.patch.object(inventory_module, "_LIMITS", (str(file),)):
            for text, wanted in (("max\n", None), ("100\n", 100), ("1000\n", None), ("2000", None)):
                file.write_text(text)
                self.assertEqual(inventory_module._memory_limit(1000), wanted, text)
            file.unlink()
            self.assertIsNone(inventory_module._memory_limit(1000))

    def test_the_command_prints_it(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(command.main(["inventory", self.weights]), 0)
        self.assertEqual(json.loads(out.getvalue())["schema"], "dsi.inventory.v1")

    @unittest.skipUnless(legacy.available(), "needs Node and npm ci")
    def test_same_as_the_old_code(self):
        program(self.bin, "llama-server", "echo 'version: 7' >&2")
        program(self.bin, "ollama", "echo; echo ' ollama 1 '")
        program(self.bin, "nvidia-smi", "echo 'Card, 1 MiB'; echo 'Card, 2 MiB'")
        Path(self.weights, "a.gguf").write_text("w")
        old = legacy.one("benchmarks/hardware/inventory.mjs", "inventory", {"model_dirs": [self.weights], "env": {"PATH": self.bin}, "candidates": [self.known]})
        self.assertEqual(self.read(self.weights), old)


class Committed(unittest.TestCase):
    def test_the_runtime_result_is_sealed_and_claims_no_success(self):
        self.assertRaisesRegex(DsiError, "synthetic_weights_only", runtime.measure, StubRuntime(), {"models": []})
        row = committed("hardware/runtime-synthetic.v1.json")
        self.assertTrue(sealed(row))
        self.assertEqual(row["digest"], digest({k: v for k, v in row.items() if k != "digest"}))
        self.assertEqual((row["synthetic"], row["weights"]), (True, "random"))
        self.assertEqual([row["task_success"], row["cost_per_correct_task"], row["energy_wh"], row["same_token_budget"]["quality"]], [None] * 4)

    def test_the_reliability_result_is_sealed_and_has_these_checks(self):
        row = committed("hardware/reliability-synthetic.v1.json")
        self.assertTrue(sealed(row))
        self.assertEqual([r["id"] for r in row["rows"]], list(CHECKS))
        self.assertEqual((row["passed"], row["failed"]), (sum(r["outcome"] == "passed" for r in row["rows"]), 0))
        self.assertEqual((len(CHECKS), row["quality"]), (15, None))


def shape(value):
    """Names and structure without the numbers. An empty value can stand for anything."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    return [shape(value[0])] if isinstance(value, list) and value else "value"


@unittest.skipUnless(LINUX, "reads /proc")
class Bench(unittest.TestCase):
    def test_the_stub_run_has_the_form_of_the_committed_result(self):
        steps = []
        got, old = runtime.measure(StubRuntime(), spec(), on_step=steps.append), committed("hardware/runtime-synthetic.v1.json")
        self.assertTrue(sealed(got))
        self.assertIs(got.pop("stub"), True)
        wanted = shape(old)
        wanted["models"][0]["extra"] = "value"
        wanted["supervisor"] = shape(dict.fromkeys(("loads", "hits", "evictions", "crashes", "refused", "over_reservation", "forgotten"), 0))
        self.assertEqual(shape(got), wanted)
        self.assertEqual(steps, ["context", "concurrency", "same_token_budget", "cancel", "structured", "memory", "restart"])
        # Two repeats: the second model, the main one, and both again. The restart is the fifth load.
        self.assertEqual((got["load"]["evictions"], got["supervisor"]["loads"], got["supervisor"]["crashes"]), (3, 5, 1))
        self.assertEqual([r["at_once"] for r in got["concurrency"]], [1, 2])  # 8 is more than the 4 slots
        self.assertEqual([r["requests"] for r in got["concurrency"]], [16, 16])
        self.assertEqual([r["prompt_tokens"] for r in got["context"]], [100, 1500])
        self.assertEqual(got["same_token_budget"]["one_call"]["tokens"], got["same_token_budget"]["four_calls"]["tokens"])
        self.assertEqual({k: v["cancelled"] for k, v in got["cancel"].items()}, {"prompt": 2, "answer": 2})
        self.assertEqual(got["structured"]["room_for_256_tokens"], {"attempts": 12, "valid": 12, "cut_off": 0, "invalid": 0, "backend_error": 0})
        self.assertEqual((got["restart"]["running_request"], got["restart"]["new_pid"]), ("backend_error", True))

    def test_one_model_has_no_switch_and_a_wrong_answer_is_invalid(self):
        one = spec(repeats=1, contexts=[1500], concurrency=[1])
        got = runtime.measure(StubRuntime("wrong_schema"), {**one, "models": one["models"][:1]}, memory=lambda pid: {"peak_bytes": None})
        self.assertEqual((got["load"]["switch_ms_p50"], got["load"]["evictions"]), (None, 0))
        self.assertEqual(got["structured"]["room_for_256_tokens"], {"attempts": 6, "valid": 0, "cut_off": 0, "invalid": 6, "backend_error": 0})
        self.assertIsNone(got["memory"]["growth_over_24_prompts_bytes"])

    def test_refusals(self):
        for run in (runtime.measure, reliability):
            for given, wanted in ((None, "no_runtime_connected"), (StubRuntime(), None)):
                with self.assertRaises(DsiError) as caught:
                    run(given, spec(synthetic="yes"))
                self.assertEqual((caught.exception.kind, caught.exception.code), ("refused", "synthetic_weights_only"))
                if wanted:
                    with self.assertRaises(DsiError) as caught:
                        run(given, spec())
                    self.assertEqual((caught.exception.exit, caught.exception.code), (6, wanted))
        self.assertRaisesRegex(DsiError, "bad_count", runtime.measure, StubRuntime(), spec(repeats=0))
        self.assertRaisesRegex(DsiError, "two_models_required", reliability, StubRuntime(), spec(models=spec()["models"][:1]))

    def test_every_server_ends_when_a_step_breaks(self):
        def broken(_):
            raise RuntimeError("made up")

        stub = StubRuntime()
        self.assertRaisesRegex(RuntimeError, "made up", runtime.measure, stub, spec(repeats=1), on_step=broken)
        self.assertFalse(any(served.alive(pid) for s in stub.made for _, pid in s.started()))

    def test_the_command_says_that_no_runtime_is_connected(self):
        with tempfile.TemporaryDirectory() as folder:
            for text, code in ((json.dumps(spec()), 6), (json.dumps(spec(synthetic=False)), 3), ("[]", 2), ("{", 2)):
                file = Path(folder, "spec.json")
                file.write_text(text)
                for action in ("runtime", "reliability"):
                    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                        self.assertEqual(command.main([action, str(file)]), code, (action, text[:20]))


@unittest.skipUnless(LINUX, "reads /proc")
class Reliability(unittest.TestCase):
    def failed(self, *faults):
        self.addCleanup(end_left)
        got = reliability(StubRuntime(*faults), spec())
        self.assertTrue(sealed(got))
        self.assertEqual(got["passed"] + got["failed"], 15)
        return {r["id"]: r["measured"] for r in got["rows"] if r["outcome"] == "failed"}

    def test_a_stub_that_follows_the_rules_passes(self):
        got = reliability(StubRuntime(), spec())
        self.assertEqual((got["passed"], got["failed"], got["stub"], got["quality"]), (15, 0, True, None), [r for r in got["rows"] if r["outcome"] == "failed"])
        rows = {r["id"]: r["measured"] for r in got["rows"]}
        self.assertIs(rows["the_server_keeps_the_last_prompt_in_memory"]["holds_prompt_text"], True)
        self.assertEqual({k: set(v) for k, v in rows.items()}, {r["id"]: set(r["measured"]) for r in committed("hardware/reliability-synthetic.v1.json")["rows"]})

    def test_each_fault_fails_its_check(self):
        faults = {
            "ignores_memory": "wrong_reservation_is_refused",
            "no_limit": "prompt_over_the_context_is_refused",
            "over_the_limit": "answer_stops_at_the_limit_and_says_so",
            "drifting_counts": "token_counts_match_for_the_same_prompt",
            "lost_piece": "streamed_pieces_equal_the_answer",
            "late_piece": "nothing_is_streamed_after_a_stop",
            "wrong_schema": "structured_output_is_valid_or_refused",
            "wrong_once": "structured_output_is_valid_or_refused",
            "forgets_without_ending": "forget_ends_the_process_and_its_memory",
            "evicts_busy": "a_model_in_use_is_not_evicted_and_an_idle_one_is",
            "restarts_for_ever": "repeated_crashes_stop_the_restarts",
            "leaves_a_process": "closing_leaves_no_process",
        }
        for fault, check in faults.items():
            with self.subTest(fault):
                self.assertIn(check, self.failed(fault))

    def test_a_server_that_is_not_ended_fails_both_forget_checks(self):
        failed = self.failed("keeps_forgotten")
        self.assertLessEqual({"forget_ends_the_process_and_its_memory", "cancel_with_forget_frees_the_processor"}, set(failed))

    def test_memory_over_or_without_a_number_fails(self):
        for used in (None, 10**12):
            with mock.patch.object(checks, "resident_bytes", return_value=used):
                bench = object.__new__(checks._Checks)
                bench.main, bench.most = spec()["models"][0], 100
                bench.lease, bench.ask = mock.Mock(pid=1), lambda *_, **__: {}
                self.assertFalse(bench.memory_within_reservation()[0])

    def test_a_broken_check_is_a_failed_row_without_its_message(self):
        def secret():
            raise ValueError("/home/someone")

        self.assertEqual(checks._row("x", secret), {"id": "x", "outcome": "failed", "measured": {"error": "error"}})

    def test_the_low_reservation_uses_its_own_socket(self):
        low = checks._low(spec()["models"][1])
        self.assertEqual((low["target"]["socket"], low["required_bytes"]), ("/run/b-low.sock", 4_000_000))


class Helpers(unittest.TestCase):
    @unittest.skipUnless(LINUX, "reads /proc")
    def test_processes(self):
        code = "import sys; kept = sys.stdin.readline(); print('ready', flush=True); sys.stdin.readline()"
        with subprocess.Popen([sys.executable, "-I", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            child.stdin.write("needle-one\n")
            child.stdin.flush()
            child.stdout.readline()
            self.assertIs(served.memory_holds(child.pid, "needle-one"), True)
            self.assertIs(served.memory_holds(child.pid, "needle-two"), False)
            with mock.patch.object(served.os, "pread", side_effect=OSError):
                self.assertIsNone(served.memory_holds(child.pid, "needle-one"), "memory that nobody could read")
            self.assertGreater(served.resident_bytes(child.pid), 10**6)
            self.assertGreater(served.open_files(child.pid), 2)
            self.assertTrue(served.alive(child.pid))
            self.assertIsNotNone(served.idle_after(child.pid, time.perf_counter()))
            child.kill()
            time.sleep(0.05)
            self.assertFalse(served.alive(child.pid), "a process that ended and was not collected")
        unknown = [f(child.pid) for f in (served.resident_bytes, served.open_files, served.ticks)]
        self.assertEqual([*unknown, served.memory_holds(child.pid, "x"), served.idle_after(child.pid, 0)], [None] * 5)

    @unittest.skipUnless(LINUX, "reads /proc")
    def test_a_process_that_stays_busy_has_no_idle_time(self):
        with subprocess.Popen([sys.executable, "-I", "-c", "while True: pass"]) as child:
            self.assertIsNone(served.idle_after(child.pid, time.perf_counter(), limit_s=0.3))
            child.kill()

    def test_an_answer_follows_the_schema_or_not(self):
        schema = checks.SCHEMA
        for text, wanted in (
            ('{"kind":"a","n":1}', True),
            ('{"kind":"c","n":1}', False),
            ('{"kind":"a"}', False),
            ('{"kind":"a","n":true}', False),
            ('{"kind":"a","n":NaN}', False),
            ("{", False),
            (None, False),
        ):
            self.assertIs(served.follows(text, schema), wanted, text)

    def test_token_counts_must_grow(self):
        class Flat:
            def generate(self, content, **_):
                return {"tokens_in": 5, "tokens_out": 1}

        bench = runtime._Bench([], [], [], 1, None, mock.Mock(provider=Flat()), lambda _: {})
        self.assertRaisesRegex(DsiError, "token_counts_do_not_grow", bench.size)

    @unittest.skipUnless(legacy.available(), "needs Node and npm ci")
    def test_schema_check_is_the_old_one(self):
        draw, calls, wanted = random.Random(3), [], []  # noqa: S311
        values = [True, False, None, 0, 1, 1.0, 1.5, -2, 2**53, "a", "c", "x" * 12, "x" * 13, "\U0001f600" * 12, [], ["a"], ["a"] * 4, {}, [1]]
        for _ in range(600):
            schema = copy.deepcopy(draw.choice([*runtime.SCHEMAS, checks.SCHEMA]))
            names = [*schema["properties"], "more"]
            value = {k: draw.choice(values) for k in names if draw.random() < (0.1 if k == "more" else 0.95)}
            calls.append({"module": "src/inference/structured.mjs", "export": "validateAgainst", "args": [value, schema]})
            wanted.append(served.follows(json.dumps(value), schema))
        self.assertEqual([r["ok"] == [] for r in legacy.call(calls)], wanted)
        self.assertGreater(sum(wanted), 20)


del Case
