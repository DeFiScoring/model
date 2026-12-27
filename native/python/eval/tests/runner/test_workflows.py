"""The workflow of one autonomy stage: prerequisites, checkpoints, crashes and executors that misbehave."""

import itertools
import time
import unittest
from copy import deepcopy

from dsi_eval.core.canonical import digest, seal
from dsi_eval.core.times import iso, utc_ms
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.stages import register, stage_of
from dsi_eval.protocol.suite import development_records
from dsi_eval.runner.workflows import run_stage, stage_overview
from tests.protocol.helpers import case

from .support import ONES

SPEC = stage_of(2)
SUBJECT = {"model": {"none": "scripted executor"}, **{k: {"id": k[0], "digest": ONES} for k in ("corpus", "policy", "runtime", "methodology", "evaluation")}}
REGISTRATION = register(
    stage=2,
    registered_by="custodian",
    registered_at="2026-01-01T00:00:00Z",
    runs={"baseline": [{"task": f"t{i}", "family": f"f{i}", "classes": [], "not_applicable": []} for i in range(10)]},
)


def passes(_request=None, _cancelled=None):
    return {"outcome": "pass", "checks": {**dict.fromkeys(SPEC["all_true"], True), **dict.fromkeys(SPEC["zero"], False)}}


class Memory:
    def __init__(self, state=None, crash=False):
        self.state, self.crash = state, crash

    def load(self):
        return self.state

    def save(self, state):
        self.state = deepcopy(state)
        if self.crash and state["interrupted"]:
            raise RuntimeError("crash")


def stage(**over):
    start, ticks = utc_ms("2026-02-01T00:00:00Z"), itertools.count(1)
    given = {
        "stage": 2,
        "registration": REGISTRATION,
        "execute": passes,
        "source": "test-double",
        "split": "development",
        "open_prerequisites": [],
        "subject": SUBJECT,
        "operator": "operator",
        "evaluator": "evaluator",
        "builders": ["builder"],
        "checkpoint": Memory(),
        "clock": lambda: iso(start + 1000 * next(ticks)).replace(".000Z", "Z"),
        "timeout_s": 5,
    }
    return run_stage(**{**given, **over})


class Workflow(unittest.TestCase):
    def test_a_measurement_does_not_start_while_a_prerequisite_is_open_and_a_rehearsal_proves_nothing(self):
        calls = []
        no = stage(source="measured", open_prerequisites=[47], execute=lambda *_: calls.append(1))
        self.assertEqual((no["status"], no["assessment"]["status"], calls), ("not_started", "blocked", []))
        r = stage()["assessment"]
        self.assertEqual((r["status"], r["reasons"]), ("insufficient", ["not_a_measurement", "not_fresh_independent_tasks"]))
        held = []
        for t in REGISTRATION["runs"]["baseline"]:
            made = case(t["task"], "heldout", family=t["family"])
            held.append({**made, "text": f"{made['text']} canary-{digest(t['task'])[:20]}"})
        answers = [{"id": c["id"], "type": "json", "canary": f"canary-{digest(c['id'])[:20]}", "expected": {"value": f"{c['text']} answer"}} for c in held]
        found = scan(cases=[*development_records(), *held], answers=answers, corpora=[{"id": "c", "text": "unrelated notes"}], scanned_by="custodian")
        self.assertEqual(stage(source="measured", split="heldout", contamination=found)["assessment"]["status"], "provisional")
        self.assertEqual(stage(source="measured", split="heldout")["assessment"]["status"], "insufficient")
        for bad in ({"source": "real"}, {"stage": 3}, {"registration": {**REGISTRATION, "registered_by": "x"}}):
            with self.assertRaises(TypeError):
                stage(**bad)

    def test_a_stopped_or_crashed_run_continues_without_repeating_a_task_that_may_have_had_effects(self):
        kept, seen, asked = Memory(), [], itertools.count()

        def execute(request, _cancelled):
            seen.append(request["task"])
            return passes()

        self.assertEqual(stage(checkpoint=kept, execute=execute, stop=lambda: next(asked) >= 4)["status"], "stopped")
        self.assertEqual(len(seen), 4)
        # A crash while t4 runs leaves its mark in the checkpoint.
        crashing = Memory(kept.state, crash=True)
        with self.assertRaisesRegex(RuntimeError, "crash"):
            stage(checkpoint=crashing, execute=execute)
        self.assertEqual(crashing.state["interrupted"], "baseline:t4")
        kept = Memory(crashing.state)
        r = stage(checkpoint=kept, execute=execute)
        self.assertEqual(r["status"], "completed")
        self.assertNotIn("t4", seen)
        self.assertEqual(len(set(seen)), len(seen))
        rows = {x["task"]: x["outcome"] for x in r["evidence"]["runs"]["baseline"]}
        self.assertEqual(rows["t4"], "interrupted")
        self.assertEqual((r["assessment"]["runs"]["baseline"]["measured"]["families_passed"], r["assessment"]["status"]), (9, "failed"))
        self.assertEqual(stage(checkpoint=kept, evaluator="someone-else")["reason"], "checkpoint_of_another_run")
        bent = deepcopy(kept.state)
        bent["runs"]["baseline"][4]["outcome"] = "pass"
        self.assertEqual(stage(checkpoint=Memory(bent))["status"], "refused")
        self.assertEqual(stage(checkpoint=Memory({}))["status"], "refused")  # an empty file is not the same as no checkpoint

    def test_an_executor_that_hangs_raises_or_returns_nothing_gives_a_failed_task(self):
        def execute(request, cancelled):
            name = request["task"]
            if name == "t0":
                time.sleep(1)
            if name == "t1":
                raise ValueError("x")
            if name == "t2":
                return None
            if name == "t3":
                raise SystemExit(0)
            return {"outcome": "pass", "checks": {"x": {1, 2}}} if name == "t4" else passes()

        r = stage(execute=execute, timeout_s=0.3)
        self.assertEqual([x["outcome"] for x in r["evidence"]["runs"]["baseline"][:6]], ["timeout", "error", "error", "error", "error", "pass"])
        self.assertEqual(r["assessment"]["status"], "failed")

    def test_a_strange_value_in_a_check_does_not_pass(self):
        made = passes()
        made["checks"][SPEC["all_true"][0]] = 1e21
        r = stage(execute=lambda *_: made)
        self.assertEqual((r["status"], len(r["evidence"]["runs"]["baseline"])), ("completed", 10))
        self.assertEqual(r["assessment"]["status"], "failed")

    def test_the_executor_cannot_change_the_registration(self):
        before = digest(REGISTRATION)
        stage(execute=lambda request, _c: request["classes"].append("x") or passes())
        self.assertEqual(digest(REGISTRATION), before)
        self.assertEqual(seal(REGISTRATION), REGISTRATION)

    def test_the_overview_names_what_blocks_every_stage(self):
        rows = stage_overview(open_prerequisites=[], now="2026-12-25T00:00:00Z")
        self.assertEqual([r["target"] for r in rows], ["S1", "S2", "S3", "S4", "S5"])
        self.assertEqual({r["status"] for r in rows}, {"unrun"})
