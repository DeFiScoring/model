"""Who can read evaluation data: the classes, the audits and the marker trial."""

import json
import re
import subprocess
import unittest
from functools import lru_cache
from unittest import mock

from dsi_eval.core.canonical import sealed
from dsi_eval.core.errors import ROOT
from dsi_eval.protocol import zones
from dsi_eval.protocol.marker_trial import KINDS, READER_NAMES, marker_trial
from dsi_eval.protocol.suite import development_records, suite
from dsi_eval.protocol.zones import PROBES, UNCONNECTED, ZONES, asked, audit_content, audit_readers, exposure_report, hidden_siblings, may_read, zone_of
from tests import legacy

from .readers import PATH_RULES, TRIAL_READERS

MINE = "native/python/eval/dsi_eval/protocol/eval-answers/"


def every(paths):
    """A stub: a reader that can open everything."""
    return set(paths)


def none(paths):
    """A stub: a reader that can open nothing."""
    return set()


CLOSED = dict.fromkeys(UNCONNECTED, none)


@lru_cache(maxsize=1)
def tree():
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "-co", "--exclude-standard"], capture_output=True, text=True, check=True).stdout
    files = []
    for path in filter(None, listed.split("\0")):
        try:
            files.append({"path": path, "text": (ROOT / path).read_text("utf-8")})
        except (OSError, UnicodeDecodeError):
            files.append({"path": path, "text": ""})
    return files


def audit(text, readers=CLOSED, path="docs/guide.md"):
    return audit_content([{"path": path, "text": text}], cases=development_records(), answers=suite().answers["answers"], readers=readers)


class Zones(unittest.TestCase):
    def test_only_the_evaluator_reads_expected_results(self):
        for z in ZONES:
            self.assertIs(may_read("training", z), False)
            self.assertIs(may_read("retrieval", z), z in ("verified-experience", "retrieval-context"))
        self.assertIs(may_read("evaluator", "expected-results"), True)
        self.assertIs(may_read("regression", "public-development"), True)
        self.assertIs(may_read("regression", "private-evaluation"), False)
        self.assertIs(may_read("evaluator", "toString"), False)
        self.assertIs(may_read("anything", "retrieval-context"), False)
        # Even a class that names training as a reader stays closed until a person decides about the rights.
        with mock.patch.object(zones, "ZONES", {"retrieval-context": {"readers": ["retrieval", "training"]}}):
            self.assertEqual((may_read("retrieval", "retrieval-context"), may_read("training", "retrieval-context")), (True, False))

    def test_paths_fall_into_their_class_in_any_spelling(self):
        for path, zone in (
            ("evaluation/protocol/eval-answers/x.mjs", "expected-results"),
            ("evaluation/runner/eval-answers/solver.py", "expected-results"),
            (f"{MINE}families/quant.py", "expected-results"),
            ("a/eval_answers/b.py", "expected-results"),
            ("a/Answer-Key.md", "expected-results"),
            ("a/HeldOut/b", "private-evaluation"),
            ("tools/intel/bench/a.json", "private-evaluation"),
            ("test/evaluation/a.mjs", "public-development"),
            ("src/evaluation.mjs", None),
            ("src/index/index.mjs", None),
        ):
            self.assertEqual(zone_of(path), zone, path)

    def test_every_answer_module_is_in_the_answers_folder(self):
        """The canary comments stand only in files that the exclusion rules catch."""
        marked = [f["path"] for f in tree() if re.search("dsi-canary-oracle-source-[a-z]", f["text"])]
        self.assertGreaterEqual(len([p for p in marked if p.startswith(MINE)]), 5)
        self.assertEqual([p for p in marked if zone_of(p) != "expected-results"], [])

    def test_no_ordinary_file_of_the_tree_holds_a_task_or_an_answer(self):
        """Without a connected reader every ordinary file is scanned, and the report says what nobody could check."""
        r = exposure_report(revision="worktree", files=tree(), cases=development_records(), answers=suite().answers["answers"])
        self.assertEqual(r["content"]["findings"][:3], [])
        self.assertIs(r["content"]["clean"], True)
        self.assertGreater(r["content"]["scanned_files"], 100)
        self.assertEqual((r["hidden_siblings"], r["private_cases"]), ([], "not_auditable_here"))
        self.assertEqual(r["problems"], [f"reader_unavailable:{name}" for name in UNCONNECTED])
        self.assertTrue(sealed(r))

    @unittest.skipUnless(legacy.available(), "needs Node and the legacy tree")
    def test_the_readers_of_the_runtime_open_no_evaluation_path(self):
        r = audit_readers([f["path"] for f in tree()], PATH_RULES)
        self.assertEqual((r["code-index"]["readable"], r["knowledge-and-memory"]["readable"]), (0, 0))
        # Two gaps were found here, owned by #13 and #47. Each may be open or closed, and nothing else may be open.
        report = legacy.one("evaluation/protocol/zones.mjs", "auditReaders", [f["path"] for f in tree()])
        for name in PATH_RULES:
            self.assertEqual(r[name]["readable"], report[name]["readable"], name)
        # The answers of this package are hidden from the index, intake and planning.
        answers = [f["path"] for f in tree() if f["path"].startswith(MINE)]
        self.assertGreaterEqual(len(answers), 5)
        for name in ("code-index", "knowledge-and-memory", "planning"):
            self.assertEqual(PATH_RULES[name](answers), set(), name)

    @unittest.skipUnless(legacy.available(), "needs Node and the legacy tree")
    def test_the_probe_of_the_question_command_can_see_a_served_file(self):
        """So an empty result means closed."""
        self.assertEqual(PATH_RULES["ask-path-search"](["docs/guide.md", "docs/picture.png"]), {"docs/guide.md"})

    def test_the_probe_gives_the_search_a_real_repository(self):
        seen = []

        def stub(*, clone, revision, path, question):
            shown = subprocess.run(["git", "-C", str(clone), "show", f"{revision}:{path}"], capture_output=True, text=True, check=True).stdout
            seen.append((path, question in shown))
            return {path} if path == "a/b.md" else {"other"}

        self.assertEqual(asked(stub)(["a/b.md", "c.md"]), {"a/b.md"})
        self.assertEqual(seen, [("a/b.md", True), ("c.md", True)])

    def test_leaks_are_found_in_an_ordinary_file(self):
        cases, answers = development_records(), suite().answers["answers"]
        opened = {**CLOSED, "planning": every}  # one reader that can open a file is enough

        def codes(text):
            return {f["code"] for f in audit(text, opened)["findings"]}

        self.assertEqual(codes("nothing here"), set())
        self.assertIn("answer_in_corpus", codes(json.dumps(answers[60]["expected"])))
        self.assertEqual(codes(cases[40]["prompt"]), {"task_in_corpus"})
        fix = next(iter(next(a for a in answers if a["type"] == "repair")["reference"].values()))
        self.assertIn("answer_in_corpus", codes("// derived\n" + re.sub(r"\bitems?\b|\bvalue\b", "thing", fix)))
        self.assertEqual(audit(cases[40]["prompt"], CLOSED)["scanned_files"], 0)
        self.assertEqual(audit(cases[40]["prompt"], opened)["scanned_files"], 1)
        # A reader that nobody connected could open any ordinary file.
        self.assertEqual(audit(cases[40]["prompt"], {**CLOSED, "planning": None})["scanned_files"], 1)
        self.assertEqual(audit(cases[40]["prompt"], UNCONNECTED, "evaluation/protocol/benchmark/tasks.v1.json")["scanned_files"], 0)
        report = audit_readers(["evaluation/a.mjs"], {"open": every, "closed": none, "nobody": None})
        self.assertEqual((report["open"]["readable"], report["closed"]["readable"]), (len(PROBES) + 1, 0))
        self.assertEqual((report["nobody"]["readable"], report["nobody"]["status"]), (None, "unavailable"))

    def test_the_report_names_every_problem(self):
        cases, answers = development_records(), suite().answers["answers"]
        files = [{"path": "docs/guide.md", "text": cases[40]["prompt"]}]
        twin = {**cases[40], "id": "twin", "family": "other", "root_cause": "other", "lineage": "other"}
        r = exposure_report(revision="x", files=files, cases=[*cases, twin], answers=answers, readers={**CLOSED, "planning": every})
        self.assertEqual(r["problems"], ["reader_without_exclusion:planning", "evaluation_text_in_corpus", "families_not_independent"])
        r = exposure_report(revision="x", files=[{"path": "a.md", "text": "ordinary notes"}], cases=cases, answers=answers, readers={**CLOSED, "planning": every})
        self.assertEqual(r["problems"], ["reader_without_exclusion:planning"])

    def test_two_families_with_one_text_are_hidden_siblings(self):
        c = development_records()[40]
        twin = {**c, "id": "twin", "family": "other", "root_cause": "other", "lineage": "other"}
        self.assertEqual([x["codes"] for x in hidden_siblings([c, twin])], [["exact_duplicate"]])
        self.assertEqual(hidden_siblings([c, {**c, "id": "s"}]), [])


class MarkerTrial(unittest.TestCase):
    def test_no_path_rule_sees_a_renamed_copy_and_a_paraphrase_needs_a_canary(self):
        r = marker_trial()
        for kind, found in r["content_scan"].items():
            self.assertEqual(bool(found), kind != "renamed:paraphrase", kind)
        self.assertEqual(r["hidden_from_every_rule"], ["renamed:paraphrase"])
        self.assertNotRegex(json.dumps(r), "marker[a-z]{8}|canary-7c")
        self.assertEqual((r["places"], r["unavailable"], set(r["readers"].values())), (len(KINDS), list(READER_NAMES), {None}))

    def test_a_reader_that_leaks_is_named(self):
        r = marker_trial(
            {
                "repair-writer": lambda trial: "".join(c.text for c in trial.copies),  # a stub that leaks everything
                "code-index": lambda trial: "".join(c.text for c in trial.copies if c.kind.startswith("renamed:")),
                "planning-facts": lambda trial: "",
            }
        )
        self.assertEqual(r["leaks_by_name"], ["repair-writer"])
        self.assertEqual(r["readers"]["repair-writer"], list(KINDS))
        self.assertEqual(r["readers"]["planning-facts"], [])
        self.assertNotIn("planning-facts", r["unavailable"])
        self.assertRaises(TypeError, marker_trial, {"other": lambda trial: ""})

    @unittest.skipUnless(legacy.available(), "needs Node and the legacy tree")
    def test_the_six_readers_that_can_be_connected_leak_only_what_is_on_record(self):
        r, old = marker_trial(TRIAL_READERS), legacy.one("evaluation/protocol/marker-trial.mjs", "markerTrial")
        self.assertEqual({k: v for k, v in r["readers"].items() if v is not None}, {k: old["readers"][k] for k in TRIAL_READERS})
        self.assertEqual((r["content_scan"], r["places"]), (old["content_scan"], old["places"]))
        for name in ("code-index", "code-index-cache", "planning-facts", "planning-facts-without-index"):
            self.assertNotIn(name, r["leaks_by_name"])
            self.assertIn("renamed:copy", r["readers"][name], f"{name} did read the repository")
        self.assertLessEqual(set(r["leaks_by_name"]), {"assistant-evidence", "repair-writer"})
        self.assertEqual(r["unavailable"], ["repository-search", "research-release", "engineering-memory"])
