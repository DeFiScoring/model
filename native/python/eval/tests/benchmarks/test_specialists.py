"""One model against routed specialists. Translated from test/scaling/specialists.test.mjs.

The assistant is the JavaScript one behind a bridge, or a stub where a test looks at the bench itself.
"""

import json
import random
import re
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from dsi_eval.benchmarks import specialists
from dsi_eval.benchmarks.made_up import workspace
from dsi_eval.benchmarks.specialists import ASSUMED, BUDGET, FILES, TASKS, Lookup, Models, Text, compare, judge, on_server, simulate, simulated
from dsi_eval.core.canonical import digest, sealed
from dsi_eval.core.errors import ROOT, DsiError
from tests import legacy
from tests.benchmarks.legacy_assistant import assistant, sources

MODULE = "benchmarks/scaling/specialists.mjs"
MEASURED_AT = "f6c863f"  # the commit that recorded the committed result
COMMITTED = json.loads((ROOT / "benchmarks/scaling/specialists-simulated.v1.json").read_bytes())
RATES = {"author_error": 0.5, "challenger_misses": 0.3, "challenger_false_alarm": 0.05}
TIMES = ("ms_p50", "ms_p95")


def has_commit(name):
    return subprocess.run(["git", "cat-file", "-e", f"{name}^{{commit}}"], cwd=ROOT, capture_output=True, check=False).returncode == 0


def answer(*claims, status="answered", facts=(), files=(), to_read=0, reason=None):
    return {
        "status": status,
        "abstention_reason": reason,
        "claims": [{"text": c} for c in claims],
        "claims_to_review": to_read,
        "facts": list(facts),
        "evidence": [{"citations": [{"path": f} for f in files]}],
    }


class StubAssistant:
    """Not the assistant. It puts the documents in one block and believes every claim."""

    stub = True

    def __init__(self):
        self.requests = []

    def _ask(self, question, infer, **more):
        text = "\n".join(t for name, t in FILES.items() if name.endswith(".md"))
        request = {"messages": [{"role": "user", "content": f'<evidence label="E1" status="ADMITTED">\n{text}\n</evidence>\n\nQuestion: {question}'}], **more}
        said = infer(request)
        self.requests.append(request)
        claims = [c["text"] for c in said["json"]["claims"]] if said["ok"] else []
        return answer(*claims, status="answered" if claims else "abstained", to_read=len(claims), reason=None if claims else "nothing")

    def ask(self, question, infer, *, with_index):
        return self._ask(question, infer)

    def ask_routed(self, question, *, author, challenger, budget):
        got = self._ask(question, author)
        challenger({"messages": [{"role": "user", "content": "\n".join(f"Claim: {c['text']}" for c in got["claims"])}]})
        return {"answer": got, "tokens": 7, "reasons": ["first", "last", None]}


@contextmanager
def stub(_):
    yield StubAssistant()


@unittest.skipUnless(legacy.available(), "needs Node and the old code")
class WithTheOldAssistant(unittest.TestCase):
    def setUp(self):
        self.place = self.enterContext(workspace(FILES))
        self.assistant = self.enterContext(assistant()(self.place))

    def test_the_arms_get_the_same_budget_and_questions_and_the_run_repeats(self):
        def go():
            return specialists._without(compare(self.assistant, simulated(**RATES)), *TIMES)

        first = go()
        self.assertEqual(go(), first)
        for arm in first.values():
            self.assertEqual(arm["questions"], 11)
            self.assertTrue(0 < arm["tokens"] <= BUDGET["tokens"] * 11)

    def test_models_without_mistakes_give_no_wrong_claim_and_still_need_a_reader(self):
        arm = compare(self.assistant, simulated(author_error=0, challenger_misses=0, challenger_false_alarm=0))["routed_specialists"]
        self.assertEqual((arm["answered_right"], arm["with_a_wrong_claim"]), (11, 0))
        self.assertGreater(arm["claims_for_a_reader"], 0)

    def test_a_server_that_is_not_there_leaves_abstentions_and_the_index_answers(self):
        def gone(_):
            return {"ok": False, "error": {"code": "backend_unavailable", "class": "backend", "retryable": True}}

        got = compare(self.assistant, Models(gone, gone))
        routed = got["routed_specialists"]
        self.assertEqual((got["single_model"]["answered_right"], routed["answered_right"], routed["with_a_wrong_claim"]), (1, 3, 0))
        self.assertIsNone(got["single_model"]["tokens"], "a failed call without a count makes the total unknown")

    def test_the_same_numbers_as_the_old_program_on_the_same_assistant(self):
        run = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", _OLD, json.dumps(RATES)], cwd=legacy.REPO, capture_output=True, text=True, check=True)
        self.assertEqual(specialists._without(compare(self.assistant, simulated(**RATES), repeats=3), *TIMES), json.loads(run.stdout))


_OLD = f"""
const {{compare,simulated,workspace}}=await import(new URL('{MODULE}','file://'+process.cwd()+'/').href),w=workspace();
const r=await compare(w,{{...simulated(JSON.parse(process.argv[1])),repeats:3}});w.close();
for(const x of Object.values(r)){{delete x.ms_p50;delete x.ms_p95}}process.stdout.write(JSON.stringify(r));
"""


class Committed(unittest.TestCase):
    def test_the_file_is_sealed_simulated_and_adds_up(self):
        self.assertTrue(sealed(COMMITTED))
        self.assertEqual((COMMITTED["evidence"], COMMITTED["budget_per_question"], COMMITTED["tasks"]), ("simulated", BUDGET, len(TASKS)))
        self.assertEqual([r["assumed"] for r in COMMITTED["rows"]], list(ASSUMED))
        for row in COMMITTED["rows"]:
            for arm in row["arms"].values():
                self.assertEqual(arm["questions"], 20 * len(TASKS))
                self.assertLessEqual(arm["answered_right"] + arm["with_a_wrong_claim"], arm["questions"])

    @unittest.skipUnless(legacy.available() and has_commit(MEASURED_AT), "needs Node and the commit of the committed result")
    def test_the_committed_result_is_reproduced(self):
        """The later assistant counts a few more tokens in the routed arm, so the assistant of that commit is used."""
        with sources(MEASURED_AT) as root, ThreadPoolExecutor(2) as pool:
            parts = list(pool.map(lambda a: simulate(assistant(root), assumed=[a]), ASSUMED))
        whole = {**parts[0], "rows": [row for part in parts for row in part["rows"]]}
        del whole["digest"]
        self.assertEqual(digest(whole), COMMITTED["digest"])


class Bench(unittest.TestCase):
    def test_judge(self):
        text, there, missing = TASKS[0], Lookup("q", "src/a.js"), Lookup("q", None)
        cases = [
            (text, answer(text.right, text.wrong[0], to_read=2), (1, 1, 2, False)),
            (text, answer(status="abstained"), (0, 0, 0, True)),
            (there, answer(facts=[1], files=["src/a.js"]), (1, 0, 0, False)),
            (there, answer(files=["src/a.js"]), (0, 0, 0, False)),
            (there, answer(facts=[1], files=["src/b.js"]), (0, 0, 0, False)),
            (there, answer(text.right, facts=[1], files=["src/a.js"]), (1, 1, 0, False)),
            (missing, answer(status="abstained"), (1, 0, 0, True)),
            (missing, answer("made up"), (0, 1, 0, False)),
        ]
        for task, given, wanted in cases:
            self.assertEqual(tuple(judge(task, given).values()), wanted, given)

    def test_an_arm_counts_an_answer_with_any_wrong_claim_as_not_right(self):
        row = {"right": 1, "wrong": 0, "to_read": 1, "abstained": False, "tokens": 5, "ms": 1.26, "calls": 1, "stop": "b"}
        got = specialists._arm([row, {**row, "wrong": 1, "ms": 9}, {**row, "stop": "a", "ms": 3}, {**row, "stop": None}])
        self.assertEqual((got["answered_right"], got["with_a_wrong_claim"], got["tokens"], got["reasons"]), (3, 1, 20, {"a": 1, "b": 2}))
        self.assertEqual((got["ms_p50"], got["ms_p95"], list(got["reasons"])), (1.3, 9, ["a", "b"]))
        self.assertIsNone(specialists._arm([row, {**row, "tokens": None}])["tokens"])

    def test_the_budget_shrinks_with_use_and_a_false_count_is_unknown(self):
        seen, said = [], {"ok": True, "tokens_in": 30, "tokens_out": 12}
        model = specialists._Metered(lambda q: seen.append(q) or said, BUDGET)
        model({})
        model({})
        self.assertEqual(([q["max_tokens"] for q in seen], seen[0]["max_ms"], model.tokens, model.calls), ([18_000, 17_958], 60_000, 84, 2))
        for bad in ({**said, "ok": False}, {**said, "tokens_in": None}, {**said, "tokens_out": 1.5}, {**said, "tokens_out": True}):
            model = specialists._Metered(lambda _, bad=bad: bad)
            model({})
            self.assertIsNone(model.tokens, bad)

    def test_a_stub_is_marked_and_a_simulation_has_no_times(self):
        got = simulate(stub, assumed=ASSUMED[:1], repeats=1)
        self.assertTrue(sealed(got))
        self.assertEqual((got["stub"], got["evidence"]), (True, "simulated"))
        arm = got["rows"][0]["arms"]["routed_specialists"]
        self.assertFalse(set(TIMES) & set(arm))
        self.assertEqual((arm["reasons"], arm["tokens"], arm["model_calls"]), ({"last": 11}, 77, 22))

    def test_random_weights_give_times_and_no_quality(self):
        def noise(_):
            return {"ok": True, "json": {"claims": []}, "tokens_in": 3, "tokens_out": 4}

        got = on_server(stub, noise, load_ms=12.34, synthetic=True)
        self.assertEqual((got["evidence"], got["weights"], got["quality"], got["load_ms"]), ("measured", "random", None, 12.3))
        self.assertEqual(set(got["arms"]["single_model"]), {"questions", "abstained", "model_calls", "reasons", "tokens", *TIMES})
        self.assertRaisesRegex(DsiError, "synthetic_weights_only", on_server, stub, noise, load_ms=1)

    def test_nothing_connected_is_unavailable(self):
        for call in (lambda: simulate(None), lambda: on_server(None, None, load_ms=1, synthetic=True), lambda: on_server(stub, None, load_ms=1, synthetic=True)):
            with self.assertRaises(DsiError) as caught:
                call()
            self.assertEqual(caught.exception.exit, 6)

    def test_each_text_question_can_be_answered_from_the_files(self):
        documents = "\n".join(FILES.values())
        for task in TASKS:
            if isinstance(task, Text):
                self.assertEqual(documents.count(task.quote), 1)
                self.assertFalse(set(task.wrong) & specialists.RIGHT)

    @unittest.skipUnless(legacy.available(), "needs Node and the old code")
    def test_the_models_answer_like_the_old_ones(self):
        rng = random.Random(29)  # noqa: S311
        old = """
const {simulated}=await import(new URL('MODULE','file://'+process.cwd()+'/').href);let text='';for await(const c of process.stdin)text+=c;
const out=[];for(const{rates,asked}of JSON.parse(text)){const m=simulated(rates),r=[];for(const[who,request]of asked)r.push(await m[who](request));out.push(r)}process.stdout.write(JSON.stringify(out));
""".replace("MODULE", MODULE)
        runs = []
        for _ in range(60):
            rates = {k: round(rng.random(), 3) for k in RATES} | {"seed": rng.randrange(2**31)}
            asked = []
            for _ in range(12):
                task = rng.choice(TASKS)
                blocks = rng.sample([*FILES.values(), "short", "\U0001f600 caf\u00e9 twelve"], rng.randrange(4))
                evidence = "\n\n".join(f'<evidence label="E{i}" status="ADMITTED" source="x">\n{b.rstrip()}\n</evidence>' for i, b in enumerate(blocks, 1))
                claims = [c for t in rng.sample([t for t in TASKS if isinstance(t, Text)], 3) for c in (t.right, *t.wrong)]
                asked.append(["author", {"messages": [{"role": "system", "content": "rules"}, {"role": "user", "content": f"{evidence}\n\nQuestion: {task.q}"}]}])
                asked.append(["challenger", {"messages": [{"role": "user", "content": "\n\n".join(f"Claim: {c}\nQuote: x" for c in claims)}]}])
            runs.append({"rates": rates, "asked": asked})
        done = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", old], input=json.dumps(runs), cwd=legacy.REPO, capture_output=True, text=True, check=True)
        for run, wanted in zip(runs, json.loads(done.stdout), strict=True):
            models = simulated(**run["rates"])
            self.assertEqual([getattr(models, who)(request) for who, request in run["asked"]], wanted)
        self.assertGreater(len(re.findall('"deny"', done.stdout)), 100)


if __name__ == "__main__":
    unittest.main()
