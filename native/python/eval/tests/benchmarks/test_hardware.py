"""Sheets, memory budget and trials. Translated from test/hardware/hardware.test.mjs, with the cases of pull request 68."""

import copy
import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from dsi_eval.benchmarks import __main__ as command
from dsi_eval.benchmarks import sheets
from dsi_eval.benchmarks.budget import fit, footprint
from dsi_eval.benchmarks.sheets import HOST_RESOURCES, RESOURCES, STATES, check_candidate, check_host, load_candidates, load_hosts
from dsi_eval.benchmarks.trials import feasibility, file_inside, filler, gate, plan, proc_memory, refusals, run_trial, table, with_reviews
from dsi_eval.core.canonical import pretty, seal, sha256
from dsi_eval.core.errors import ROOT, DsiError
from tests import legacy
from tests.benchmarks.sheets import EXACT, LOAD, UNKNOWN, H, StubLauncher, est, host, model

MANIFEST, TRIALS, CLI = (f"benchmarks/hardware/{n}.mjs" for n in ("manifest", "trials", "cli"))
METERS = ("peak_memory", "swap", "energy")


class Case(unittest.TestCase):
    def refuses(self, code, call, *args, **kwargs):
        with self.assertRaises(DsiError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception


class Sheets(Case):
    def test_committed_resources_have_a_state_and_none_claims_a_measurement(self):
        candidates, hosts = load_candidates()["candidates"], load_hosts()["hosts"]
        self.assertEqual((len(candidates), len(hosts)), (9, 7))
        for row, keys in [*((c, RESOURCES) for c in candidates), *((h, HOST_RESOURCES) for h in hosts)]:
            for key in keys:
                self.assertIn(row[key]["state"], STATES, key)
                self.assertNotEqual(row[key]["state"], "measured", key)
        self.assertTrue(all(c["licence"]["reviewed"] is False for c in candidates))

    def test_a_measurement_needs_a_receipt_and_an_estimate_cannot_carry_one(self):
        self.assertEqual(check_candidate(model()), [])
        self.assertEqual(check_candidate(model(weights_bytes={"v": 8e9, "state": "measured", "receipt_digest": H})), [])
        for quantity in (
            {"v": 8e9, "state": "measured"},
            {**est(8e9), "receipt_digest": H},
            {**est(8e9), "receipt_digest": None},
            {"v": 8e9, "state": "unknown"},
            {"state": "unknown"},
            {"v": 8e9, "state": "estimated", "how": "guess"},
            {"v": True, "state": "estimated", "how": "vendor"},
            {"v": float("inf"), "state": "estimated", "how": "vendor"},
            {"v": 0, "state": "estimated", "how": "vendor"},
            None,
        ):
            self.assertEqual(len(check_candidate(model(weights_bytes=quantity))), 1, quantity)

    def test_a_host_without_a_machine_and_a_sheet_with_a_repeated_id_are_refused(self):
        row = load_hosts()["hosts"][0]
        self.assertEqual(check_host({**row, "machine": ""}), [f"{row['id']}: machine"])
        self.refuses("invalid_sheet", sheets.check_sheet, {"hosts": [row, row]}, "hosts", check_host)
        self.refuses("invalid_sheet", sheets.check_sheet, {"hosts": [{**row, "machine": None}]}, "hosts", check_host)

    def test_every_shortlisted_file_has_a_digest_and_a_size_that_adds_up(self):
        for c in load_candidates()["candidates"]:
            if c["feasibility_only"]:
                continue
            self.assertEqual(sum(f["size_bytes"] for f in c["files"]), c["weights_bytes"]["v"], c["id"])
            for f in c["files"]:
                self.assertRegex(f["sha256"], r"\A[0-9a-f]{64}\Z")
                self.assertRegex(f["revision"], r"\A[0-9a-f]{40}\Z")
            self.assertIs(c["licence"]["reviewed"], False)


class Budget(Case):
    def test_an_exact_fit_is_accepted_and_one_byte_less_is_refused(self):
        self.assertEqual(footprint(model(), LOAD)["total_bytes"], EXACT)
        good, small = fit(model(), host(EXACT), LOAD), fit(model(), host(EXACT - 1), LOAD)
        self.assertEqual((good["fits"], good["headroom_bytes"]), (True, 0))
        self.assertEqual((small["fits"], small["reason"], small["headroom_bytes"]), (False, "over_budget", -1))
        self.assertEqual(footprint(model(), {**LOAD, "requests": 2})["total_bytes"], EXACT + 1e9)

    def test_sizing_from_active_parameters_and_pooling_are_refused(self):
        parameters = {"total": est(35e9), "active": est(3e9)}
        self.assertEqual(footprint(model(parameters=parameters, weights_bytes=est(1.7e9)), LOAD)["reason"], "sized_from_active_parameters")
        self.assertTrue(footprint(model(parameters=parameters, weights_bytes=est(20e9)), LOAD)["ok"])
        self.assertEqual(footprint(model(parameters={"total": est(3e9), "active": est(35e9)}), LOAD)["reason"], "invalid_candidate")
        # From pull request 68: an unknown total cannot be checked, so it is no fit either.
        unknown_total = model(parameters={"total": UNKNOWN, "active": est(3e9)}, weights_bytes=est(1.7e9))
        self.assertEqual(fit(unknown_total, host(64e9), LOAD), {"fits": False, "reason": "total_parameters_unknown"})
        for many in ([host(6e9), host(6e9)], (host(6e12),)):
            self.assertEqual(fit(model(), many, LOAD), {"fits": False, "reason": "independent_machines_cannot_pool"})

    def test_unknown_memory_or_cache_size_never_becomes_a_fit(self):
        def result(candidate, size=1e12, **over):
            found = fit(candidate, host(size, **over), LOAD)
            return found["fits"], found["reason"]

        self.assertEqual(result(model(), memory_bytes=UNKNOWN), (None, "host_memory_unknown"))
        self.assertEqual(result(model(), usable_fraction=UNKNOWN), (None, "host_memory_unknown"))
        self.assertEqual(result(model(kv_bytes_per_token=UNKNOWN)), (None, "kv_unknown"))
        self.assertIs(result(model(kv_bytes_per_token=UNKNOWN), 1e9)[0], False)
        self.assertEqual(result(model(weights_bytes=UNKNOWN)), (False, "weights_unknown"))
        self.assertEqual(result(model(max_context_tokens=est(100))), (False, "context_over_model_limit"))
        # From pull request 68.
        self.assertEqual(result(model(kv_fixed_bytes_per_request=UNKNOWN)), (None, "kv_unknown"))
        self.assertEqual(result(model(max_context_tokens=UNKNOWN)), (None, "context_limit_unknown"))
        self.assertEqual(result(model(kv_fixed_bytes_per_request=None)), (False, "invalid_candidate"))
        for bad in ({"context_tokens": 0, "requests": 1}, {"context_tokens": 1, "requests": True}, {"context_tokens": 1.5, "requests": 1}, {"requests": 1}):
            self.refuses("bad_workload", footprint, model(), bad)

    def test_a_sliding_window_cache_is_a_fixed_cost_for_each_request(self):
        load = {"context_tokens": 1000, "requests": 2}
        sliding, plain = footprint(model(kv_fixed_bytes_per_request=est(5e6)), load), footprint(model(), load)
        self.assertEqual(sliding["kv_bytes"] - plain["kv_bytes"], 1e7)


class Refusals(Case):
    def one(self, candidate, machine=None, load=LOAD, **options):
        return refusals(candidate, machine or host(EXACT), load, **{"runtime": "llama.cpp", "telemetry": METERS, **options})

    def test_a_trial_is_refused_for_terms_meters_or_headroom(self):
        self.assertEqual(self.one(model()), [])
        for licence in ({"spdx": "MIT", "obligations": "x", "reviewed": False}, {"spdx": "", "obligations": "x", "reviewed": True}, {"spdx": "MIT", "reviewed": True}):
            self.assertEqual(self.one(model(licence=licence)), ["terms_incomplete"])
        for revision in (None, "b" * 39, "b" * 40 + "\n"):
            self.assertEqual(self.one(model(upstream={"revision": revision})), ["revision_unknown"])
        self.assertEqual(self.one(model(files=[])), ["weights_digest_unknown"])
        self.assertEqual(self.one(model(files=[{"path": "m", "size_bytes": 1.5, "sha256": H}])), ["weights_digest_unknown"])
        self.assertEqual(self.one(model(template_sha256=None)), ["template_or_tokenizer_unknown"])
        self.assertEqual(self.one(model(feasibility_only=True)), ["feasibility_only"])
        self.assertEqual(self.one(model(), host(1e9)), ["headroom_over_budget"])
        self.assertEqual(self.one(model(), host(EXACT, kind="hosted")), ["hosted_transfer_not_approved"])
        self.assertEqual(self.one(model(), telemetry=METERS[:2]), ["telemetry_absent_energy"])
        self.assertEqual(self.one(model(), telemetry=METERS[:2], accept_unknown=["energy"]), [])
        self.assertEqual(self.one(model(), runtime="vllm"), ["runtime_support_unknown"])

    def test_gguf_is_for_one_runtime_and_split_files_are_refused(self):
        def gguf(n):
            return model(files=[{"path": f"m-{i}.gguf", "size_bytes": 1, "sha256": H} for i in range(n)], runtimes={"llama.cpp": "source", "vllm": "source"})

        load = {"context_tokens": 8192, "requests": 1}
        self.assertEqual(self.one(gguf(1), load=load), [])
        self.assertEqual(self.one(gguf(1), load=load, runtime="vllm"), ["weights_format_mismatch"])
        self.assertEqual(self.one(gguf(2), load=load), ["split_weights_not_supported"])

    def test_no_committed_trial_is_ready_and_a_real_candidate_is_refused(self):
        rows = plan(load_candidates()["candidates"], load_hosts()["hosts"])
        self.assertEqual(len(rows), 612)
        self.assertTrue(all(r["kind"] == "proposed" and r["status"] == "refused" and "terms_incomplete" in r["refusals"] for r in rows))
        spec = {"candidate": "qwen3.8-27b-q4", "host": "mac-mini-m5-pro-64", **LOAD, "target": {"dialect": "llama.cpp"}}
        self.assertIn("weights_not_in_manifest", gate(spec))
        self.assertIn("terms_incomplete", gate(spec))
        self.assertEqual(gate({"candidate": "none", "host": "none"}), ["unknown_candidate_or_host"])
        self.assertEqual(gate({"candidate": "none", "synthetic": 1}), ["unknown_candidate_or_host"])

    def test_the_plan_says_ready_and_not_done_for_a_cleared_candidate(self):
        rows = plan([model(max_context_tokens=est(40_000))], [host(1e12)], accept_unknown=METERS)
        ready = [r for r in rows if r["status"] == "ready"]
        self.assertEqual({r["runtime"] for r in ready}, {"llama.cpp"})
        self.refuses("proposed_and_measured_rows_mixed", table, "measured", ready)


class Tables(Case):
    def test_proposed_measured_and_synthetic_rows_cannot_share_a_table(self):
        measured = seal({"kind": "measured", "synthetic": False, "host": "h", "identity": {"weights_sha256": H, "runtime_sha256": H}})
        self.assertEqual(len(table("measured", [measured])["rows"]), 1)
        mixed = "proposed_and_measured_rows_mixed"
        self.refuses(mixed, table, "measured", [measured, {"kind": "proposed"}])
        self.refuses(mixed, table, "proposed", [measured])
        self.refuses(mixed, table, "measured", [seal({**measured, "kind": "unrun"})])
        self.refuses("unknown_table", table, "both", [])
        for synthetic in (True, None, 0):
            self.refuses("synthetic_row_in_measured_table", table, "measured", [seal({**measured, "synthetic": synthetic})])
        for bad in ({**measured, "host": "other"}, seal({**measured, "identity": {}}), seal({**measured, "host": ""}), {k: v for k, v in measured.items() if k != "digest"}):
            self.refuses("measured_row_without_identity", table, "measured", [bad])


class Trials(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="dsi-eval-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "m").write_text("w")
        self.target = {"dialect": "llama.cpp", "binary_sha256": H, "model_root": str(self.root), "model_file": "m", "weights_sha256": sha256("w"), "alias": "m"}
        self.options = {"host": "h", "context_tokens": 1000, "requests": 2, "synthetic": True}

    def run_stub(self, launcher, **over):
        return run_trial(launcher, **{**self.options, "target": self.target, **over})

    def test_a_failed_load_wrong_weights_no_meter_and_no_accepted_task_stay_visible(self):
        row = self.run_stub(StubLauncher(("unavailable", "backend_unavailable")))
        self.assertEqual([row[k] for k in ("outcome", "error", "energy_wh", "peak_bytes", "warm")], ["load_failed", "backend_unavailable", None, None, None])
        self.assertEqual(self.run_stub(StubLauncher(), target={**self.target, "weights_sha256": H})["error"], "weights_digest_mismatch")
        done = self.run_stub(StubLauncher())
        self.assertIsNone(done["energy_wh"])
        self.assertIsNone(with_reviews({**done, "energy_wh": 5}, 0)["energy_per_accepted_wh"])
        self.assertEqual(with_reviews({**done, "energy_wh": 5}, 2)["energy_per_accepted_wh"], 2.5)
        self.assertIsNone(with_reviews(done, 2)["energy_per_accepted_wh"])

    def test_work_that_did_not_complete_cannot_have_accepted_tasks(self):
        failed = self.run_stub(StubLauncher(("unavailable", "backend_unavailable")))
        self.refuses("accepted_without_completed_run", with_reviews, failed, 1)
        self.assertEqual(with_reviews(failed, 0)["accepted_tasks"], 0)
        for bad in (-1, 1.5, True, None):
            self.refuses("bad_count", with_reviews, failed, bad)

    def test_the_stub_run_sizes_the_prompt_on_its_own_start_and_stops_every_server(self):
        launcher = StubLauncher()
        row = self.run_stub(launcher, warm_runs=3)
        self.assertEqual((row["outcome"], row["error"], row["load_ms"], row["cold"]["runs"], row["warm"]["runs"]), ("completed", None, 12.5, 2, 6))
        self.assertEqual([x for x in launcher.log if isinstance(x, str)], ["launch", "stop", "launch", "stop"])
        self.assertEqual(launcher.log[1:3], [(filler("size", 400), 1), (filler("size", 800), 1)])
        self.assertAlmostEqual(row["prompt_tokens"], (1000 - 128) * 0.97, delta=2)
        self.assertIsNone(row["accepted_tasks"])
        self.assertIs(row["synthetic"], True)
        self.refuses("synthetic_row_in_measured_table", table, "measured", [row])

    def test_a_stub_cannot_give_a_real_row_and_no_runtime_gives_an_unrun_row(self):
        self.refuses("stub_cannot_measure", self.run_stub, StubLauncher(), synthetic=False)
        row = self.run_stub(None, synthetic=False)
        self.assertEqual((row["kind"], row["outcome"], row["error"], row["load_ms"], row["warm"]), ("unrun", "unavailable", "no_runtime_connected", None, None))
        self.refuses("proposed_and_measured_rows_mixed", table, "measured", [row])

    def test_an_error_text_never_enters_the_row(self):
        class Broken(StubLauncher):
            def launch(self, target, **_):
                raise RuntimeError("secret text")

        self.assertEqual(self.run_stub(Broken())["error"], "error")

    def test_energy_is_taken_from_the_meter_only(self):
        class Meter:
            def __init__(self, said):
                self.said = said

            def start(self):
                pass

            def stop(self):
                return self.said

        row = self.run_stub(StubLauncher(), energy=Meter({"wh": 2, "method": "wall"}))
        self.assertEqual((row["energy_wh"], row["energy_method"]), (2, "wall"))
        for said in (None, {"wh": None, "method": "wall"}, {"wh": float("nan"), "method": "wall"}):
            row = self.run_stub(StubLauncher(), energy=Meter(said))
            self.assertEqual((row["energy_wh"], row["energy_method"]), (None, None))

    def test_weights_outside_the_folder_are_not_read(self):
        with tempfile.TemporaryDirectory(prefix="dsi-eval-") as other:
            (Path(other) / "x").write_text("w")
            (self.root / "link").symlink_to(Path(other) / "x")
            for name in ("link", "../x", str(Path(other) / "x"), "none", "", None, "a\\..\\m"):
                self.assertIsNone(file_inside(self.root, name), name)
        self.assertEqual(file_inside(self.root, "m"), (self.root / "m").resolve())

    def test_process_memory_is_unknown_without_a_process(self):
        self.assertEqual(proc_memory(None), {"peak_bytes": None, "swap_bytes": None})

    def test_the_trial_command_refuses_and_never_reports_a_run(self):
        def run(spec):
            file = self.root / "spec.json"
            file.write_text(spec if isinstance(spec, str) else json.dumps(spec))
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = command.main(["trial", str(file)])
            return code, out.getvalue(), err.getvalue()

        self.assertEqual(run({"candidate": "none", "host": "none"}), (3, "", "refused: unknown_candidate_or_host\n"))
        code, out, _ = run({**self.options, "target": self.target})
        self.assertEqual((code, json.loads(out)["kind"]), (6, "unrun"))
        self.assertEqual(run("{")[0], 2)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(command.main(["nothing"]), 2)


@unittest.skipUnless(legacy.available(), "needs Node and the old code")
class AgainstLegacy(Case):
    def test_plan_and_feasibility_have_the_same_bytes(self):
        candidates, hosts = load_candidates()["candidates"], load_hosts()["hosts"]
        self.assertEqual(pretty(plan(candidates, hosts)), pretty(legacy.one(TRIALS, "plan", candidates, hosts)))
        self.assertEqual(feasibility(), legacy.one(CLI, "feasibility"))

    def test_a_sealed_row_has_the_same_digest(self):
        row = run_trial(None, target={"dialect": "llama.cpp"}, host="h", context_tokens=100, requests=1)
        self.assertEqual(legacy.one(TRIALS, "seal", row), row)

    def test_changed_sheets_are_judged_the_same_except_for_the_corrections(self):
        rng = random.Random(126)  # noqa: S311
        corrected = {"total_parameters_unknown", "context_limit_unknown"}
        quantities = [
            UNKNOWN,
            est(1),
            est(3e9),
            est(16e9),
            est(100_000),
            {"v": 5, "state": "measured"},
            {"v": 7, "state": "measured", "receipt_digest": H},
            {"v": 1, "state": "unknown"},
            est(-1),
        ]
        cases = []
        for _ in range(500):
            c = copy.deepcopy(model())
            for key in rng.sample([*RESOURCES, "kv_fixed_bytes_per_request", "total", "active", "files", "licence"], 2):
                if key in ("total", "active"):
                    c["parameters"][key] = rng.choice(quantities)
                elif key == "files":
                    c["files"] = rng.choice([[], [{"path": "a.gguf", "size_bytes": 1, "sha256": H}], [{"path": "a", "size_bytes": None, "sha256": H}] * 2])
                elif key == "licence":
                    c["licence"] = rng.choice([{}, {"reviewed": True}, {"reviewed": False, "spdx": "MIT", "obligations": "x"}])
                else:
                    c[key] = rng.choice(quantities)
            machine = host(rng.choice([1e9, EXACT, 1e12]), kind=rng.choice(["discrete", "hosted", "unified"]))
            cases.append(
                (
                    c,
                    machine,
                    {"context_tokens": rng.choice([1, 8192, 10_000, 200_000]), "requests": rng.choice([1, 2])},
                    {"runtime": rng.choice(["llama.cpp", "vllm"]), "telemetry": rng.sample(METERS, 2)},
                )
            )
        old = legacy.call(
            [{"module": MANIFEST, "export": "checkCandidate", "args": [c]} for c, *_ in cases]
            + [{"module": MANIFEST, "export": "fit", "args": [c, h, w]} for c, h, w, _ in cases]
            + [{"module": TRIALS, "export": "refusals", "args": list(case)} for case in cases]
        )
        n, different = len(cases), 0
        for i, (c, h, w, o) in enumerate(cases):
            self.assertEqual(check_candidate(c), old[i]["ok"])
            mine = fit(c, h, w)
            fixed_unknown = c.get("kv_fixed_bytes_per_request", {}).get("state") == "unknown"
            if mine["reason"] in corrected or (fixed_unknown and "footprint" in mine):
                different += 1
                self.assertIsNot(mine["fits"], True)
                continue
            self.assertEqual(mine, old[n + i]["ok"])
            self.assertEqual(refusals(c, h, w, runtime=o["runtime"], telemetry=o["telemetry"]), old[2 * n + i]["ok"])
        self.assertGreater(different, 5)
        self.assertLess(different, 150)

    def test_the_sheets_are_the_files_of_the_old_code(self):
        self.assertEqual(sheets.FOLDER, ROOT / "benchmarks" / "hardware")
        self.assertEqual(legacy.one(MANIFEST, "loadHosts"), load_hosts())


if __name__ == "__main__":
    unittest.main()
