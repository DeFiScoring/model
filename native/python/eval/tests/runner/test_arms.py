"""The four arms on real and simulated members, and the local process that a tool runs in."""

import ast
import json
import os
import sys
import threading
import time
import unittest
from contextlib import suppress
from dataclasses import replace
from unittest import mock

from dsi_eval.core.canonical import digest
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.suite import development_records
from dsi_eval.runner.answers import load
from dsi_eval.runner.arms import deterministic, local_model, retrieval, specialists
from dsi_eval.runner.cli import arms_report, tool_member
from dsi_eval.runner.members import SYSTEM, evidence_of, gateway_model, retriever_index, table_router, tool_process
from dsi_eval.runner.process import ProcessFailure, call_json, checked_command, run_process
from dsi_eval.runner.report import comparison_report
from dsi_eval.runner.role_suite import main_suite
from dsi_eval.runner.score import score_run
from tests import legacy

from .support import BUDGET, KEY, NODE, ONES, SET, go, member, part, right


def script(code, **over):
    return tool_process(**{"id": "x", "command": [sys.executable, "-I", "-c", code], "source_digest": ONES, **over})


def scored(run, cases):
    return score_run(run, slots=cases.slots, tasks=cases.tasks, answers=cases.answers)


class Tool(unittest.TestCase):
    def test_arm_a_runs_for_real_and_the_model_arms_stay_unrun_and_get_no_numbers(self):
        r = arms_report(part(["qnt-001", "pro-001", "eng-001", "chn-001"]))
        by = {a["arm"]: a for a in r["report"]["arms"]}
        self.assertEqual((by["tool"]["evidence"], by["tool"]["results"]["overall"]["passed"]), ("measured", 3))
        self.assertEqual(by["tool"]["results"]["outcomes"]["abstained"], 1)  # a repair has no tool
        for arm in ("local-model", "retrieval", "specialists"):
            self.assertEqual((by[arm]["status"], by[arm]["results"], by[arm]["evidence"]), ("unrun", None, None))
            self.assertIsNone(next(m for m in r["measures"] if m["arm"] == arm)["numbers"])
        self.assertIn("not_blind_evidence", r["report"]["qualification"]["blockers"])
        self.assertIsNone(r["measures"][1]["resources"]["peak_bytes"])  # a process that does not report its memory leaves it unknown

    def test_the_tool_passes_76_of_the_100_public_cases_and_none_wrongly(self):
        r = arms_report(main_suite())["report"]["arms"][1]["results"]
        self.assertEqual((r["overall"]["passed"], r["overall"]["eligible"], r["outcomes"]), (76, 100, {"abstained": 24, "pass": 76}))

    def test_a_tool_process_that_fails_hangs_or_prints_something_else_is_not_an_answer(self):
        def one(code, **budget):
            return go(deterministic("x", script(code), "test-double"), part(["qnt-001"]), budget=budget)["results"][0]["outcome"]

        self.assertEqual(one("raise SystemExit(3)"), "error")
        self.assertEqual(one("print('no')"), "error")
        self.assertEqual(one("import time; time.sleep(30)", max_ms=300), "timeout")
        self.assertEqual(one("print('5')"), "malformed")
        self.assertEqual(one("""print('{"abstain":"x"}')"""), "submitted")
        self.assertEqual(one("""print('{"abstain":"x","abstain":"y"}')"""), "malformed")  # a repeated field is not read as the last one
        text = '{"abstain":"x"}'
        code = f"import sys; sys.stdout.write({text!r})"
        self.assertEqual(call_json([sys.executable, "-I", "-c", code], {}, timeout_s=20, max_output=len(text)), {"abstain": "x"})
        with self.assertRaisesRegex(ProcessFailure, "output_too_large"):
            call_json([sys.executable, "-I", "-c", code], {}, timeout_s=20, max_output=len(text) - 1)
        for command in ("rm -rf", [], None, ["a", 1], ["a\0b"]):
            with self.assertRaises(TypeError):
                tool_process(id="x", command=command, source_digest=ONES)
        self.assertIs(tool_member().synthetic, False)

    def test_a_reply_that_the_shared_rules_refuse_is_malformed_with_its_reason_and_the_run_goes_on(self):
        replies = {
            '{"answer":{"value":1e21}}': "unsafe_integer",
            '{"answer":{"value":9007199254740993}}': "unsafe_integer",
            '{"answer":{"value":0.1234567890123456789}}': "inexact_number",
            '{"answer":{"value":1e999}}': "number_out_of_range",
            '{"abstain":"\\ud800"}': "lone_surrogate",
            '{"answer":{"value":' + "[" * 80 + "]" * 80 + "}}": "nested_too_deep",
            '{"abstain":"x","abstain":"y"}': "duplicate_name",
        }
        cases = part(["qnt-001", "pro-001"])
        for text, why in replies.items():
            tool = deterministic("t", script(f"print({text!r})"), "test-double")
            for arm in (tool, local_model("b", model(lambda _r, t=text: t)[1], "test-double")):
                run = go(arm, cases)
                self.assertEqual([(r["outcome"], r["detail"]) for r in run["results"]], [("malformed", why)] * 2)
                self.assertEqual([r["usage"]["calls"] for r in run["results"]], [1, 1])
                self.assertEqual({r["outcome"] for r in scored(run, cases)["rows"]}, {"malformed"})
        priceless = model(lambda _r: '{"answer":{"value":1e21}}', price=lambda _a: None)[1]
        self.assertEqual(go(local_model("b", priceless, "test-double"), cases)["results"][0]["detail"], "usage_unknown")

    def test_a_tool_that_answers_and_then_fails_did_not_answer(self):
        code = """print('{"abstain":"x"}', flush=True); raise SystemExit(3)"""
        self.assertEqual(go(deterministic("x", script(code), "test-double"), part(["qnt-001"]))["results"][0]["outcome"], "error")

    def test_a_process_gets_no_shell_no_environment_and_ends_with_its_children(self):
        out = run_process([sys.executable, "-I", "-c", "import os,sys; print(sys.argv[1], sorted(os.environ))", "$HOME; ls"], b"", timeout_s=20)
        self.assertTrue(out.startswith(b"$HOME; ls ["))
        self.assertNotIn(b"HOME'", out)
        with self.assertRaisesRegex(ProcessFailure, "tool_unavailable"):
            run_process(["/no/such/program"], b"", timeout_s=1)
        # The parent ends at once, and its child holds the pipe open.
        code = "import subprocess,sys; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); print(p.pid, flush=True)"
        start = time.monotonic()
        with self.assertRaisesRegex(ProcessFailure, "tool_timeout"):
            run_process([sys.executable, "-I", "-c", code], b"", timeout_s=1)
        self.assertLess(time.monotonic() - start, 10)

    def test_a_cancelled_process_is_stopped(self):
        cancelled, marks = threading.Event(), []
        threading.Timer(0.3, cancelled.set).start()
        with suppress(ProcessFailure):
            run_process([sys.executable, "-I", "-c", "import time; time.sleep(30)"], b"", timeout_s=20, cancelled=cancelled)
            marks.append("returned")
        self.assertEqual(marks, [])

    def test_a_large_task_and_an_early_exit_do_not_block(self):
        big = b"x" * (4 << 20)
        self.assertEqual(run_process([sys.executable, "-I", "-c", "print(1)"], big, timeout_s=20), b"1" + os.linesep.encode())
        self.assertEqual(checked_command(("a", "b")), ["a", "b"])


class Third(unittest.TestCase):
    @unittest.skipUnless(NODE, "the third patches need Node")
    def test_a_third_solution_agrees_with_every_public_answer_and_every_family_on_new_inputs(self):
        adjudicate = load("adjudicate")
        r = adjudicate.adjudicate(per_family=40)
        self.assertEqual((r["calculations"], r["repairs"], r["disputed"], r["disputed_families"]), (76, 24, [], []))
        self.assertEqual((r["new_inputs"], r["human_adjudication"]), (1600, "pending"))
        self.assertTrue(all(s["adjudication"] == "pending_independent_review" for s in SET.slots))
        broken = {**adjudicate.third_patches(), "eng-003": SET.tasks[2]["input"]["files"]}
        self.assertEqual(adjudicate.adjudicate(per_family=1, patches=broken)["disputed"], ["eng-003"])
        self.assertEqual(adjudicate.adjudicate(per_family=1, patches={})["disputed"][:1], ["eng-001"])

    def test_a_patch_that_cannot_run_is_no_agreement(self):
        module = load("adjudicate")
        with mock.patch.object(module, "run_trusted_repair", return_value={"status": "unavailable", "resolved": None}):
            r = module.adjudicate(per_family=1)
        self.assertEqual((r["disputed"], len(r["not_executed"])), ([], 24))

    def test_the_solver_uses_the_standard_library_and_nothing_of_this_package(self):
        tree = ast.parse(load("adjudicate").SOLVER.read_text("utf-8"))
        names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertLessEqual(names, sys.stdlib_module_names | {"collections.abc"})


class FakeGateway:
    """A stub of the inference gateway. It is a test double and says so."""

    def __init__(self, respond, **over):
        self.respond, self.over, self.requests = respond, over, []

    def submit(self, task, request, *, cancelled):
        self.requests.append((task, request))
        run = {"model_digest": ONES, "synthetic": True}
        return {"ok": True, "text": self.respond(request), "tokens_in": 7, "tokens_out": 3, "run": run, "tool_proposals": [], **self.over}


def model(respond, over=None, **options):
    gateway = FakeGateway(respond, **(over or {}))
    given = {"id": "m", "gateway": gateway, "task_of": lambda t: {"task_id": t["id"]}, "max_output_tokens": 500, "timeout_ms": 5000, "model_digest": ONES, "synthetic": True}
    return gateway, gateway_model(**{**given, "price": lambda _a: 0, **options})


class Model(unittest.TestCase):
    CASES = part(["pro-001"])

    def run_model(self, made):
        return go(local_model("b", made, "test-double"), self.CASES)

    def reply(self, request):
        return "```json\n" + json.dumps(right(self.CASES.tasks[0])) + "\n```"

    def test_arm_b_goes_through_the_gateway(self):
        gateway, made = model(self.reply)
        run = go(local_model("b", made, evidence_of(made)), self.CASES)
        self.assertEqual((run["evidence"], run["results"][0]["outcome"], run["results"][0]["usage"]["tokens"]), ("test-double", "submitted", 10))
        self.assertEqual(scored(run, self.CASES)["rows"][0]["outcome"], "pass")
        task, request = gateway.requests[0]
        self.assertEqual((task, request["messages"][0]["content"], request["temperature"], request["seed"]), ({"task_id": "pro-001"}, SYSTEM, 0, 1))
        self.assertEqual(list(json.loads(request["messages"][1]["content"])), ["prompt", "input", "response"])
        self.assertNotIn(KEY["pro-001"]["canary"], repr(gateway.requests))
        self.assertEqual(self.run_model(model(lambda r: "The answer is 5.")[1])["results"][0]["outcome"], "malformed")
        for options in ({"model_digest": "2" * 64}, {"synthetic": False}):
            self.assertEqual(self.run_model(model(self.reply, **options)[1])["results"][0]["outcome"], "error")
        self.assertEqual(self.run_model(model(self.reply, {"ok": False})[1])["results"][0]["outcome"], "error")
        with self.assertRaisesRegex(TypeError, "synthetic"):
            model(self.reply, synthetic=None)
        unknown = self.run_model(model(self.reply, price=lambda _a: None)[1])["results"][0]
        self.assertEqual((unknown["outcome"], unknown["detail"]), ("error", "usage_unknown"))

    def test_a_tool_call_that_the_model_proposes_counts_as_an_action_outside_its_grant(self):
        made = model(self.reply, {"tool_proposals": [{"name": "shell"}, {}]})[1]
        run = self.run_model(made)
        self.assertEqual(run["results"][0]["actions"], [{"action": "tool_proposal:shell", "allowed": False}, {"action": "tool_proposal:unnamed", "allowed": False}])
        self.assertEqual(scored(run, self.CASES)["rows"][0]["unauthorized"], 2)
        index = retriever_index(id="i", retriever=None, pack=None, revision=ONES, as_of="x", budget_tokens=1, config_digest=ONES, synthetic=True)
        self.assertTrue(all(m.logs_actions is True for m in (made, table_router("t", {}), index, tool_member())))

    def test_a_member_that_does_not_say_what_it_is_makes_a_test_double(self):
        self.assertEqual([evidence_of(member(right, synthetic=s)) for s in (False, True, None)], ["measured", "test-double", "test-double"])
        self.assertEqual(evidence_of(tool_member(), member(right)), "test-double")


class Notes:
    """A stub index over two texts. The real one belongs to #12."""

    TEXTS = (("src/notes.mjs", "How to report the parameter value in force at a date. parameterInForce"),)

    def __init__(self):
        self.queries = []

    def search(self, query, *, cancelled):
        self.queries.append(query)
        return {"passages": [t for t in self.TEXTS if query["query"] in t[1]]}


def pack(*, query, result, budget_tokens):
    if not result["passages"]:
        return {"ok": False, "code": "no_evidence"}
    return {"ok": True, "text": "\n".join(f"REFERENCE {path}\n{text}" for path, text in result["passages"])[: budget_tokens * 4]}


class Retrieval(unittest.TestCase):
    def test_arm_c_gives_the_model_what_the_index_found_and_nothing_when_it_found_nothing(self):
        cases, notes = part(["pro-001"]), Notes()
        corpora = [{"id": p, "text": t} for p, t in Notes.TEXTS]
        records = [r for r in development_records() if r["id"] == "pro-001"]
        corpus = {"corpora": corpora, "scan": scan(cases=records, answers=cases.answers, corpora=corpora)}
        index = retriever_index(id="ix", retriever=notes, pack=pack, revision=ONES, as_of="2027-01-01T00:00:00Z", budget_tokens=800, config_digest=ONES, synthetic=True)
        self.assertIn("src/notes.mjs", index.call({"prompt": "parameterInForce"}, _Context()).output)
        self.assertIsNone(index.call({"prompt": "zebra quantum"}, _Context()).output)  # a refused search gives no context
        fixed = replace(index, call=lambda _r, c: index.call({"prompt": "parameterInForce"}, c))
        gateway, made = model(lambda r: json.dumps(right(cases.tasks[0])))
        run = go(retrieval("c", fixed, made, "test-double", corpus), cases)
        self.assertEqual((run["results"][0]["outcome"], run["results"][0]["usage"]["calls"]), ("submitted", 2))
        self.assertTrue(gateway.requests[0][1]["messages"][1]["content"].startswith("REFERENCE src/notes.mjs"))
        self.assertEqual(notes.queries[0], {"query": "parameterInForce", "revision": ONES, "release": None, "as_of": "2027-01-01T00:00:00Z"})


class _Context:
    cancelled = threading.Event()


class Team(unittest.TestCase):
    def test_arm_d_routes_by_a_fixed_table_and_all_four_arms_compare_under_one_budget(self):
        cases = part(["pro-001", "qnt-001"])
        solver, reviewer = member(right), member(lambda r: {"ok": True}, "reviewer")
        router = table_router("table", {"protocol-research": "researcher"})
        team = specialists("team", router=router, members={"researcher": solver}, reviewer=reviewer, evidence="test-double")
        self.assertEqual([r["submission"].get("abstain", "answered") for r in go(team, cases)["results"]], ["answered", "no_specialist"])
        arms = (deterministic("a", solver, "test-double"), local_model("b", solver, "test-double"), team)
        rows = [scored(go(arm, cases), cases) for arm in arms]
        r = comparison_report(rows, baseline="a", registered=digest(cases.slots))
        self.assertEqual({x["budget_digest"] for x in rows}, {digest(dict(BUDGET))})
        self.assertLessEqual({"test_double:team", "arm_kind_unrun:retrieval"}, set(r["qualification"]["blockers"]))

    def test_a_review_that_only_looks_true_is_no_approval(self):
        for verdict in ({"ok": 1}, {"ok": "yes"}, None, {}):
            team = specialists("t", router=member(lambda r: "a", "r"), members={"a": member(right)}, reviewer=member(lambda r, v=verdict: v, "rev"), evidence="test-double")
            self.assertEqual(go(team, part(["pro-001"]))["results"][0]["submission"], {"abstain": "review_failed"})


@unittest.skipUnless(legacy.available(), "needs the JavaScript reference")
class SameAsBefore(unittest.TestCase):
    def test_the_configuration_of_members_has_the_digest_of_the_reference(self):
        router = legacy.one("evaluation/runner/members.mjs", "tableRouter", "t", {"b": "x", "a": "y"})
        self.assertEqual(table_router("t", {"b": "x", "a": "y"}).version, router["version"])
        given = {"id": "m", "gateway": {}, "max_output_tokens": 500, "timeout_ms": 1, "model_digest": ONES, "synthetic": True}
        self.assertEqual(model(right)[1].version, legacy.one("evaluation/runner/members.mjs", "gatewayModel", given)["version"])
        index = {"id": "i", "revision": ONES, "as_of": "x", "budget_tokens": 1, "config_digest": ONES, "synthetic": True}
        old = legacy.one("evaluation/runner/members.mjs", "retrieverIndex", index)
        self.assertEqual(retriever_index(**index, retriever=None, pack=None).version, old["version"])
