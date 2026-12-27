import json
import subprocess
import unittest
from collections import Counter
from pathlib import Path

from dsi_eval.portfolio.retrieval_cases import ANSWERABLE, ATTRIBUTES, UNANSWERABLE, make, score, served
from tests.native import programs

MADE = make("test")


def reply(q, *, refuse=False, extra=()):
    """What a perfect retriever would say, or a refusal, or support by any passage."""
    want = [p for p in q["parts"] if p]
    if refuse or not (want or extra):
        return {"status": "refused", "passages": []}
    out = {"status": "ok", "passages": [{"id": p, "supported": True} for p in (*want, *extra)]}
    return {**out, "parts": [{"status": "supported" if p else "insufficient_evidence"} for p in q["parts"]]} if len(q["parts"]) > 1 else out


def scored(answer):
    return score(MADE, {q["id"]: answer(q) for q in MADE["questions"]})


class Cases(unittest.TestCase):
    def test_the_set_is_complete_and_follows_from_its_seed(self):
        self.assertEqual(make("test"), MADE)
        self.assertNotEqual(make("other")["documents"], MADE["documents"])
        self.assertEqual(Counter(q["condition"] for q in MADE["questions"]), dict.fromkeys((*ANSWERABLE, *UNANSWERABLE), len(ATTRIBUTES)))
        self.assertEqual(len({q["query"] for q in MADE["questions"]}), len(MADE["questions"]))
        self.assertGreaterEqual(len({q["family"] for q in MADE["questions"] if q["condition"] in UNANSWERABLE}), 73)

    def test_nothing_that_is_served_shows_what_is_expected(self):
        shown = served(MADE)
        self.assertEqual({k for q in shown["questions"] for k in q}, {"id", "query", "as_of"})
        for word in (*UNANSWERABLE, "condition", "parts", "family"):
            self.assertNotIn(word, json.dumps(shown))

    def test_a_question_without_an_answer_really_has_none(self):
        """No passage that existed at the time states the value for the name in the question."""
        texts = [d for d in MADE["documents"] if d["valid_from"] < "2026-06-01"]
        for q in (q for q in MADE["questions"] if q["condition"] in UNANSWERABLE and q["condition"] != "two_parts_one_unanswerable"):
            a = next(a for a in ATTRIBUTES if q["family"].endswith("/" + a.name))
            head, tail = a.asks.split("{p}")
            name = q["query"].removeprefix(head).removesuffix(tail)
            before, after = (x.strip(" .") for x in a.states.format(p=name, v="|").split("|"))
            for d in texts:
                stated = before.lower() in d["text"].lower() and (after in d["text"])
                self.assertFalse(stated and a.silent.format(p=name)[1:] not in d["text"], (q["query"], d["text"]))

    def test_the_score_tells_good_and_bad_retrievers_apart(self):
        perfect = scored(reply)
        self.assertEqual((perfect["answered_rightly"]["rate"], perfect["refused_rightly"]["rate"]), (1, 1))
        silent = scored(lambda q: reply(q, refuse=True))
        self.assertEqual(silent["answered_rightly"]["rate"], 0)
        self.assertEqual(silent["by_condition"]["two_parts_one_unanswerable"], {"needless_refusal": 15})
        eager = scored(lambda q: {"status": "ok", "passages": [{"id": "doc-0001", "supported": True}]})
        self.assertEqual((eager["refused_rightly"]["rate"], eager["by_condition"]["near_miss"]), (0, {"answered_without_basis": 15}))
        self.assertEqual(score(MADE, {})["by_condition"]["direct"], {"missing": 15})

    def test_the_retriever_of_the_runtime_answers_every_question(self):
        """It shows that the bench works. How well the retriever does is a measurement, not a condition of this test."""
        python = programs.runtime_python()
        self.assertTrue(python, programs.MISSING)
        worker = [str(python), "-P", str(Path(__file__).with_name("retrieval_worker.py"))]
        done = subprocess.run(worker, input=json.dumps(served(MADE)), capture_output=True, text=True, env=programs.environment(), check=False)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        report = score(MADE, json.loads(done.stdout))
        self.assertNotIn("missing", {k for v in report["by_condition"].values() for k in v})


if __name__ == "__main__":
    unittest.main()
