"""The reader of the anomaly benchmark's log. The logs here are written by the test, so no Rust is needed."""

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from dsi_eval.benchmarks.anomaly_run import COMPARED, EXTRA_TEST, MARK, OUTPUTS, REBUILT, REPORT_MARK, SCORES, VECTORS, check, expected, main
from dsi_eval.core.errors import ROOT

WANTED = expected()[0]
SUPPLEMENTAL = [REPORT_MARK + json.dumps({"report": name, "build": "release", "digest": value}) for name, value in expected()[2].items()]
DOCS = ("   Doc-tests dsi_anomaly", "test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s")
ASKED = {"revision": "r", "toolchain": "t", "seconds": 1}


def log(
    rows=None,
    *,
    tests=(*REBUILT, *COMPARED, EXTRA_TEST),
    result="10 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out",
    build="release",
    extra=(),
    supplemental=SUPPLEMENTAL,
    omit=(),
    empty=(),
    benchmarks_in="tests/evaluation.rs",
    supplemental_in="tests/supplemental_reports.rs",
):
    sources = ROOT / "native/rust/crates/dsi-anomaly/tests"
    targets = {"tests/" + path.name for path in sources.glob("*.rs")}
    suites = (targets | {"unittests src/lib.rs", "unittests bin/main.rs"}) - set(omit)
    lines = []
    for label in sorted(suites):
        lines.append(f"     Running {label} (/x/target/{build}/deps/{Path(label).stem}-1)")
        if label == "tests/evaluation.rs":
            lines += [f"test {name} ... ok" for name in tests if name != EXTRA_TEST]
            summary = f"test result: ok. {result}; finished in 1.00s"
        else:
            if label == supplemental_in and EXTRA_TEST in tests:
                lines.append(f"test {EXTRA_TEST} ... ok")
            summary = DOCS[1]
            if label in targets and label not in empty:
                summary = summary.replace("0 passed", "1 passed")
        if label == benchmarks_in:
            lines += [MARK + json.dumps(row) for row in (WANTED.values() if rows is None else rows)]
        if label == supplemental_in:
            lines += list(supplemental)
        lines.append(summary)
    return "\n".join([*lines, *DOCS, *extra, ""])


def changed(name="third", **over):
    return [{**row, **over} if row["set"] == name else row for row in WANTED.values()]


class AnomalyRun(unittest.TestCase):
    def problems(self, text, **more):
        result = check(text, **ASKED, **more)
        self.assertEqual(result["status"], "failed" if result["problems"] else "complete")
        return result["problems"]

    def test_the_whole_benchmark(self):
        result = check(log(), **ASKED)
        self.assertEqual((result["status"], result["problems"]), ("complete", []))
        self.assertEqual(result["outputs"], {"expected": 862, "same": 862})
        self.assertEqual((result["reports"]["expected"], result["reports"]["same"], result["reports"]["unrun"]), (16, 16, []))
        self.assertEqual(sum(row["expected_families"] for row in result["sets"].values()), 171)

    def test_a_debug_run_is_not_the_benchmark(self):
        """What a debug build prints: every test passes, with one seed for each family and no report."""
        rows = [{**row, "build": "debug", "families": dict.fromkeys(row["families"], 1), "outputs_digest": "0" * 64, "reports": {}} for row in WANTED.values()]
        found = self.problems(log(rows, build="debug"))
        self.assertIn("not_a_release_build", found)
        for name in OUTPUTS:
            self.assertLessEqual({f"{name}:{field}_differs" for field in ("build", "families", "outputs_digest", "reports")}, set(found))
        self.assertEqual(check(log(rows, build="debug"), **ASKED)["outputs"]["same"], 0)

    def test_a_family_or_a_report_that_is_missing(self):
        fewer = dict(WANTED["third"]["families"])
        gone = sorted(fewer)[0]
        del fewer[gone]
        result = check(log(changed(families=fewer)), **ASKED)
        self.assertEqual((result["problems"], result["sets"]["third"]["families_missing"]), (["third:families_differs"], [gone]))
        self.assertEqual(result["outputs"]["same"], 862 - 120)
        self.assertEqual(self.problems(log(changed(reports={"mad": WANTED["third"]["reports"]["mad"]}))), ["third:reports_differs"])
        self.assertEqual(self.problems(log(changed(outputs_digest="0" * 64))), ["third:outputs_digest_differs"])
        self.assertEqual(self.problems(log(changed(families=None))), ["third:families_differs"])

    def test_a_set_that_is_missing_or_there_twice(self):
        rows = list(WANTED.values())
        self.assertEqual(self.problems(log(rows[1:])), ["dev:missing"])
        self.assertEqual(self.problems(log([*rows, rows[0]])), ["dev:more_than_once"])
        for bad in ({"set": "fifth"}, {"set": ["dev"]}, {"note": 1}):
            self.assertIn("line_unreadable", self.problems(log([*rows, {**rows[0], **bad}])))
        self.assertIn("line_unreadable", self.problems(log() + MARK + "{\n"))

    def test_an_empty_or_partial_run(self):
        self.assertIn("no_test_passed", self.problems(""))
        self.assertEqual(self.problems(log(tests=(*REBUILT[1:], *COMPARED, EXTRA_TEST))), [f"test_missing:{REBUILT[0]}"])
        self.assertEqual(self.problems(log(tests=(*REBUILT, *COMPARED[:-1], EXTRA_TEST))), [f"test_missing:{COMPARED[-1]}"])
        for counts, why in (("8 passed; 1 failed; 0 ignored; 0", "failed"), ("8 passed; 0 failed; 1 ignored; 0", "ignored"), ("8 passed; 0 failed; 0 ignored; 0", "filtered")):
            rest = "1 filtered out" if why == "filtered" else "0 filtered out"
            self.assertEqual(self.problems(log(result=f"{counts} measured; {rest}")), [f"tests_{why}"])
        self.assertEqual(self.problems(log(extra=["     Running tests/waits.rs (/x/target/release/deps/waits-1)"], omit=("tests/waits.rs",))), ["a_test_program_gave_no_result"])

    def test_exact_frozen_reports_do_not_replace_missing_package_suites(self):
        complete = check(log(omit=("tests/availability.rs",)), **ASKED)
        self.assertIn("test_program_missing:tests/availability.rs", complete["problems"])
        self.assertEqual(complete["reports"]["same"], 16)
        duplicate = ["     Running tests/guards.rs (/x/target/release/deps/guards-2)", DOCS[1]]
        self.assertIn("test_program_repeated:tests/guards.rs", self.problems(log(extra=duplicate)))

    def test_zero_tests_in_a_required_integration_target_are_not_a_full_run(self):
        result = check(log(empty=("tests/availability.rs",)), **ASKED)
        self.assertIn("test_program_empty:tests/availability.rs", result["problems"])
        self.assertEqual(result["reports"]["same"], 16)

    def test_report_and_success_markers_belong_to_their_test_programs(self):
        result = check(log(benchmarks_in="tests/guards.rs", supplemental_in="tests/availability.rs"), **ASKED)
        self.assertIn("set_output_outside_evaluation", result["problems"])
        self.assertIn("supplemental_output_outside_suite", result["problems"])
        self.assertIn(f"test_missing:{EXTRA_TEST}", result["problems"])
        self.assertEqual(result["outputs"]["same"], 0)
        self.assertEqual(result["reports"]["same"], 0)

    def test_vectors_that_lost_cases_do_not_lower_the_bar(self):
        with tempfile.TemporaryDirectory() as name:
            vectors = Path(name) / "vectors"
            shutil.copytree(VECTORS, vectors)
            path = vectors / "sets" / "third.v1.json"
            kept = json.loads(path.read_text())
            path.write_text(json.dumps({**kept, "cases": kept["cases"][:-1]}))
            self.assertIn("third:vectors_lost_cases", self.problems(log(), vectors=vectors))
            outputs = json.loads((vectors / "outputs.v1.json").read_text())
            outputs["sets"]["third"].pop()
            (vectors / "outputs.v1.json").write_text(json.dumps(outputs))
            lowered = expected(vectors, SCORES)[0].values()
            self.assertEqual(self.problems(log(lowered), vectors=vectors), ["third:vectors_lost_cases"])
            path.unlink()
            with self.assertRaises(OSError):
                check(log(), **ASKED, vectors=vectors)

    def test_supplemental_reports_cannot_be_omitted_duplicated_or_substituted(self):
        name, *other = expected()[2]
        result = check(log(supplemental=SUPPLEMENTAL[1:]), **ASKED)
        self.assertEqual(result["problems"], [f"supplemental_report_missing:{name}"])
        self.assertEqual(result["reports"], {"expected": 16, "same": 15, "unrun": [name]})
        self.assertEqual(self.problems(log(supplemental=[*SUPPLEMENTAL, SUPPLEMENTAL[0]])), [f"supplemental_report_repeated:{name}"])
        copied = {"report": name, "build": "release", "digest": expected()[2][other[0]]}
        self.assertEqual(self.problems(log(supplemental=[REPORT_MARK + json.dumps(copied), *SUPPLEMENTAL[1:]])), [f"supplemental_report_differs:{name}"])
        debug = {"report": name, "build": "debug", "digest": expected()[2][name]}
        self.assertEqual(self.problems(log(supplemental=[REPORT_MARK + json.dumps(debug), *SUPPLEMENTAL[1:]])), [f"supplemental_report_differs:{name}"])

    def test_a_missing_supplemental_manifest_entry_does_not_lower_the_expected_count(self):
        with tempfile.TemporaryDirectory() as name:
            vectors = Path(name) / "vectors"
            shutil.copytree(VECTORS, vectors)
            path = vectors / "outputs.v1.json"
            outputs = json.loads(path.read_text())
            del outputs["reports"]["finality"]
            path.write_text(json.dumps(outputs))
            result = check(log(), **ASKED, vectors=vectors)
            self.assertIn("reports:vectors_lost_or_changed_membership", result["problems"])
            self.assertEqual(result["reports"]["expected"], 16)

    def test_the_command(self):
        def run(text):
            out, err = io.StringIO(), io.StringIO()
            with tempfile.TemporaryDirectory() as name, redirect_stdout(out), redirect_stderr(err):
                path = Path(name) / "log"
                if text is not None:
                    path.write_text(text)
                return main([str(path), "--revision", "r", "--toolchain", "t", "--seconds", "5"]), out.getvalue(), err.getvalue()

        code, out, _ = run(log())
        self.assertEqual((code, json.loads(out)["seconds"]), (0, 5))
        self.assertEqual(run("")[0], 1)
        self.assertEqual(run(None), (1, "", "log_missing\n"))


if __name__ == "__main__":
    unittest.main()
