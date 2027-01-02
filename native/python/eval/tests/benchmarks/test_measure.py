"""The measuring tool, with small real processes."""

import io
import json
import os
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from dsi_eval.benchmarks import host, measure
from dsi_eval.benchmarks.measure import Work, call_of, compare
from dsi_eval.core.canonical import seal, sha256
from tests import legacy
from tests.benchmarks import legacy_workload, output_load
from tests.benchmarks.test_hardware import Case


def upper(data):
    return data.upper()


def python(code, data=b"", **over):
    return Work("test", (sys.executable, "-I", "-S", "-c", code), data, **over)


class Measure(Case):
    def run_work(self, work, runs=2, timeout_s=20, **over):
        return measure.measure(work, runs=runs, timeout_s=timeout_s, **over)

    def test_one_and_two_times_the_load_with_equal_work_in_each_lane(self):
        r = self.run_work(call_of(upper, b"abc"), runs=3)
        self.assertEqual([(x["load"], x["planned"], x["completed"], x["kind"]) for x in r["rows"]], [(1, 3, 3, "real"), (2, 6, 6, "real")])
        self.assertEqual((r["input_digest"], r["rows"][0]["output_digest"]), (sha256("abc"), sha256("ABC")))
        for row in r["rows"]:
            self.assertGreater(row["wall_ms_p95"], 0)
            self.assertGreaterEqual(row["wall_ms_p95"], row["wall_ms_p50"])
            self.assertGreater(row["cpu_ms_p50"], 0)
            self.assertGreater(row["throughput_per_s"], 0)
        self.assertRegex(r["source"]["commit"], r"\A[0-9a-f]{40}\Z")
        self.assertIsInstance(r["source"]["changed_files"], bool)

    def test_large_outputs_are_hashed_without_copying_into_the_controller(self):
        tracemalloc.start()
        try:
            row = self.run_work(output_load.output_work(), runs=1, loads=(2,))["rows"][0]
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual((row["completed"], row["output_digest"]), (2, output_load.OUTPUT_SHA256))
        self.assertLess(peak, 2 * 1024**2)

    def test_two_lanes_really_run_at_the_same_time(self):
        rows = self.run_work(python("import time; time.sleep(0.5)"), runs=1)["rows"]
        self.assertGreater(rows[1]["throughput_per_s"], rows[0]["throughput_per_s"] * 1.3)
        self.assertGreater(rows[0]["wall_ms_p50"], 495)
        self.assertLess(rows[0]["cpu_ms_p50"], 400)

    @unittest.skipUnless(sys.platform == "linux", "the limits of the reading are those of Linux")
    def test_peak_memory_is_of_the_command_and_not_of_this_process(self):
        ballast = bytearray(120_000_000)
        small, large = (self.run_work(python(code), runs=1, loads=(1,))["rows"][0] for code in ("pass", "x = bytearray(80_000_000)"))
        self.assertEqual(len(ballast), 120_000_000)
        self.assertLess(small["peak_rss_bytes"] or small["peak_rss_at_most_bytes"], 40_000_000)
        self.assertGreater(large["peak_rss_bytes"], 80_000_000)
        self.assertLess(large["peak_rss_bytes"], 120_000_000)
        tiny = self.run_work(Work("true", ("true",)), runs=1, loads=(1,))["rows"][0]
        self.assertEqual((tiny["peak_rss_bytes"], tiny["peak_rss_state"]), (None, "below_what_can_be_seen"))

    def test_failures_timeouts_and_cancelled_runs_are_counted_apart(self):
        failed = self.run_work(python("raise SystemExit(3)"))["rows"][0]
        self.assertEqual([failed[k] for k in ("completed", "failed", "timeouts", "cancelled")], [0, 2, 0, 0])
        self.assertEqual([failed[k] for k in ("wall_ms_p50", "throughput_per_s", "peak_rss_bytes", "cpu_ms_total", "output_digest")], [None] * 5)
        slow = self.run_work(python("import time; time.sleep(30)"), runs=1, timeout_s=0.2)["rows"][0]
        self.assertEqual([slow[k] for k in ("completed", "failed", "timeouts", "cancelled")], [0, 0, 1, 0])
        killed = self.run_work(python("import os; os.kill(os.getpid(), 9)"), runs=1)["rows"][0]
        self.assertEqual(killed["failed"], 1)

    def test_a_cancelled_level_keeps_its_runs_and_the_next_one_is_unrun(self):
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        rows = self.run_work(python("import time; time.sleep(30)"), runs=3, cancel=cancel)["rows"]
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual((rows[0]["kind"], rows[0]["cancelled"], rows[0]["completed"]), ("real", 3, 0))
        self.assertEqual((rows[1]["kind"], rows[1]["reason"], rows[1]["completed"]), ("unrun", "cancelled", None))

    def test_a_timeout_also_stops_what_the_command_started(self):
        with tempfile.TemporaryDirectory(prefix="dsi-eval-") as folder:
            mark = Path(folder) / "pid"
            code = f"import subprocess,sys;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);open({str(mark)!r},'w').write(str(p.pid));p.wait()"
            self.run_work(python(code), runs=1, timeout_s=1.5, loads=(1,))
            child = int(mark.read_text())
        for _ in range(100):
            try:
                state = Path(f"/proc/{child}/stat").read_text().rpartition(")")[2].split()[0] if Path("/proc").is_dir() else os.kill(child, 0)
            except OSError:
                return
            if state == "Z":
                return
            time.sleep(0.05)
        self.fail("the grandchild still runs")

    def test_a_command_that_is_not_there_is_unrun_and_not_zero(self):
        for row in self.run_work(Work("none", ("dsi-no-such-command",)))["rows"]:
            self.assertEqual((row["kind"], row["reason"]), ("unrun", "command_not_found"))
            self.assertTrue(all(row[k] is None for k in ("completed", "failed", "wall_ms_p50", "throughput_per_s", "peak_rss_bytes")))

    def test_bad_options_and_functions_without_a_name_are_refused(self):
        work = python("pass")
        for over in ({"runs": 0}, {"runs": True}, {"timeout_s": 0}, {"loads": (0,)}):
            self.refuses("bad_measurement", self.run_work, work, **over)
        self.refuses("bad_measurement", self.run_work, python("pass", kind="measured"))
        self.refuses("bad_measurement", self.run_work, Work("x", ()))
        self.refuses("function_not_importable", call_of, lambda data: data)
        self.refuses("function_not_importable", call_of, self.run_work)

    def test_results_that_differ_between_runs_have_no_digest(self):
        self.assertIsNone(self.run_work(python("import os; print(os.getpid())"), loads=(1,))["rows"][0]["output_digest"])


class Compare(Case):
    @classmethod
    def setUpClass(cls):
        cls.real = measure.measure(call_of(upper, b"abc"), runs=1, timeout_s=20)

    def changed(self, row=None, **over):
        rows = [{**r, **(row or {})} for r in self.real["rows"]]
        return seal({**self.real, "rows": rows, **over})

    def test_equal_work_gives_ratios(self):
        p50 = self.real["rows"][0]["wall_ms_p50"] * 2
        twice = self.changed({"wall_ms_p50": p50, "wall_ms_p95": p50})
        r = compare(self.real, twice)
        self.assertEqual((r["rows"][0]["wall_ms_p50_ratio"], r["rows"][0]["kind"], r["input_digest"]), (2, "real", self.real["input_digest"]))

    def test_resealed_impossible_measurements_cannot_produce_a_ratio(self):
        for change in (
            {"wall_ms_p50": -1},
            {"wall_ms_p50": 4, "wall_ms_p95": 1},
            {"cpu_ms_p50": True},
            {"peak_rss_bytes": -1},
            {"throughput_per_s": "fast"},
            {"failed": 1},
        ):
            with self.subTest(change=change):
                self.refuses("impossible_measurement", compare, self.real, self.changed(change))

    def test_unequal_work_is_refused(self):
        self.refuses("stub_compared_with_real", compare, self.real, self.changed({"kind": "stub"}))
        self.refuses("stub_compared_with_real", compare, self.changed({"kind": "stub"}), self.real)
        self.refuses("row_did_not_run", compare, self.real, self.changed({"kind": "unrun"}))
        self.refuses("different_input", compare, self.real, self.changed(input_digest="0" * 64))
        self.refuses("different_host", compare, self.real, self.changed(host={**self.real["host"], "cpus": 1000}))
        self.refuses("different_load", compare, self.real, self.changed({"load": 4}))
        self.refuses("different_load", compare, self.real, self.changed({"planned": 4}))
        self.refuses("different_load", compare, self.real, seal({**self.real, "rows": self.real["rows"][:1]}))
        self.refuses("runs_not_completed", compare, self.real, self.changed({"completed": 0}))
        self.refuses("different_result", compare, self.real, self.changed({"output_digest": "0" * 64}))
        self.refuses("different_result", compare, self.changed({"output_digest": None}), self.changed({"output_digest": None}))

    def test_a_changed_document_is_refused(self):
        for bad in ({**self.real, "label": "other"}, {}, seal({"schema": "other"})):
            self.refuses("changed_or_unknown_measurement", compare, self.real, bad)

    def test_the_command_writes_a_measurement_and_refuses_a_stub_against_it(self):
        def run(*argv):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = measure.main(argv)
            return code, out.getvalue(), err.getvalue()

        with tempfile.TemporaryDirectory(prefix="dsi-eval-") as folder:
            files = [Path(folder) / name for name in ("real.json", "stub.json")]
            for file, extra in zip(files, ([], ["--stub"]), strict=True):
                code, out, _ = run("run", "--runs", "1", *extra, "--", "true")
                self.assertEqual(code, 0)
                file.write_text(out)
            self.assertEqual([json.loads(f.read_text())["rows"][0]["kind"] for f in files], ["real", "stub"])
            self.assertEqual(run("compare", *map(str, files)), (3, "", "stub_compared_with_real\n"))
            self.assertEqual(run("compare", str(files[0]), str(files[0]))[0], 0)
            self.assertEqual(run("compare", str(files[0]), str(files[0]) + "x")[0], 2)
        self.assertEqual(run("run", "--runs", "1", "--", "false")[0], 1)


class Host(Case):
    def test_cpu_quota_observes_parent_limits_and_distinguishes_unlimited(self):
        files = {
            "/proc/self/cgroup": "0::/worker/runtime\n",
            "/sys/fs/cgroup/cpu.max": "max 100000",
            "/sys/fs/cgroup/worker/cpu.max": "250000 100000",
            "/sys/fs/cgroup/worker/runtime/cpu.max": "300000 100000",
        }
        self.assertEqual(host.cpu_quota(lambda path: files.get(path, "")), (250_000, 100_000))
        files["/sys/fs/cgroup/worker/cpu.max"] = "max 100000"
        files["/sys/fs/cgroup/worker/runtime/cpu.max"] = "bad 100000"
        self.assertIsNone(host.cpu_quota(lambda path: files.get(path, "")))

    def test_a_gpu_is_reported_only_when_the_driver_lists_it(self):
        with tempfile.TemporaryDirectory(prefix="dsi-eval-") as folder:
            root = Path(folder)
            self.assertEqual(host.gpu(root, "Linux"), "absent")
            self.assertEqual(host.gpu(root, "Darwin"), "unknown")
            (root / "dev").mkdir()
            (root / "dev/kfd").write_text("")
            self.assertEqual(host.gpu(root, "Linux"), "amd, model unknown")
            card = root / "proc/driver/nvidia/gpus/0"
            card.mkdir(parents=True)
            (card / "information").write_text("Model: \t Test 1\n")
            self.assertEqual(host.gpu(root, "Linux"), "Test 1")
            self.assertEqual(host.source_revision(root), {"commit": None, "changed_files": None})

    def test_what_nobody_can_read_is_unknown(self):
        self.assertEqual((host.cpu_model(lambda _: ""), host.memory_bytes(lambda _: "")), ("unknown", None))
        self.assertEqual(host.memory_bytes(lambda _: "MemTotal:  2 kB\n"), 2048)


@unittest.skipUnless(legacy.available(), "needs Node and the old code")
class LegacyWorkload(Case):
    def test_old_and_new_do_equal_work_with_equal_results(self):
        for task in ("digest", "contract"):
            old, fresh = (measure.measure(w, runs=1, timeout_s=60, loads=(1,)) for w in legacy_workload.works(task))
            self.assertEqual(compare(old, fresh)["rows"][0]["kind"], "real")


if __name__ == "__main__":
    unittest.main()
