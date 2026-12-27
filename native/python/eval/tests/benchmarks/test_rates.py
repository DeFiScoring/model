"""Rates of the meter and the assistant, and the search bench. The first case is from test/scaling/scaling.test.mjs."""

import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

from dsi_eval.benchmarks import __main__ as command
from dsi_eval.benchmarks import rates, search
from dsi_eval.benchmarks.made_up import workspace
from dsi_eval.benchmarks.rates import Count, Programs, answers, reservations, summary
from dsi_eval.benchmarks.served import rounded
from dsi_eval.core.canonical import digest, sealed
from dsi_eval.core.errors import ROOT, DsiError
from tests import legacy
from tests.benchmarks import legacy_assistant

COMMITTED = json.loads((ROOT / "benchmarks/scaling/throughput-measured.v1.json").read_bytes())


class StubMeter:
    def __init__(self, refuse=(), lose=()):
        self.refuse, self.lose, self.open, self.most = refuse, lose, 0, 0

    def reserve(self, task_id, **_):
        if task_id in self.refuse:
            return None
        self.open += 1
        self.most = max(self.most, self.open)
        return task_id

    def settle(self, reservation_id, **_):
        self.open -= 1
        return reservation_id not in self.lose


def programs(meter=None, lose=()):
    """Stubs. The asker reads the files of the clone and accepts a claim that quotes one of them."""

    @contextmanager
    def metered(_):
        yield meter or StubMeter()

    @contextmanager
    def asker(place):
        blocks = "\n".join(f'<evidence label="E{i}">\n{f.read_text()}</evidence>' for i, f in enumerate(sorted((place.clone / "config").iterdir())))

        def ask(question, infer):
            claims = infer({"messages": [{"content": blocks}]})["json"]["claims"]
            good = bool(claims) and question not in lose
            return {"status": "answered" if claims else "abstained", "receipt": {"result": "passed" if good else "failed"}}

        yield ask

    return Programs(True, metered, asker)


class Rates(unittest.TestCase):
    @unittest.skipUnless(legacy.available(), "needs Node and the old code")
    def test_every_task_and_every_answer_is_finished(self):
        real = Programs(False, legacy_assistant.meter, legacy_assistant.asker)
        self.assertEqual((reservations(real, 20).done, answers(real, 4, 6).done), (20, 4))

    def test_lost_and_refused_work_is_not_counted(self):
        meter = StubMeter(refuse={"t3"}, lose={"t9", "t10"})
        got = reservations(programs(meter), 20)
        self.assertEqual((got.asked, got.done, meter.most), (20, 17, 8))
        got = answers(programs(lose={"What is the value of limit 1?"}), 5, 3)
        self.assertEqual((got.asked, got.done), (5, 3))

    def test_a_summary_uses_finished_work_and_shows_lost_work(self):
        got = summary(10, [Count(10, 10, 2.0), Count(10, 8, 1.0), Count(10, 10, 4.0)], 60)
        self.assertEqual(got, {"size": 10, "runs": 3, "done_each_run": [10, 8], "p50": 300, "slowest": 150, "fastest": 480})
        self.assertIsNone(summary(1, [Count(1, 1, 0.0)], 1)["p50"])
        self.assertIsNone(summary(1, [], 1)["fastest"])

    def test_the_figures_of_the_committed_result_agree(self):
        self.assertTrue(sealed(COMMITTED))
        self.assertEqual((COMMITTED["model"], COMMITTED["note"]), (None, rates.NOTE))
        for name, size in (("reservations_per_second", 500), ("verified_answers_per_minute", 30)):
            rows = COMMITTED[name]
            self.assertEqual([(r["size"], r["done_each_run"], r["runs"]) for r in rows], [(size, [size], 5), (2 * size, [2 * size], 5)])
            for r in rows:
                self.assertTrue(0 < r["slowest"] <= r["p50"] <= r["fastest"])

    def test_a_stub_run_is_marked_and_has_the_form_of_the_committed_result(self):
        got = rates.measure(programs(), runs=2, tasks=8, questions=2)
        self.assertTrue(sealed(got))
        self.assertIs(got.pop("stub"), True)
        self.assertEqual(set(got), set(COMMITTED))
        self.assertEqual([r["done_each_run"] for r in got["reservations_per_second"] + got["verified_answers_per_minute"]], [[8], [16], [2], [4]])
        self.assertEqual(set(got["reservations_per_second"][0]), set(COMMITTED["reservations_per_second"][0]))
        self.assertRaisesRegex(DsiError, "bad_count", rates.measure, programs(), runs=0)

    @unittest.skipUnless(legacy.available(), "needs Node and the old code")
    def test_rounding_is_the_old_one(self):
        values = [0.5, 1.5, 2.5, 0.05, 0.15, 0.25, 0.35, 1.005, 2.675, 167.65, 1e-9, 999.95, -0.5, -1.25]
        node = "process.stdout.write(JSON.stringify(JSON.parse(process.argv[1]).map((x)=>[Math.round(x*10)/10,Math.round(x)])))"
        old = subprocess.run(["node", "-e", node, json.dumps(values)], capture_output=True, text=True, check=True).stdout
        self.assertEqual([[rounded(v), rounded(v, 0)] for v in values], json.loads(old))


CHILD = r"""
import json, pathlib, sys
job = json.loads(sys.argv[-1])
fault, log = sys.argv[1], pathlib.Path(sys.argv[2])
with log.open("a") as f: f.write(json.dumps(job) + "\n")
cache = pathlib.Path(job["home"], "code-index", "example__product.search")
if fault == "exit": sys.exit("made up")
if job.get("index"): print("{}"); sys.exit()
cold = not cache.exists()
if job.get("use_cache", True): cache.mkdir(parents=True, exist_ok=True); (cache / "words").write_bytes(b"x" * 10)
answer = "b" if fault == "differs" and cold and job.get("use_cache", True) else "a"
n = len(job["questions"]) - (fault == "loses")
print(json.dumps({"each_ms": [100] * min(n, 5) + [2] * (n - 5), "answers": answer * 64 if fault != "silent" else None, "timing": {"rank": 1.6}, "files": 3, "passages": 4, "peak_bytes": 2500000 if fault != "no_peak" else None}))
"""


class Search(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory()), "log")

    def run_with(self, fault="none", sizes=(2,), **counts):
        run = search.process([sys.executable, "-I", "-c", CHILD, fault, str(self.log)])
        return search.made_up(run, sizes, **{"warm": 4, "cold": 2, "plain": 3, **counts})

    def test_the_stages_run_in_order_and_are_summed_up(self):
        got = self.run_with()
        self.assertTrue(sealed(got))
        row = got["rows"][0]
        self.assertEqual((row["files"], row["passages"], row["word_index_bytes"], row["answers_that_differ"]), (3, 4, 10, 0))
        self.assertEqual([row[k]["runs"] for k in ("without_word_index", "first_question", "later_question", "same_process")], [3, 2, 4, 45])
        self.assertEqual(row["same_process"], {"runs": 45, "p50_ms": 2, "p95_ms": 2, "peak_mb": 3})
        self.assertEqual((row["later_question_phases_p50_ms"], row["first_question"]["peak_mb"]), ({"rank": 2}, 3))
        jobs = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([len(j.get("questions", [])) for j in jobs], [0] + [1] * 9 + [50])
        self.assertEqual([j.get("use_cache", True) for j in jobs[1:]], [False] * 3 + [True] * 7)
        self.assertEqual([j["questions"][0] for j in jobs[6:10]], list(search.QUESTIONS[:4]))

    def test_faults(self):
        self.assertEqual(self.run_with("differs")["rows"][0]["answers_that_differ"], 2)
        self.assertIsNone(self.run_with("no_peak")["rows"][0]["later_question"]["peak_mb"])
        for fault, code in (("exit", "search_command_failed"), ("silent", "answers_not_reported"), ("loses", "questions_lost")):
            self.assertRaisesRegex(DsiError, code, self.run_with, fault)
        for wrong in ({"warm": 0}, {"cold": 0}, {"sizes": (0,)}):
            self.assertRaisesRegex(DsiError, "bad_count", self.run_with, **wrong)
        with self.assertRaises(DsiError) as caught:
            search.process(["/nonexistent/program"])({})
        self.assertEqual((caught.exception.exit, caught.exception.code), (6, "search_command_not_found"))

    def test_the_command(self):
        def run(*argv):
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                return command.main(["search", *argv]), out.getvalue()

        child = ["--", sys.executable, "-I", "-c", CHILD, "none", str(self.log)]
        self.assertEqual(run("5")[0], 6)
        self.assertEqual([run(*a)[0] for a in (("x",), ("0",), ("--clone", "a"), ("--clone", "a", "--repo", "b", "--home", "c", "--other", "d"))], [2] * 4)
        code, out = run("2", *child)
        self.assertEqual((code, json.loads(out)["rows"][0]["corpus"]), (0, "made up"))
        with workspace({"a.js": "1"}) as place:
            code, out = run("--clone", str(place.clone), "--repo", "example/product", "--revision", place.revision, "--home", str(place.home), *child)
        row = json.loads(out)["rows"][0]
        self.assertEqual((code, row["corpus"], row["revision"]), (0, "product", place.revision))
        self.assertNotIn(str(place.home), out)

    def test_a_made_up_repository_is_the_same_each_time(self):
        revisions = []
        for _ in range(2):
            with workspace(search.corpus(3)) as place:
                revisions.append(place.revision)
                self.assertEqual(json.loads((place.home / "research/exclusion.v1.json").read_text())["ids"], [])
            self.assertFalse(place.clone.exists())
        self.assertEqual(revisions, ["db38ca107f5bca0c09d2a95388e2fe6fc43a71b3"] * 2)

    def test_known_corpus(self):
        self.assertEqual(digest(search.corpus(20)), CORPUS_20)
        self.assertNotEqual(digest(search.corpus(20, 12)), CORPUS_20)

    @unittest.skipUnless(legacy.available(), "needs Node and the old code")
    def test_the_corpus_is_the_old_one(self):
        cases = [(0, 11), (1, 1), (20, 11), (40, 2**31 - 1), (30, 987654321)]
        old = legacy.call([{"module": "benchmarks/scaling/search.mjs", "export": "corpus", "args": list(c)} for c in cases])
        self.assertEqual([search.corpus(*c) for c in cases], [r["ok"] for r in old])
        self.assertEqual(digest(old[2]["ok"]), CORPUS_20)
        text = (legacy.REPO / "benchmarks/scaling/search.mjs").read_text("utf-8")
        self.assertEqual(json.loads(re.search(r"const QUESTIONS = (\[.*?\]);", text)[1]), list(search.QUESTIONS))

    @unittest.skipUnless(legacy.available(), "needs Node and the old code")
    def test_the_old_search_runs_under_the_new_bench(self):
        run = search.process(["node", "--no-warnings", str(legacy.REPO / "benchmarks/scaling/search-child.mjs")])
        row = search.made_up(run, (30,), warm=2, cold=1, plain=2)["rows"][0]
        self.assertEqual((row["files"], row["answers_that_differ"]), (30, 0))
        self.assertGreater(row["word_index_bytes"], 0)
        self.assertGreater(row["later_question"]["peak_mb"], 10)


CORPUS_20 = "28a83ff97522fe0e6596355ec2b4c0430feb6573bb9392116c81516c8919a77f"


if __name__ == "__main__":
    unittest.main()
