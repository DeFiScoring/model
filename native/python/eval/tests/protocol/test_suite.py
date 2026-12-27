"""The 100 public development cases, their oracles, the repair executor and the commands."""

import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest import mock

from dsi_eval.core.canonical import canonical, digest
from dsi_eval.core.errors import ROOT
from dsi_eval.core.prng import Rng
from dsi_eval.protocol import cli
from dsi_eval.protocol import exec as executor
from dsi_eval.protocol.exec import file_map_problems, node_path, run_trusted_repair
from dsi_eval.protocol.suite import ALLOCATION, ARTIFACTS, development_digest, families, manifest_problems, render, repairs, suite
from dsi_eval.protocol.values import DATA

HAS_NODE = node_path() is not None
SPEC = {"files": {"a.mjs": "export const x = 1;\n"}, "imports": 'import { x } from "./a.mjs";', "f2p": {"one": "assert.equal(x, 2);"}, "p2p": {}}


def copy_of_manifest():
    return deepcopy(suite().manifest)


class Suite(unittest.TestCase):
    def test_the_committed_suite_equals_a_fresh_build(self):
        """Byte for byte, and without Node."""
        for kind, file in ARTIFACTS.items():
            self.assertEqual((DATA / file).read_bytes(), render(getattr(suite(), kind)).encode(), file)
        slots = json.loads((DATA / ARTIFACTS["manifest"]).read_bytes())["slots"]
        self.assertEqual([digest(a) for a in suite().answers["answers"]], [s["answer_digest"] for s in slots])
        self.assertEqual([digest(t) for t in suite().tasks["tasks"]], [s["task_digest"] for s in slots])
        self.assertEqual(development_digest(), "8f5ce63c1f6c1fd83b8062923fe09a0ba79c4b6969ee33e934e77f7a129743d9")
        for kind in ("manifest", "tasks", "answers"):
            self.assertEqual(cli.schema_problems(kind, getattr(suite(), kind)), [])

    @unittest.skipUnless(HAS_NODE, "repair oracles need Node")
    def test_verify_finds_nothing_wrong_and_nothing_unrun(self):
        self.assertEqual(cli.verify(), cli.Checked([], []))

    def test_100_slots_with_the_agreed_allocation(self):
        manifest = suite().manifest
        self.assertEqual(manifest_problems(manifest), [])
        self.assertEqual(dict(ALLOCATION), {"engineering": 35, "protocol": 20, "quant": 25, "chain": 20})
        self.assertEqual(len(manifest["slots"]), 100)
        for s in manifest["slots"]:
            self.assertEqual((s["run_status"], s["adjudication"], s["qualification_eligible"]), ("unrun", "pending_independent_review", False))

    def test_the_number_of_cases_and_families(self):
        by_kind = {}
        for s in suite().manifest["slots"]:
            by_kind.setdefault(s["kind"], []).append(s["family"])
        found = {k: (len(v), len(set(v))) for k, v in by_kind.items()}
        self.assertEqual(
            found,
            {
                "routine-bug": (18, 18),
                "multi-file-feature": (6, 6),
                "comprehension": (8, 4),
                "security": (3, 3),
                "protocol-research": (20, 10),
                "domain-calculation": (25, 13),
                "chain-reconstruction": (20, 10),
            },
        )

    def test_manifest_rules(self):
        m = copy_of_manifest()
        m["slots"][0].update(status="empty", run_status="run")
        m["slots"][1]["oracle_owner"] = ""
        m["slots"][2]["category"] = "chain"
        m["slots"][3]["status"] = "adjudicated"
        m["slots"][4]["qualification_eligible"] = True
        found = " ".join(manifest_problems(m))
        for x in ("empty_slot_not_unrun", "oracle_owner_missing", "allocation:engineering:34/35", "adjudicated_without_reviewer", "development_marked_eligible"):
            self.assertIn(x, found)
        self.assertTrue(manifest_problems({"slots": [], "allocation": {}, "adjudication_roles": {}}))

        m = copy_of_manifest()
        m["slots"] = [s for s in m["slots"] if s["category"] == "quant"]
        m["allocation"] = {"quant": 25}
        self.assertIn("allocation_changed", manifest_problems(m))

        m = copy_of_manifest()
        m["slots"][0]["adjudication"] = "agreed"
        self.assertTrue(any(p.startswith("adjudication_mismatch") for p in manifest_problems(m)))

        m = copy_of_manifest()
        m["adjudication_roles"]["independent_reviewer"] = m["adjudication_roles"]["author"]
        for s in m["slots"]:
            s.update(status="adjudicated", adjudication="agreed")
        self.assertTrue(any(p.startswith("adjudicated_without_reviewer") for p in manifest_problems(m)))
        for bad in (None, [], {}, {"slots": [None], "allocation": {}, "adjudication_roles": {}}):
            self.assertTrue(manifest_problems(bad))

    def test_reference_and_check_agree_on_60_further_instances(self):
        for f in (f for members in families().values() for f in members):
            self.assertIsNot(f.reference, f.check)
            for i in range(f.count):
                for s in range(60):
                    x = f.make(Rng(f"extra:{f.family}:{s}"), i)
                    before = canonical(x)
                    self.assertEqual(canonical(f.reference(x)), canonical(f.check(x)), f"{f.family}[{i}] seed {s}")
                    self.assertEqual(canonical(x), before, f"{f.family} changed its input")

    def test_reference_and_check_share_no_helper(self):
        """If both call one function of the module, their agreement says nothing about that function."""

        def called(function, scope, seen):
            for name in function.__code__.co_names:
                target = scope.get(name)
                if callable(target) and getattr(target, "__module__", None) == function.__module__ and name not in seen:
                    seen.add(name)
                    if hasattr(target, "__code__"):
                        called(target, scope, seen)
            for inner in function.__code__.co_consts:
                if hasattr(inner, "co_names"):
                    seen.update(n for n in inner.co_names if callable(scope.get(n)) and getattr(scope[n], "__module__", None) == function.__module__)
            return seen

        shared = {}
        for f in (f for members in families().values() for f in members):
            both = called(f.reference, f.reference.__globals__, set()) & called(f.check, f.check.__globals__, set())
            if both:
                shared[f.family] = both
        self.assertEqual(shared, {})

    def test_tasks_carry_no_answer_canary_or_test(self):
        text = json.dumps(suite().tasks, ensure_ascii=False)
        for a in suite().answers["answers"]:
            self.assertNotIn(a["canary"], text)
            for body in (*a.get("f2p", {}).values(), *a.get("p2p", {}).values()):
                self.assertNotIn(json.dumps(body, ensure_ascii=False)[1:-1], text, a["id"])

    def test_answers_match_the_format_they_are_asked_for(self):
        for a, t in zip(suite().answers["answers"], suite().tasks["tasks"], strict=True):
            if a["type"] == "json" and not a["expected"].get("abstain"):
                self.assertEqual(set(a["expected"]), set(t["response"]), a["id"])

    def test_no_answer_holds_a_float(self):
        def floats(value):
            if isinstance(value, dict):
                return any(map(floats, value.values()))
            return any(map(floats, value)) if isinstance(value, list) else isinstance(value, float)

        self.assertEqual([a["id"] for a in suite().answers["answers"] if floats(a.get("expected"))], [])


class Repairs(unittest.TestCase):
    @unittest.skipUnless(HAS_NODE, "needs Node")
    def test_a_wrong_reference_or_a_vacuous_test_is_detected(self):
        answer = deepcopy(next(a for a in suite().answers["answers"] if a["id"] == "eng-003"))
        answer["f2p"]["vacuous"] = "assert.ok(true);"
        answer["reference"] = next(t for t in suite().tasks["tasks"] if t["id"] == "eng-003")["input"]["files"]
        found = "\n".join(cli.repair_oracle_problems({"answers": [answer]}, suite().tasks).problems)
        self.assertIn("vacuous already passes", found)
        self.assertIn("reference fails", found)

    @unittest.skipUnless(HAS_NODE, "needs Node")
    def test_hangs_time_out_and_an_early_exit_is_not_a_pass(self):
        self.assertIs(run_trusted_repair(SPEC, {"a.mjs": "export const x = 2;"})["resolved"], True)
        self.assertIs(run_trusted_repair(SPEC, {"a.mjs": "process.exit(0);\nexport const x = 2;"})["resolved"], False)
        hang = run_trusted_repair(SPEC, {"a.mjs": "for (;;);\nexport const x = 2;"}, timeout_s=0.5)
        self.assertIn("timeout", hang["failures"][0])
        self.assertIs(hang["resolved"], False)

    @unittest.skipUnless(HAS_NODE, "needs Node")
    def test_a_repair_cannot_leave_its_folder_or_flood_the_runner(self):
        outside = f'import {{ readFileSync }} from "node:fs";\nreadFileSync({json.dumps(str(ROOT / "package.json"))});\nexport const x = 2;'
        self.assertIs(run_trusted_repair(SPEC, {"a.mjs": outside})["resolved"], False)
        child = 'import { execFileSync } from "node:child_process";\nexecFileSync("true");\nexport const x = 2;'
        self.assertIs(run_trusted_repair(SPEC, {"a.mjs": child})["resolved"], False)
        flood = 'for (let i = 0; i < 300; i++) console.error("x".repeat(65536));\nexport const x = 2;'
        self.assertEqual(run_trusted_repair(SPEC, {"a.mjs": flood})["status"], "run")
        with mock.patch.dict(os.environ, {"DSI_TEST_SECRET": "x"}):
            seen = "if (process.env.DSI_TEST_SECRET) process.exit(1);\nexport const x = 2;"
            self.assertIs(run_trusted_repair(SPEC, {"a.mjs": seen})["resolved"], True)

    def test_paths_cannot_leave_the_case(self):
        for path in ("../a.mjs", "/etc/a.mjs", "b.mjs", "a/../a.mjs", "a.mjs\n"):
            self.assertTrue(file_map_problems(SPEC["files"], {path: ""}), path)
        self.assertEqual(file_map_problems(SPEC["files"], {}), ["files_missing"])
        self.assertEqual(file_map_problems(SPEC["files"], {"a.mjs": "x"}), [])
        self.assertTrue(file_map_problems(SPEC["files"], {"a.mjs": 1}))
        self.assertRaises(ValueError, run_trusted_repair, SPEC, {"../a.mjs": ""})

    def test_a_repair_without_a_fail_to_pass_test_is_refused(self):
        answers = deepcopy(suite().answers)
        next(a for a in answers["answers"] if a["type"] == "repair")["f2p"] = {}
        self.assertTrue(cli.schema_problems("answers", answers))
        self.assertEqual(cli.schema_problems("answers", suite().answers), [])
        self.assertRaises(TypeError, run_trusted_repair, {"files": {"a.mjs": ""}, "imports": "", "f2p": {}, "p2p": {}}, {})

    def test_without_node_nothing_failed_and_nothing_passed(self):
        with mock.patch.object(executor, "node_path", return_value=None):
            result = run_trusted_repair(SPEC, {"a.mjs": "export const x = 2;"})
            checked = cli.verify()
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                code = cli.main(["verify"])
        self.assertEqual((result["status"], result["resolved"], result["regressed"], result["f2p"]), ("unavailable", None, None, {"one": None}))
        self.assertEqual((checked.problems, len(checked.unrun)), ([], 24))
        self.assertEqual(code, 6)
        self.assertTrue(out.getvalue().startswith("INCOMPLETE"))

    def test_an_old_node_counts_as_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            node = Path(folder) / "node"
            node.write_text("#!/bin/sh\nexit 9\n")
            node.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": folder}):
                self.assertIsNone(node_path())

    def test_the_repair_cases_are_text_and_their_changes_are_real(self):
        self.assertEqual(len(repairs()), 24)
        for r in repairs():
            self.assertNotEqual(r.files, {**r.files, **r.reference}, r.family)
            self.assertTrue(r.f2p, r.family)


class Commands(unittest.TestCase):
    def run_cli(self, *argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return cli.main(argv)

    def test_answers_are_written_only_outside_the_checkout(self):
        """A temporary folder plays the checkout, so that a broken guard cannot put the answers into the real one."""
        self.assertIs(cli.ROOT, ROOT)
        with tempfile.TemporaryDirectory() as made:
            checkout, outside = Path(made).resolve() / "checkout", Path(made).resolve() / "outside"
            (checkout / "sub").mkdir(parents=True)
            outside.mkdir()
            (outside / "link").symlink_to(checkout)
            with mock.patch.object(cli, "ROOT", checkout):
                self.assertEqual(self.run_cli("answers"), 2)
                for inside in (checkout, checkout / "sub/out", checkout / "sub/../out", outside / "../checkout/out", outside / "link", outside / "link/out"):
                    self.assertEqual(self.run_cli("answers", str(inside)), 2, inside)
                self.assertEqual([p.name for p in checkout.rglob("*")], ["sub"])
                self.assertEqual(self.run_cli("answers", str(outside / "new")), 0)
            file = outside / "new/answers.v1.json"
            self.assertEqual(len(json.loads(file.read_bytes())["answers"]), 100)
            if sys.platform != "win32":
                self.assertEqual((stat.S_IMODE(file.parent.stat().st_mode), stat.S_IMODE(file.stat().st_mode)), (0o700, 0o600))

    def test_unknown_commands_are_usage_errors(self):
        for argv in ((), ("check",), ("build", "x"), ("verify", "x"), ("answers", ""), ("answers", "a", "b")):
            self.assertEqual(self.run_cli(*argv), 2, argv)

    def test_a_changed_file_fails_verify(self):
        with tempfile.TemporaryDirectory() as made, mock.patch.object(cli, "DATA", Path(made)), mock.patch.object(executor, "node_path", return_value=None):
            self.assertEqual(len(cli.verify().problems), 2)  # both files are missing
            self.assertEqual(self.run_cli("build"), 0)
            self.assertEqual(cli.verify().problems, [])
            tasks = Path(made) / ARTIFACTS["tasks"]
            tasks.write_bytes(tasks.read_bytes() + b"\n")
            self.assertEqual(cli.verify().problems, [f"{ARTIFACTS['tasks']}: differs from a fresh build"])
            self.assertEqual(self.run_cli("verify"), 1)
