"""The search bench with the native assistant and the Go index. The numbers of this run are not kept."""

import json
import unittest

from dsi_eval.benchmarks import search
from dsi_eval.benchmarks.made_up import workspace
from dsi_eval.core.canonical import is_digest
from dsi_eval.core.errors import DsiError

from . import programs

ADAPTER = programs.HERE.parents[1] / "adapters/repository_search.py"


class SearchBench(unittest.TestCase):
    def setUp(self):
        self.go, self.python = programs.go_programs(), programs.runtime_python()
        self.assertTrue(self.go and self.python, programs.MISSING)
        self.run_job = search.process([str(self.python), "-P", str(ADAPTER), str(self.go / "dsi-engineering")])

    def test_the_bench_measures_the_native_assistant_with_and_without_its_word_index(self):
        r = search.made_up(self.run_job, [30], warm=3, cold=2, plain=2)
        (row,) = r["rows"]
        self.assertEqual((r["model"], row["files"], row["answers_that_differ"], row["same_process"]["runs"]), (None, 30, 0, 45))
        self.assertGreaterEqual(row["passages"], 30 * 6)  # each file has six functions
        self.assertGreater(row["word_index_bytes"], 0)
        self.assertGreater(row["same_process"]["peak_mb"], 0)
        self.assertLessEqual({"load_index", "load_word_index", "choose_passages", "rank", "verify"}, set(row["later_question_phases_p50_ms"]))

    def test_an_index_job_and_a_question_job_are_separate_and_the_answers_depend_on_the_question(self):
        with workspace(search.corpus(5)) as place:
            job = {"clone": str(place.clone), "repo": search.REPO, "revision": place.revision, "home": str(place.home)}
            with self.assertRaisesRegex(DsiError, "search_command_failed"):
                self.run_job({**job, "questions": ["oracle"]})  # there is no index, and a question does not build one
            self.assertEqual(self.run_job({**job, "index": True}), {})
            self.assertEqual([f.suffix for f in (place.home / "code-index").rglob("*") if f.is_file()], [".json"])
            one, again, other = (self.run_job({**job, "questions": [q]}) for q in (search.QUESTIONS[0], search.QUESTIONS[0], search.QUESTIONS[1]))
        self.assertEqual(set(one), {"each_ms", "answers", "timing", "files", "passages", "peak_bytes"})
        self.assertTrue(is_digest(one["answers"]) and one["answers"] == again["answers"] != other["answers"], json.dumps([one, other]))


if __name__ == "__main__":
    unittest.main()
