"""The rules of the rehearsal, on small synthetic repositories. Expected results are written by hand."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "stack"), str(HERE / "contracts/clients/python")]

import checks  # noqa: E402
import comparisons  # noqa: E402
from audit import audit  # noqa: E402
from combine import LOCK, ancestry, combine, foreign, git, overlaps  # noqa: E402
from dsi_wire import digest, sha256  # noqa: E402
from graph import StackError, build_manifest, from_github, manifest_problem, stale_reasons, topological  # noqa: E402
from joints import COMMANDS, joints  # noqa: E402
from report import CHECKS, SCENARIOS, SHOWN_BY, TESTS, blockers, regressions, report_problem, seal  # noqa: E402
from scenarios import commit, every  # noqa: E402
from services import service_tests  # noqa: E402

from cutover import left_behind  # noqa: E402

REPO = "example/stack"
NINE = "9" * 40


class Stack:
    """main <- a(1) <- b(2), main <- c(3)"""

    def __init__(self, folder: Path, **files: dict[str, str]) -> None:
        self.dir = folder / "source"
        self.root = commit(self.dir, {"shared.txt": "one\ntwo\nthree\n", LOCK: "one\ntwo\n"})
        git(self.dir, "branch", "-M", "main")
        self.tips = {"main": self.root}
        for name, base in (("a", "main"), ("b", "a"), ("c", "main")):
            git(self.dir, "checkout", "-q", "-b", name, base)
            self.tips[name] = commit(self.dir, files.get(name, {f"{name}.txt": name}))
        git(self.dir, "checkout", "-q", "main")
        self.pulls = [self.pull(1, "a", "main"), self.pull(2, "b", "a"), self.pull(3, "c", "main")]
        self.ask = ancestry(self.dir)

    def pull(self, number: int, head: str, base: str) -> dict[str, Any]:
        return {"number": number, "state": "open", "repo": REPO, "head": head, "tip": self.tips[head], "base": base}

    def change(self, number: int, **over: Any) -> list[dict[str, Any]]:
        return [{**p, **over} if p["number"] == number else p for p in self.pulls]

    def manifest(self, pulls: Any = None, tips: Any = None, only: Any = None) -> dict[str, Any]:
        return build_manifest(REPO, "main", self.pulls if pulls is None else pulls, self.tips if tips is None else tips, self.ask, foreign(self.dir), only)


class StackTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)

    def refused(self, kind: str, code: str, make: Any) -> None:
        with self.assertRaises(StackError) as caught:
            make()
        self.assertEqual((caught.exception.kind, caught.exception.code), (kind, code))

    def test_the_manifest_pins_every_commit_in_any_input_order(self) -> None:
        s = Stack(self.work)
        m = s.manifest()
        self.assertEqual((m["order"], m["scope"], manifest_problem(m)), ([1, 2, 3], "all_open", None))
        self.assertEqual(s.manifest(s.pulls[::-1]), m)
        pinned = [(p["tip"], p["base_tip"], p["contains_base_tip"]) for p in m["pulls"]]
        self.assertEqual(pinned, [(s.tips["a"], s.root, True), (s.tips["b"], s.tips["a"], True), (s.tips["c"], s.root, True)])
        self.assertEqual(manifest_problem({**m, "order": [3, 2, 1]}), "manifest_changed")
        part = s.manifest(only=[2])
        self.assertEqual((part["order"], part["scope"]), ([1, 2], "partial"))
        self.assertEqual(s.manifest([])["order"], [])

    def test_a_base_may_join_pull_requests_but_hide_no_work(self) -> None:
        s = Stack(self.work)
        git(s.dir, "checkout", "-q", "-b", "join", "b")
        git(s.dir, "merge", "-q", "--no-edit", "c")
        s.tips["join"] = git(s.dir, "rev-parse", "HEAD")
        git(s.dir, "checkout", "-q", "-b", "d")
        s.tips["d"] = commit(s.dir, {"d.txt": "d"})
        s.pulls.append(s.pull(4, "d", "join"))
        m = s.manifest()
        self.assertEqual((m["order"], m["pulls"][3]["depends_on"], m["pulls"][3]["base_tip"]), ([1, 2, 3, 4], [1, 2, 3], s.tips["join"]))
        git(s.dir, "checkout", "-q", "join")
        s.tips["join"] = commit(s.dir, {"hidden.txt": "x"})
        self.refused("refused", "base_has_work_of_its_own", s.manifest)

    def test_refuses_what_it_cannot_order(self) -> None:
        s = Stack(self.work)
        self.refused("refused", "unknown_base", lambda: s.manifest(s.change(3, base="gone")))
        self.refused("refused", "base_has_work_of_its_own", lambda: s.manifest(s.pulls[1:]))
        self.refused("drift", "branch_deleted", lambda: s.manifest(tips={k: v for k, v in s.tips.items() if k != "c"}))
        self.refused("drift", "tip_moved", lambda: s.manifest(tips={**s.tips, "b": s.root}))
        self.refused("drift", "root_branch_missing", lambda: s.manifest(tips={}))
        self.refused("refused", "head_in_another_repository", lambda: s.manifest(s.change(3, repo="someone/fork")))
        self.refused("refused", "head_in_another_repository", lambda: s.manifest(s.change(3, repo=None)))
        self.refused("refused", "dependency_cycle", lambda: s.manifest(s.change(1, base="b")))
        self.refused("refused", "two_pull_requests_share_a_branch", lambda: s.manifest([*s.pulls, {**s.pulls[2], "number": 4}]))
        self.refused("usage", "duplicate_pull_request", lambda: s.manifest([*s.pulls, s.pulls[2]]))
        for wrong in ({"head": "--upload-pack=x"}, {"base": "a..b"}, {"tip": "main"}, {"tip": s.root + "\n"}):
            self.refused("usage", "bad_pull_request", lambda wrong=wrong: s.manifest(s.change(3, **wrong)))
        self.refused("usage", "unknown_pull_request", lambda: s.manifest(s.change(3, state="closed"), only=[3]))
        gone = {**s.tips, "c": NINE}
        self.refused("unavailable", "commit_not_fetched", lambda: s.manifest(s.change(3, tip=NINE), gone))

    def test_partial_stack_checks_only_selected_pull_requests_and_dependencies(self) -> None:
        s = Stack(self.work)
        pulls = s.change(3, base="gone")
        self.refused("refused", "unknown_base", lambda: s.manifest(pulls))
        scoped = s.manifest(pulls, only=[2])
        self.assertEqual((scoped["order"], scoped["scope"]), ([1, 2], "partial"))
        self.refused("refused", "unknown_base", lambda: s.manifest(s.change(1, base="gone"), only=[2]))
        self.refused("refused", "head_in_another_repository", lambda: s.manifest(s.change(1, repo="someone/fork"), only=[2]))

    def test_a_moved_join_base_invalidates_the_manifest(self) -> None:
        s = Stack(self.work)
        s.tips["join"] = s.tips["a"]
        rows = s.change(2, base="join")
        self.assertEqual(stale_reasons(s.manifest(rows), rows, {**s.tips, "join": s.root}, s.ask), ["base_tip_moved:#2"])

    def test_an_older_state_names_what_changed(self) -> None:
        s = Stack(self.work)
        m = s.manifest()
        git(s.dir, "checkout", "-q", "c")
        later = commit(s.dir, {"c.txt": "c2"})

        def now(pulls: Any = None, **tips: Any) -> list[str]:
            return stale_reasons(m, pulls or s.pulls, {k: v for k, v in {**s.tips, **tips}.items() if v}, s.ask)

        self.assertEqual(now(), [])
        self.assertEqual(now(c=later), ["tip_moved:#3"])
        self.assertEqual(now(c=s.tips["a"]), ["tip_rewritten:#3"])
        self.assertEqual(now(c=NINE), ["tip_moved:#3"], "a commit that was not fetched is not called rewritten")
        self.assertEqual(now(main=later), ["root_moved"])
        self.assertEqual(now(c=None), ["branch_deleted:#3"])
        self.assertEqual(now(s.change(2, base="main")), ["base_changed:#2"])
        self.assertEqual(now(s.change(3, head="a")), ["head_changed:#3"])
        self.assertEqual(now(s.change(3, repo="someone/fork")), ["head_changed:#3"])
        self.assertEqual(now(s.change(3, tip=s.root)), ["tip_unclear:#3"])
        self.assertEqual(now(s.change(1, state="closed")), ["closed_or_merged:#1"])
        self.assertEqual(now([*s.pulls, {**s.pulls[2], "number": 4, "head": "d"}]), ["new_pull_request:#4"])
        self.assertEqual(stale_reasons({**m, "order": []}, s.pulls, s.tips, s.ask), ["manifest_changed"])

    def test_undeclared_work_of_another_pull_request_is_reported(self) -> None:
        s = Stack(self.work)
        rows = {p["number"]: p["undeclared"] for p in s.manifest(s.change(2, base="main"))["pulls"]}
        self.assertEqual(rows, {1: [], 2: [1], 3: []})

    def test_both_orders_give_one_tree_and_the_source_stays_as_it_was(self) -> None:
        s = Stack(self.work)
        m, before = s.manifest(), git(s.dir, "for-each-ref")
        x = combine(s.dir, self.work / "x", m)
        y = combine(s.dir, self.work / "y", m, topological(m["pulls"], last=True))
        self.assertEqual([(r["number"], r["outcome"]) for r in x["merges"]], [(1, "merged"), (2, "merged"), (3, "merged")])
        self.assertEqual([r["number"] for r in y["merges"]], [3, 1, 2])
        self.assertEqual((x["tree"], x["listing"]), (y["tree"], y["listing"]))
        self.assertEqual(combine(s.dir, self.work / "z", m), x, "the same manifest gives the same commits")
        self.assertEqual(git(s.dir, "for-each-ref"), before)
        self.assertEqual(git(self.work / "x", "remote"), "")
        self.refused("refused", "work_directory_exists", lambda: combine(s.dir, self.work / "x", m))
        self.refused("drift", "manifest_changed", lambda: combine(s.dir, self.work / "w", {**m, "order": []}))

    def test_a_conflict_blocks_what_depends_on_it(self) -> None:
        s = Stack(self.work, a={"shared.txt": "A\n"}, c={"shared.txt": "C\n"})
        m = s.manifest()
        self.assertEqual(overlaps(s.dir, m), [{"path": "shared.txt", "pulls": [1, 3]}])
        rows = combine(s.dir, self.work / "x", m, [3, 1, 2])["merges"]
        self.assertEqual([(r["number"], r["outcome"], r["conflicts"]) for r in rows], [(3, "merged", []), (1, "conflict", ["shared.txt"]), (2, "blocked", [])])

    def test_only_the_calculated_lock_may_conflict(self) -> None:
        s = Stack(self.work, a={LOCK: "A\n"}, c={LOCK: "C\n"})
        x = combine(s.dir, self.work / "x", s.manifest())
        self.assertEqual([(r["outcome"], r["recalculated"]) for r in x["merges"]], [("merged", []), ("merged", []), ("merged", [LOCK])])
        y = combine(s.dir, self.work / "y", s.manifest(), [3, 1, 2])
        self.assertNotEqual(x["tree"], y["tree"])
        self.assertEqual(x["listing"], y["listing"])
        other = Stack(self.work / "second", a={LOCK: "A\n", "shared.txt": "A\n"}, c={LOCK: "C\n", "shared.txt": "C\n"})
        self.assertEqual(combine(other.dir, self.work / "v", other.manifest())["merges"][2]["outcome"], "conflict")

    def test_a_hook_of_the_source_does_not_run(self) -> None:
        s = Stack(self.work)
        hooks = self.work / "hooks"
        hooks.mkdir()
        for name in ("post-merge", "commit-msg", "post-checkout"):
            (hooks / name).write_text(f"#!/bin/sh\ntouch {self.work}/ran\n")
            (hooks / name).chmod(0o755)
        git(s.dir, "config", "core.hooksPath", str(hooks))
        combine(s.dir, self.work / "x", s.manifest())
        self.assertFalse((self.work / "ran").exists())

    def test_text_of_a_pull_request_stays_out(self) -> None:
        row = {"number": 1, "state": "open", "title": "SECRET", "body": "SECRET", "head": {"ref": "a", "sha": NINE, "repo": None}, "base": {"ref": "main"}}
        self.assertEqual(from_github([row]), [{"number": 1, "state": "open", "repo": None, "head": "a", "tip": NINE, "base": "main"}])


def good(folder: Path) -> dict[str, Any]:
    m = Stack(folder).manifest()
    rows: list[dict[str, Any]] = [{"id": c, "outcome": "passed", "exit_code": 0} for c in CHECKS]
    for r in rows:
        if r["id"] in TESTS:
            r.update(counts={"passed": 3, "failed": 0, "skipped": 0}, failed=[])
        if r["id"] == "scenarios":
            r["names"] = list(SCENARIOS)
    merges = [{"number": p["number"], "tip": p["tip"], "outcome": "merged", "conflicts": []} for p in m["pulls"]]
    return {"manifest": m, "merges": merges, "order_independent": True, "network": "none", "harness_unchanged": True, "audit": {"problems": []}, "checks": rows}


class ReportTest(unittest.TestCase):
    def setUp(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.good = good(Path(folder))

    def check(self, name: str, **over: Any) -> dict[str, Any]:
        return {"checks": [{**c, **over} if c["id"] == name else c for c in self.good["checks"]]}

    def test_missing_installed_specialist_evidence_cannot_be_a_pass(self) -> None:
        for name in ("installed-specialist", "installed-specialist-identity", "python-with-go"):
            remaining = [row for row in self.good["checks"] if row["id"] != name]
            result = seal({**self.good, "checks": remaining})
            self.assertEqual(result["result"], "incomplete")
            self.assertIn(f"check_missing:{name}", result["blockers"])

    def test_only_a_complete_run_passes_and_claims_no_qualification(self) -> None:
        r = seal(self.good)
        self.assertEqual((r["result"], r["blockers"], report_problem(r), r["claims"]["qualification"]), ("rehearsal_passed", [], None, "none"))
        g, some = self.good, {"passed": 3, "failed": 0, "skipped": 0}
        merges = g["merges"]
        cases: list[tuple[dict[str, Any], str, list[str]]] = [
            ({"manifest": {**g["manifest"], "scope": "partial"}}, "incomplete", ["manifest_invalid", "not_all_open_pull_requests"]),
            ({"merges": [*merges[:2], {**merges[2], "outcome": "conflict"}]}, "failed", ["not_merged:#3"]),
            ({"merges": [*merges[:2], {**merges[2], "tip": NINE}]}, "incomplete", ["merged_another_commit:#3"]),
            ({"merges": [*merges[:2], {**merges[2], "conflicts": ["x"]}]}, "incomplete", ["merge_contradicts_itself:#3"]),
            ({"merges": [*merges, merges[0]]}, "incomplete", ["merges_do_not_match_manifest"]),
            ({"merges": merges[:2]}, "failed", ["merges_do_not_match_manifest", "not_merged:#3"]),
            ({"order_independent": False}, "incomplete", ["result_depends_on_merge_order"]),
            ({"network": "open"}, "incomplete", ["checks_could_reach_a_network"]),
            ({"harness_unchanged": False}, "incomplete", ["checks_differ_from_this_harness"]),
            ({"checks": [*g["checks"], g["checks"][0]]}, "incomplete", ["duplicate_check"]),
            ({"checks": g["checks"][1:]}, "incomplete", [f"check_missing:{CHECKS[0]}"]),
            (self.check("install", outcome="failed"), "failed", ["check_failed:install"]),
            (self.check("install", outcome="not_run"), "incomplete", ["check_not_run:install"]),
            (self.check("install", outcome="fine"), "incomplete", ["check_unknown:install"]),
            (self.check("install", exit_code=1), "incomplete", ["check_contradicts_itself:install"]),
            (self.check("go-tests", counts=None), "incomplete", ["test_counts_missing:go-tests"]),
            (self.check("go-tests", failed=["x"]), "incomplete", ["check_contradicts_itself:go-tests"]),
            (self.check("go-tests", counts={**some, "failed": 1}), "incomplete", ["check_contradicts_itself:go-tests"]),
            (self.check("go-tests", counts={**some, "skipped": 1}), "incomplete", ["tests_skipped:go-tests"]),
            (self.check("go-tests", counts={**some, "passed": 0}), "incomplete", ["no_test_ran:go-tests"]),
            (self.check("go-tests", counts={"passed": 3}), "incomplete", ["test_counts_malformed:go-tests"]),
            (self.check("go-tests", counts={**some, "passed": True}), "incomplete", ["test_counts_malformed:go-tests"]),
            (self.check("scenarios", names=SCENARIOS[1:]), "incomplete", ["scenario_missing:1-2"]),
            ({"audit": {}}, "incomplete", ["audit_missing"]),
            ({"audit": {"problems": [{"code": "duplicate_crate", "detail": ""}]}}, "failed", ["audit:duplicate_crate"]),
        ]
        for over, result, found in cases:
            with self.subTest(found):
                r = seal({**g, **over})
                self.assertEqual((r["result"], r["blockers"]), (result, found))
        self.assertIn("manifest_invalid", blockers({}))

    def test_a_written_pass_is_found(self) -> None:
        bad = seal({**self.good, "order_independent": False}, {"total_ms": 1})
        self.assertEqual(report_problem({**bad, "result": "rehearsal_passed"}), "report_changed")
        body = {k: v for k, v in bad.items() if k not in ("digest", "measurements")}
        forged = {**body, "result": "rehearsal_passed", "blockers": []}
        self.assertEqual(report_problem({**forged, "digest": digest(forged)}), "result_does_not_follow")
        claimed = {**body, "claims": {"qualification": "passed"}}
        self.assertEqual(report_problem({**claimed, "digest": digest(claimed)}), "result_does_not_follow")
        self.assertIsNone(report_problem({**bad, "measurements": None}))
        self.assertEqual(report_problem([]), "report_schema")

    def test_a_slower_run_is_named_against_the_same_machine_only(self) -> None:
        def report(total: int, platform: str = "p", **ms: int) -> dict[str, Any]:
            return {"platform": platform, "measurements": {"total_ms": total, "checks": [{"id": k, "ms": v} for k, v in ms.items()]}}

        before = report(10_000, a=1000, b=5000, c=5000)
        self.assertEqual(regressions(report(14_000, a=2900, b=7400, c=5000), before), [])
        found = [(r["id"], r["after_ms"]) for r in regressions(report(16_000, a=2900, b=7600), before)]
        self.assertEqual(found, [("b", 7600), ("c", None), ("total", 16_000)])
        with self.assertRaises(StackError):
            regressions(report(1, "q"), before)


class CountsTest(unittest.TestCase):
    def test_reads_what_each_runner_prints(self) -> None:
        def row(p: int, f: int, s: int) -> dict[str, int]:
            return {"passed": p, "failed": f, "skipped": s}

        text = "test a::b ... ok\ntest c ... FAILED\ntest result: FAILED. 1 passed; 1 failed; 2 ignored; 0 measured; 3 filtered out; finished in 0s\n"
        self.assertEqual(checks.cargo(text), (row(1, 1, 5), ["c"]))
        lines = [{"Action": "pass", "Package": "p"}, *({"Action": a, "Package": "p", "Test": a} for a in ("run", "pass", "fail", "skip"))]
        self.assertEqual(checks.go("\n".join(map(json.dumps, lines)) + "\nnot json\n3\n"), (row(1, 1, 1), ["p fail"]))
        self.assertEqual(checks.unittest("Ran 5 tests in 0.1s\n\nOK (skipped=2)\n"), (row(3, 0, 2), []))
        self.assertEqual(checks.unittest("FAIL: test_x (m.T)\nRan 5 tests in 0.1s\n\nFAILED (failures=1, errors=1)\n"), (row(3, 2, 0), ["test_x"]))
        self.assertEqual(checks.unittest("Ran 5 tests in 0.1s\n"), (row(0, 0, 0), []))
        self.assertEqual(checks.tap("# pass 1\n# pass 4\n# fail 0\n# cancelled 1\n# skipped 1\n# todo 1\n"), (row(4, 1, 2), []))
        for read in (checks.cargo, checks.go, checks.unittest, checks.tap):
            self.assertEqual(read(""), (row(0, 0, 0), []))
        self.assertEqual(checks.junit(Path("/nonexistent")), (row(0, 0, 0), []))
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "x.xml"
            file.write_text('<t><testcase classname="m" name="a"/><testcase classname="m" name="b"><failure/></testcase><testcase name="c"><skipped/></testcase></t>')
            self.assertEqual(checks.junit(file), (row(1, 1, 1), ["m b"]))
            first, second = Path(folder) / "first.xml", Path(folder) / "second.xml"
            self.assertEqual(checks.second_run(first, file), (row(0, 0, 0), []))
            first.write_text('<t><testcase name="c"/><testcase name="d"><skipped/></testcase></t>')
            second.write_text('<t><testcase name="c"><skipped/></testcase><testcase name="d"><skipped/></testcase><testcase name="e"/></t>')
            # c passed in the first run. d was shown nowhere.
            self.assertEqual(checks.second_run(first, second), (row(1, 0, 1), []))
        self.assertEqual(checks.named(["a\x1bb" + "x" * 300]), ["a?b" + "x" * 197])


class Comparisons(unittest.TestCase):
    def test_no_line_and_a_line_without_a_pass_are_failures(self) -> None:
        def line(name: str, **over: Any) -> str:
            return json.dumps({"comparison": name, "passed": True, **over}) + "\n"

        self.assertEqual(checks.compared(line("a") + "Finished\n" + line("b")), ({"passed": 2, "failed": 0, "skipped": 0}, []))
        self.assertEqual(checks.compared(line("a") + line("b", passed=False) + line("c", passed="yes")), ({"passed": 1, "failed": 2, "skipped": 0}, ["b", "c"]))
        self.assertEqual(checks.compared("Finished\n"), ({"passed": 0, "failed": 1, "skipped": 0}, ["nothing compared"]))

    def test_a_command_that_says_nothing_has_compared_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder)
            (place / "native/python/eval/dsi_eval").mkdir(parents=True)
            command = place / "native/python/eval/dsi_eval/coverage.py"
            (place / "source_answers").write_bytes(b"program")
            told = "import json, os, sys; print(json.dumps({'digest': sys.argv[1:] + [os.environ['DSI_CHAIN_PROGRAM_SHA256'][:8]]}))"
            with mock.patch.object(comparisons, "ROOT", place):
                for text, passed in ((told, True), ("", False), ("print('{}')", False), (told + "; sys.exit(1)", False)):
                    command.write_text(text)
                    found = comparisons.compare("chain", "current", place, place)
                    self.assertIs(found["passed"], passed, text)
                    if text == told:
                        self.assertEqual(found["digest"], ["chain", "current", sha256(b"program")[:8]])


class RunTest(unittest.TestCase):
    """Without the network wrapper, because a namespace needs rights that not every test machine gives."""

    def test_gives_only_the_named_variables_and_stops_at_the_limit(self) -> None:
        here = Path.cwd()
        os.environ["STACK_TEST_OTHER"] = "x"
        self.addCleanup(os.environ.pop, "STACK_TEST_OTHER")
        self.assertNotIn("STACK_TEST_OTHER", checks.run(["env"], here, {"PATH": os.environ["PATH"]}, prefix=[]).out)
        slow = checks.run(["sh", "-c", "sleep 60 & sleep 60"], here, {"PATH": os.environ["PATH"]}, seconds=0.2, prefix=[])
        self.assertIsNone(slow.code)
        self.assertLess(slow.ms, 10_000)

    def test_offline_refuses_outside_an_empty_namespace(self) -> None:
        import socket

        if [n for _, n in socket.if_nameindex()] == ["lo"]:
            return  # this machine has no other network, so there is nothing to refuse
        done = subprocess.run([sys.executable, str(HERE / "stack/offline.py"), "true"], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr.strip()), (1, "offline: this is not an empty network namespace"))


class TreeTest(unittest.TestCase):
    def tree(self, folder: Path, **over: str) -> Path:
        crate = '[package]\nname = "{}"\n[dependencies]\nserde.workspace = true\nx = {{ path = "../x" }}\n[lints]\nworkspace = true\n'
        files = {
            "native/rust/crates/a/Cargo.toml": crate.format("a"),
            "native/rust/crates/b/Cargo.toml": crate.format("b"),
            COMMANDS: json.dumps({"commands": [{"name": "x", "state": "native", "issue": 1}, {"name": "y", "state": "legacy", "issue": 2}]}),
            "contracts/schemas/common.v1.schema.json": json.dumps({"$id": "c", "$defs": {"role": {"enum": ["code-reviewer"]}}}),
            "contracts/schemas/d.schema.json": json.dumps({"$id": "d"}),
            "native/go/a.go": 'Role: "code-reviewer"\n',
            ".github/workflows/x.yml": f"      - uses: actions/checkout@{NINE}\n      - uses: ./local\n",
            "migration/stores.v1.json": json.dumps({"stores": [{"path": "S", "issue": 1}]}),
        }
        commit(folder, {**files, **over})
        return folder

    def test_the_audit_finds_faults_between_branches(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(audit(self.tree(Path(folder) / "good"))["problems"], [])
            cases = {
                "duplicate_crate": ("native/rust/crates/b/Cargo.toml", '[package]\nname = "a"\n[lints]\nworkspace = true\n'),
                "dependency_outside_the_workspace": ("native/rust/crates/b/Cargo.toml", '[package]\nname = "b"\n[dependencies]\nserde = "1"\n[lints]\nworkspace = true\n'),
                "crate_without_shared_lints": ("native/rust/crates/b/Cargo.toml", '[package]\nname = "b"\n'),
                "duplicate_command": (COMMANDS, json.dumps({"commands": [{"name": "x", "state": "native", "issue": 1}] * 2})),
                "duplicate_schema_id": ("contracts/schemas/d.schema.json", json.dumps({"$id": "c"})),
                "unknown_role": ("native/go/a.go", 'Role: "code-owner"\n'),
                "action_not_pinned": (".github/workflows/x.yml", "      - uses: actions/checkout@v4\n"),
                "store_with_two_owners": ("migration/stores.v1.json", json.dumps({"stores": [{"path": "S", "issue": 1}] * 2})),
            }
            for code, (file, text) in cases.items():
                with self.subTest(code):
                    self.assertEqual([p["code"] for p in audit(self.tree(Path(folder) / code, **{file: text}))["problems"]], [code])

    def test_an_open_joint_is_named_and_an_absent_part_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            found = [(j["id"], j["state"], j["issue"]) for j in joints(self.tree(Path(folder) / "x"))]
            self.assertEqual(found, [("command:x", "connected", 1), ("command:y", "open", 2)])
            self.assertEqual(joints(Path(folder))[0]["state"], "unknown")

    def test_this_checkout_has_no_fault_and_scenarios_have_known_names(self) -> None:
        self.assertEqual(audit(HERE.parent)["problems"], [])
        self.assertLessEqual(set(every(Path("/not/there"))), set(SCENARIOS))

    def test_only_tests_that_need_another_program_are_service_tests(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder) / "internal/x"
            place.mkdir(parents=True)
            body = "\n\nfunc TestMain(m *testing.M) {}\nfunc TestB(t *testing.T) {}\nfunc helper() {}\n"
            tags = {"a": "//go:build authority", "b": "//go:build race", "c": "package x", "d": "//go:build isolation && authority"}
            for name, tag in tags.items():
                (place / f"{name}_test.go").write_text(tag + body.replace("TestB", f"Test{name.upper()}"))
            self.assertEqual(service_tests(Path(folder)), ["TestA", "TestD"])
            # A line that is not understood must not lose a test without a word.
            for tag in ("//go:build authority || linux", "//go:build !authority", "//go:build authority && gpu"):
                (place / "e_test.go").write_text(tag + body)
                with self.assertRaises(SystemExit):
                    service_tests(Path(folder))

    def test_every_program_that_a_python_test_starts_is_given_to_it(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            tests = Path(folder, "native/python/tests/area")
            tests.mkdir(parents=True)
            (tests / "a.py").write_text('BIN = os.environ.get("DSI_DOMAIN_TOOLS_BIN")\nGO = "DSI_ENGINEERING_BIN"')
            (tests.parent / "b.py").write_text('reason="set DSI_AUTHORITY_BIN to it", "XDSI_NO_BIN"')
            self.assertEqual(checks.rust_programs(Path(folder)), ["DSI_AUTHORITY_BIN", "DSI_DOMAIN_TOOLS_BIN"])
        self.assertEqual(checks.program_of("DSI_DOMAIN_TOOLS_BIN"), "dsi-domain-tools")
        self.assertIn("DSI_AUTHORITY_BIN", checks.rust_programs(HERE.parent))

    def test_a_workflow_that_needs_a_removed_file_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "r"
            lines = ["node-version-file: .nvmrc", "run: node --test 'test/**/*.test.mjs' # .nvmrc", "run: cat 'native/**/package.json' # .nvmrc", "name: package"]
            commit(repo, {".github/workflows/ci.yml": "\n".join(lines), "native/x/package.json": "{}"})
            self.assertEqual([x.split(":")[1] for x in left_behind(repo, [".nvmrc", "package.json", "test/a/b.test.mjs"])], ["1", "2"])

    def test_a_changed_harness_is_noticed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "migration/cli").mkdir(parents=True)
            (root / "migration/cli/differential.py").write_text("a")
            before = checks.harness(root)
            (root / "migration/cli/differential.py").write_text("b")
            self.assertNotEqual(before, checks.harness(root))
        self.assertIn("migration/cli/differential.py", checks.harness(HERE.parent))


class Website(unittest.TestCase):
    def test_the_suites_get_the_files_of_the_locked_commit_and_the_clone_stays(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            locked = commit(root / "site", {"a.txt": "locked"})
            newer = commit(root / "site", {"a.txt": "newer"})
            commit(root / "tree", {"compat/website.lock.json": json.dumps({"product": {"commit": locked}})})
            found = checks.checkout(root / "site", root / "tree", root / "out")
            self.assertEqual((found / "a.txt").read_text(), "locked")
            self.assertEqual(git(root / "site", "rev-parse", "HEAD"), newer)


class Parts(unittest.TestCase):
    def test_no_test_is_lost_or_counted_twice(self) -> None:
        def suite(last: str) -> tuple[int, Any]:
            with tempfile.TemporaryDirectory() as folder:
                for name, body in (("a/test_a", "pass"), ("a/test_b", "self.skipTest('x')"), ("b/test_c", "self.fail()"), ("test_d", last)):
                    file = Path(folder) / f"tests/{name}.py"
                    file.parent.mkdir(parents=True, exist_ok=True)
                    (file.parent / "__init__.py").touch()
                    file.write_text(f"import unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n        {body}\n")
                argv = [sys.executable, str(Path(checks.__file__).parent / "parts.py"), "tests"]
                done = subprocess.run(argv, cwd=folder, capture_output=True, text=True, timeout=60)
                return done.returncode, checks.unittest(done.stdout)[0]

        self.assertEqual(suite("pass"), (1, {"passed": 2, "failed": 1, "skipped": 1}))
        # A module that cannot be loaded stops the run.
        code, found = suite("pass\nimport nothing_here")
        self.assertEqual((code, found["passed"]), (1, 0))


class InsideOnePart(unittest.TestCase):
    def test_a_scenario_counts_only_when_all_its_tests_passed(self) -> None:
        kill, late = SHOWN_BY[SCENARIOS[8]][1]

        def log(**ends: str) -> str:
            rows = [(kill, ends["kill"]), (late, ends["late"])]
            return "\n".join(json.dumps({"Package": n.split()[0], "Test": n.split()[1], "Action": e}) for n, e in rows if e)

        for ends, wanted in (("pass", [SCENARIOS[8]]), ("skip", []), ("fail", []), ("", [])):
            self.assertEqual(checks.shown(dict.fromkeys(checks.PASSED, log(kill="pass", late=ends)).__getitem__), wanted)
        self.assertEqual(checks.shown(lambda _: log(kill="pass", late="pass") + "\n" + log(kill="fail", late="")), [])

    def test_the_tests_of_rust_are_read_too(self) -> None:
        self.assertEqual(checks.cargo_passed("test a::b ... ok\ntest c ... FAILED\ntest d ... ignored\n"), {"a::b"})


if __name__ == "__main__":
    unittest.main()
