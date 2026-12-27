"""Arm C with a real index: the Go program builds it, and the Python retriever and packer of the runtime read it."""

import json
import threading
import unittest
from dataclasses import replace

from dsi_eval.benchmarks.made_up import workspace
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.suite import development_records
from dsi_eval.runner.arms import retrieval
from dsi_eval.runner.members import retriever_index
from tests.runner.support import ONES, go, part, right
from tests.runner.test_arms import model

from . import programs

NAME, AS_OF = "example/arm-c", "2027-01-01T00:00:00Z"
FILES = {
    "src/notes.mjs": "// How to report the parameter value in force at a date.\nexport function parameterInForce(sources) { return sources; }\n",
    "evaluation/protocol/eval-answers/key.mjs": "// SECRET parameter value in force\nexport const parameterInForce = 1;\n",
}


class NativeRetriever:
    """`retrieval.search` of the runtime behind the narrow interface of the arm. The release of the arm is None: there is no research."""

    def __init__(self, python, place):
        self.python, self.place, self.found = python, place, []

    def search(self, query, *, cancelled):
        assert query["release"] is None and not cancelled.is_set()
        asked = {k: query[k] for k in ("query", "revision", "as_of")}
        self.found.append(programs.search(self.python, self.place.home, clone=self.place.clone, repo=NAME, k=8, **asked))
        return self.found[-1]


class _Context:
    cancelled = threading.Event()


class ArmC(unittest.TestCase):
    def test_arm_c_retrieves_from_a_real_index_and_the_evaluation_directory_never_reaches_the_context(self):
        built, python = programs.go_programs(), programs.runtime_python()
        self.assertTrue(built and python, programs.MISSING)
        cases = part(["pro-001"])
        with workspace(FILES) as place:
            programs.build_index(built, place.home, clone=place.clone, repo=NAME, revision=place.revision)
            corpora = programs.runtime_part(python, "retrieval.passages", {"clone": str(place.clone), "name": NAME, "revision": place.revision}, place.home)
            self.assertIn("parameterInForce", json.dumps(corpora))
            corpus = {"corpora": corpora, "scan": scan(cases=[r for r in development_records() if r["id"] == "pro-001"], answers=cases.answers, corpora=corpora)}
            self.assertIs(corpus["scan"]["clean"], True)

            def pack(**value):
                return programs.runtime_part(python, "retrieval.pack", value)

            retriever = NativeRetriever(python, place)
            index = retriever_index(id="ix", retriever=retriever, pack=pack, revision=place.revision, as_of=AS_OF, budget_tokens=800, config_digest=ONES, synthetic=True)
            context = index.call({"prompt": "parameterInForce"}, _Context()).output
            self.assertIn("src/notes.mjs", context)
            self.assertIn("return sources;", context)
            fixed = replace(index, call=lambda _r, c: index.call({"prompt": "parameterInForce"}, c))
            gateway, made = model(lambda _r: json.dumps(right(cases.tasks[0])))
            run = go(retrieval("c", fixed, made, "test-double", corpus), cases)
            self.assertEqual((run["results"][0]["outcome"], run["results"][0]["usage"]["calls"]), ("submitted", 2))
            seen = gateway.requests[0][1]["messages"][1]["content"]
            self.assertIn("<<REFERENCE", seen)
            self.assertIn("src/notes.mjs", seen)
            self.assertIsNone(index.call({"prompt": "zebra quantum"}, _Context()).output)  # a refused search gives no context
            self.assertEqual((retriever.found[-1]["status"], retriever.found[-1]["code"]), ("refused", "insufficient_evidence"))
        for shown in (corpora, retriever.found, context, seen):
            self.assertNotRegex(json.dumps(shown), "SECRET|eval-answers")


if __name__ == "__main__":
    unittest.main()
