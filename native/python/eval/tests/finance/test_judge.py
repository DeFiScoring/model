import contextlib
import io
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from dsi_eval.core.canonical import digest, sha256
from dsi_eval.core.errors import DsiError
from dsi_eval.finance import judge as judging
from dsi_eval.finance.__main__ import main
from dsi_eval.finance.judge import judge
from dsi_eval.finance.oracle import FAMILIES, answer
from dsi_eval.finance.vectors import MAKERS, RESULT, case, cases, expected, write


def floats(value):
    if isinstance(value, dict):
        return any(map(floats, value.values()))
    return any(map(floats, value)) if isinstance(value, list) else isinstance(value, float)


def engine_line(row):
    """The line of an engine that is right and whose upper end is the exact worst case."""
    row = json.loads(json.dumps(row)) | {"schema": RESULT}
    want = row["output"].get("value", {}).get("shortfall", False)
    if want is None:
        row["output"]["value"]["shortfall"] = {"value": None, "lower": "0", "upper": row["output"]["value"]["debt_left"], "left_out": {"accounts": 0, "debt": "0"}}
    elif want:
        one = want["lower"] if want["lower"] == want["worst_case"] else None
        row["output"]["value"]["shortfall"] = {"value": one, "lower": want["lower"], "upper": want["worst_case"], "left_out": want["left_out"]}
    return row


class Vectors(unittest.TestCase):
    def test_a_case_depends_on_seed_and_number_alone(self):
        rows = list(cases("v", 60))
        self.assertEqual(rows, [case("v", i) for i in range(60)])
        self.assertEqual(rows[:20], list(cases("v", 20)))
        self.assertNotEqual(rows, list(cases("w", 60)))
        self.assertEqual({r["family"] for r in rows}, set(FAMILIES))
        self.assertEqual(len({r["id"] for r in rows}), 60)
        self.assertEqual(digest(rows), "288de672bf70dc9fe90a89b623513d40a2dfbd3a54831fa391f9fd7ff92841cc")
        answers = [expected(r) for r in rows]
        for a in answers:
            a["output"].get("value", {}).pop("shortfall", None)  # added later; `test_oracle.RANGES` pins it
        self.assertEqual(digest(answers), "5b334f8f9d9637ca8e3bea34c6e0557c8138c16635a4a231badfbc855960fc70")

    def test_no_case_and_no_answer_holds_a_float(self):
        for row in cases("floats", 10 * len(MAKERS)):
            self.assertFalse(floats(row) or floats(expected(row)), row["id"])
            self.assertEqual(row["input_digest"], digest(row["input"]))

    def test_every_family_gives_numbers_and_an_input_that_is_no_object_is_refused(self):
        rows = list(cases("kinds", 30 * len(MAKERS)))
        self.assertEqual({r["family"] for r in rows if answer(r["family"], r["input"])["status"] == "ok"}, set(FAMILIES))
        for family in FAMILIES:
            for bad in (None, [], "x", {}):
                self.assertEqual(answer(family, bad)["status"], "refused", (family, bad))
        with self.assertRaises(KeyError):
            answer("other", {})


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        write(self.root, "judge", 45)
        self.cases = self.root / "cases.jsonl"
        self.rows = [json.loads(x) for x in self.cases.read_text("utf-8").splitlines()]
        self.good = [engine_line(json.loads(x)) for x in (self.root / "expected.jsonl").read_text("utf-8").splitlines()]
        self.results = self.root / "results.jsonl"

    def judged(self, results, raw=""):
        self.results.write_text("".join(json.dumps(r) + "\n" for r in results) + raw, "utf-8")
        return judge(self.cases, self.results)

    def first(self, family):
        return next(i for i, r in enumerate(self.rows) if r["family"] == family and self.good[i]["output"]["status"] == "ok")

    def refused(self, kind, code):
        with self.assertRaises(DsiError) as e:
            self.judged(self.good)
        self.assertEqual((e.exception.kind, e.exception.code), (kind, code))


class Judge(Folder):
    def test_the_right_answers_agree_in_any_order(self):
        r = self.judged(self.good[::-1])
        self.assertEqual((r["status"], r["cases"], r["agree"], r["not_covered"]), ("agrees", 45, 45, []))
        self.assertEqual(r["cases_sha256"], sha256(self.cases.read_bytes()))
        self.assertEqual(r["results_sha256"], sha256(self.results.read_bytes()))
        self.assertIn("no qualification", r["statement"])
        for family, summary in r["families"].items():
            statuses = [result["output"]["status"] for row, result in zip(self.rows, self.good, strict=True) if row["family"] == family]
            self.assertEqual(summary["agreed_by_status"], {s: statuses.count(s) for s in ("ok", "unknown", "refused")})

    def test_every_wrong_field_is_named_with_its_case(self):
        i = self.first("measure.leverage")
        want = self.good[i]["output"]["value"]["equity"]

        def off(value):
            return [r if k != i else r | {"output": {"status": "ok", "value": r["output"]["value"] | {"equity": value}}} for k, r in enumerate(self.good)]

        for value in ("1" + want, 1, want + " ", None, True):
            r = self.judged(off(value))
            self.assertEqual((r["status"], r["agree"]), ("differs", 44))
            self.assertEqual(
                r["discrepancies"], [{"id": self.rows[i]["id"], "family": "measure.leverage", "field": "value.equity", "expected": {"value": want}, "got": {"value": value}}]
            )
        less = [dict(r) for r in self.good]
        less[i]["output"] = {"status": "ok", "value": {k: v for k, v in self.good[i]["output"]["value"].items() if k != "equity"} | {"extra": 1}}
        found = self.judged(less)["discrepancies"]
        self.assertEqual(
            [(d["field"], d["expected"], d["got"]) for d in found], [("value.equity", {"value": want}, {"absent": True}), ("value.extra", {"absent": True}, {"value": 1})]
        )
        less[i]["output"] = "ok"
        self.assertEqual(self.judged(less)["status"], "differs")

    def test_values_that_only_look_equal_differ(self):
        for a, b in (("1", 1), (1, True), (0, False), (None, "None"), ("1", "1.0"), ({}, []), (["1"], ["1", "1"])):
            self.assertEqual(list(judging.differences({"x": a}, {"x": b})), [("x", a, b)])
        self.assertEqual(list(judging.differences({"x": {"y": ["1"]}}, {"x": {"y": ["1"]}})), [])

    def test_an_unexpected_shortfall_counts_as_one_mismatch_with_other_wrong_fields(self):
        i = self.first("measure.leverage")
        rows = list(self.good)
        output = rows[i]["output"]
        rows[i] = rows[i] | {"output": output | {"value": output["value"] | {"equity": False, "shortfall": "1"}}}
        report = self.judged(rows)
        self.assertEqual([x["field"] for x in report["discrepancies"]], ["value.equity", "value.shortfall"])
        self.assertEqual(report["families"]["measure.leverage"]["mismatch"], 1)

    def test_a_missing_or_unsupported_answer_is_never_agreement(self):
        r = self.judged(self.good[1:])
        self.assertEqual((r["status"], r["agree"], r["missing"]), ("incomplete", 44, [self.rows[0]["id"]]))
        r = self.judged([])
        self.assertEqual((r["status"], r["agree"], len(r["missing"])), ("incomplete", 0, 45))
        no = {k: v for k, v in self.good[0].items() if k != "output"} | {"unsupported": "x" * 200}
        r = self.judged([no, *self.good[1:]])
        self.assertEqual((r["status"], r["agree"], r["unsupported"]), ("incomplete", 44, [{"id": self.rows[0]["id"], "reason": "x" * 80}]))
        self.assertEqual(r["families"][self.rows[0]["family"]]["unsupported"], 1)
        for value in (0, {}, " "):
            r = self.judged([no | {"unsupported": value}, *self.good[1:]])
            self.assertEqual((r["status"], r["unsupported"], r["families"][self.rows[0]["family"]]["invalid"]), ("differs", [], 1))

    def test_answers_that_cannot_be_used(self):
        first = self.good[0]
        self.assertEqual(self.judged([*self.good, first])["invalid"], [{"id": first["id"], "why": "two_results"}])
        r = self.judged([*self.good, first, first])
        self.assertEqual((r["status"], r["agree"], len(r["invalid"])), ("differs", 44, 1))
        r = self.judged([first | {"input_digest": "0" * 64}, *self.good[1:]])
        self.assertEqual((r["status"], r["invalid"]), ("differs", [{"id": first["id"], "why": "answer_for_other_input"}]))
        r = self.judged([*self.good, first | {"id": "other/1"}])
        self.assertEqual((r["status"], r["unexpected"]), ("differs", ["other/1"]))
        for raw in ("{\n", "[]\n", '{"id":1,"id":2}\n', "NaN\n", json.dumps(first | {"schema": "dsi.finance-result/2"}) + "\n", json.dumps(first | {"unsupported": "both"}) + "\n"):
            r = self.judged(self.good, raw)
            self.assertEqual((r["status"], r["agree"], r["invalid"]), ("differs", 45, [{"line": 46, "why": "not_a_result"}]))
        self.assertEqual(self.judged(self.good, "\n\n")["status"], "agrees")

    def test_the_engine_cannot_attach_an_unaudited_financial_value_to_the_envelope(self):
        altered = self.good[0] | {"unverified_debt": "1000000000"}
        report = self.judged([altered, *self.good[1:]])
        self.assertEqual((report["status"], report["agree"]), ("differs", 44))
        self.assertEqual(report["invalid"], [{"line": 1, "why": "not_a_result"}])

    def test_another_reason_for_no_number_is_shown(self):
        i = next(i for i, r in enumerate(self.good) if r["output"]["status"] == "unknown")
        rows = [dict(r) for r in self.good]
        rows[i]["output"] = {"status": "unknown", "reason": "other"}
        r = self.judged(rows)
        self.assertEqual((r["status"], [x["got"] for x in r["other_reason"]]), ("agrees", ["other"]))
        for bad in (
            {"status": "refused", "reason": "other"},
            {"status": "ok", "value": {}},
            {"status": "unknown", "reason": "other", "value": "1"},
            {"status": "unknown", "reason": True},
            {"status": "unknown", "reason": ""},
        ):
            rows[i]["output"] = bad
            self.assertEqual(self.judged(rows)["status"], "differs", bad)

    def test_a_changed_or_unusable_case_file_is_refused(self):
        text = self.cases.read_text("utf-8")
        i = self.first("measure.leverage")
        self.rows[i]["input"]["debt_value"] += "0"
        self.cases.write_text("".join(json.dumps(r) + "\n" for r in self.rows), "utf-8")
        self.refused("drift", "case_changed")
        self.cases.write_text(text + text, "utf-8")
        self.refused("usage", "duplicate_case_id")
        for bad in ("{}\n", "nonsense\n", text.replace("finance-case/1", "finance-case/9")):
            self.cases.write_text(bad, "utf-8")
            self.refused("usage", "invalid_case")
        self.cases.write_text("", "utf-8")
        self.refused("usage", "no_cases")

    def test_a_line_is_bounded(self):
        with unittest.mock.patch.object(judging, "MAX_LINE", 100):
            self.refused("usage", "line_too_long")


class Range(unittest.TestCase):
    """Debt 900, ten units and one bid for one unit at 100: between 0 and 800 is not covered."""

    INPUT = {"price": "120", "shock": "0", "depth_lost": "0", "oracle": "live", "close_factor": "1", "bonus": "0", "min_repay": "1", "max_rounds": 9}
    INPUT |= {"positions": [{"units": "10", "debt": "900", "threshold": "0.7"}], "bids": [["100", "1"]]}
    GOOD = {"value": None, "lower": "0", "upper": "800", "left_out": {"accounts": 0, "debt": "0"}}

    def judged(self, change, drop=(), **inputs):
        value = self.INPUT | inputs
        row = {"schema": "dsi.finance-case/1", "id": "c", "family": "stress.break_even_cascade", "input": value, "input_digest": digest(value)}
        output = answer(row["family"], value)
        given = {k: v for k, v in (self.GOOD | change).items() if k not in drop}
        result = {"schema": RESULT, "id": "c", "input_digest": row["input_digest"], "output": {"status": "ok", "value": output["value"] | {"shortfall": given}}}
        with tempfile.TemporaryDirectory() as folder:
            for name, line in (("cases", row), ("results", result)):
                (Path(folder) / name).write_text(json.dumps(line) + "\n", "utf-8")
            return judge(Path(folder) / "cases", Path(folder) / "results")

    def fields(self, *args, **kw):
        r = self.judged(*args, **kw)
        self.assertEqual((r["status"], r["agree"]), ("differs", 0))
        return [d["field"].removeprefix("value.shortfall") for d in r["discrepancies"]]

    def test_a_larger_upper_end_agrees_and_its_excess_is_reported(self):
        r = self.judged({})
        self.assertEqual((r["status"], r["shortfall_ranges"]), ("agrees", {"exact": 1, "loose": 0, "not_judged": 0, "loosest": None}))
        r = self.judged({"upper": "1701/2"})
        loosest = {"id": "c", "worst_case": "800", "upper": "1701/2", "excess_share_of_debt": "101/1800"}
        self.assertEqual((r["status"], r["shortfall_ranges"]), ("agrees", {"exact": 0, "loose": 1, "not_judged": 0, "loosest": loosest}))

    def test_a_smaller_upper_end_and_every_other_wrong_part_differs(self):
        for upper in ("7999/10", "0", "-1", "800.0", "1600/2", 800, None, True):
            self.assertEqual(self.fields({"upper": upper}), [".upper"], upper)
        for change, field in (
            ({"lower": "1"}, ".lower"),
            ({"lower": 0}, ".lower"),
            ({"left_out": {"accounts": 1, "debt": "0"}}, ".left_out"),
            ({"value": "0"}, ".value"),
            ({"value": "800"}, ".value"),
        ):
            self.assertEqual(self.fields(change), [field], change)
        self.assertEqual(self.fields({}, drop=["lower"]), [""])
        self.assertEqual(self.fields({"reason": "bids_too_thin"}), [""])

    def test_one_number_is_given_exactly_when_both_ends_agree(self):
        deep = {"bids": [["100", "10"]]}
        self.assertEqual(self.judged({"upper": "0", "value": "0"}, **deep)["status"], "agrees")
        self.assertEqual(self.fields({"upper": "0"}, **deep), [".value"])
        self.assertEqual(self.judged({"upper": "5"}, **deep)["status"], "agrees")  # loose, so the engine may not give one number
        self.assertEqual(self.fields({"upper": "5", "value": "0"}, **deep), [".value"])

    def test_a_cascade_that_did_not_settle_has_no_number(self):
        spiral = {"shock": "0.5", "bids": [["120", "8"], ["60", "100"]], "max_rounds": 1}
        r = self.judged({"upper": "420"}, **spiral)
        self.assertEqual((r["status"], r["shortfall_ranges"]["not_judged"]), ("agrees", 1))
        self.assertEqual(self.fields({"value": "0"}, **spiral), [".value"])

    def test_more_sellers_than_the_oracle_can_order_is_no_agreement(self):
        many = {"positions": [{"units": "1", "debt": "200", "threshold": "0.5"}] * 13}
        r = self.judged({"lower": "1300", "upper": "2500"}, **many)
        self.assertEqual((r["status"], r["agree"], r["unsupported"]), ("incomplete", 0, [{"id": "c", "reason": "oracle:more_than_12_sellers"}]))
        self.assertEqual(self.fields({"lower": "1300", "upper": "1299"}, **many), [".upper"])


class Command(Folder):
    def run_it(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()

    def judged_as(self, results):
        self.judged(results)
        return self.run_it("judge", "--cases", self.cases, "--results", self.results)

    def test_exit_codes(self):
        wrong = [self.good[0] | {"output": {"status": "ok", "value": {}}}, *self.good[1:]]
        for results, code, status in ((self.good, 0, "agrees"), (wrong, 1, "differs"), (self.good[1:], 5, "incomplete")):
            got, out, err = self.judged_as(results)
            self.assertEqual((got, json.loads(out)["status"], err), (code, status, ""))
        self.assertEqual(self.run_it("judge", "--cases", self.root / "no", "--results", self.results)[0], 2)

    def test_vectors_are_never_written_over(self):
        before = self.cases.read_bytes()
        self.assertEqual(self.run_it("vectors", "--seed", "x", "--count", 5, "--out", self.root)[0], 3)
        self.assertEqual(self.cases.read_bytes(), before)
        self.assertEqual(self.run_it("vectors", "--seed", "judge", "--count", 45, "--out", self.root / "again")[0], 0)
        self.assertEqual((self.root / "again" / "cases.jsonl").read_bytes(), before)
        self.assertEqual(self.run_it("vectors", "--seed", "x", "--count", 0, "--out", self.root / "none")[0], 2)

    def test_seizure_suite_covers_every_release_in_a_stable_stream(self):
        for name, count in [("short", 5), ("long", 10)]:
            code, _, err = self.run_it("vectors", "--seed", "x", "--count", count, "--suite", "seizure-releases", "--out", self.root / name)
            self.assertEqual((code, err), (0, ""))
        short = (self.root / "short" / "cases.jsonl").read_bytes()
        self.assertTrue((self.root / "long" / "cases.jsonl").read_bytes().startswith(short))
        self.assertEqual({json.loads(row)["input"]["release"] for row in short.splitlines()}, {f"aave-v3.{v}" for v in range(3, 8)})
