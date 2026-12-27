"""Shared parts of the runner tests. Every member here is a test double, says so, and is never evidence."""

from dataclasses import replace
from functools import lru_cache
from itertools import count

from dsi_eval.protocol.exec import node_path, run_trusted_repair
from dsi_eval.runner.arms import Member, Reply, local_model
from dsi_eval.runner.cli import BUDGET
from dsi_eval.runner.role_suite import CaseSet, main_suite, role_suite
from dsi_eval.runner.run import run_arm
from dsi_eval.runner.score import Sandbox, score_run

SET = main_suite()
KEY = {a["id"]: a for a in (*SET.answers, *role_suite().answers)}
ENV = {"test": True}
USAGE = {"tokens_in": 10, "tokens_out": 5, "cost_usd": 0}
ONES = "1" * 64
NODE = node_path() is not None


def clock(step=5):
    """A clock that moves by `step` milliseconds each time it is read."""
    ticks = count(step, step)
    return lambda: next(ticks)


def part(ids):
    """The registered cases with these ids."""
    at = [next(i for i, s in enumerate(SET.slots) if s["id"] == name) for name in ids]
    return CaseSet(*([rows[i] for i in at] for rows in (SET.slots, SET.tasks, SET.answers)))


def first(n):
    return CaseSet(SET.slots[:n], SET.tasks[:n], SET.answers[:n])


def go(arm, cases=SET, *, budget=None, environment=None, step=5, permitted=()):
    limits = {**BUDGET, **(budget or {})}
    return run_arm(arm, cases.tasks, budget=limits, environment=environment or ENV, monotonic=clock(step), slots=cases.slots, permitted_actions=permitted)


def right(task):
    """The correct submission, read from the answer key. A real arm can never do this."""
    answer = KEY[task["id"]]
    if answer["type"] == "repair":
        return {"files": answer["reference"]}
    expected = answer["expected"]
    return {"abstain": expected["abstain"]} if isinstance(expected.get("abstain"), str) else {"answer": expected}


def member(reply, name="double", version="1", usage=USAGE, **over):
    """A stand-in that answers with reply(task)."""
    return Member(**{"id": name, "version": version, "call": lambda task, _context: Reply(reply(task), usage), "logs_actions": True, "synthetic": True, **over})


def oracle(wrong=lambda task: None, **over):
    def reply(task):
        found = wrong(task)
        return right(task) if found is None else found

    return member(reply, **over)


def double(name, wrong=lambda task: None, version="1", **over):
    return local_model(name, oracle(wrong, version=version, **over), "test-double")


def wrong_for(test):
    return lambda task: {"answer": {"value": -1}} if test(task) else None


#: The suite's own reference patches are trusted, so the tests may run them without isolation.
TRUSTED = Sandbox("test-only-trusted-patches", run_trusted_repair, qualified=True)
FAKE = replace(TRUSTED, run=lambda spec, files: {"resolved": True, "regressed": False})
ACCEPTED = {"accepted": True, "minutes": 2, "regression_free": True, "intervened": False}
REVIEWS = {s["id"]: ACCEPTED for s in SET.slots}


def score(arm, *, sandbox=FAKE, reviews=REVIEWS, slots=None, **over):
    return score_run(go(arm, **over), slots=slots or SET.slots, tasks=SET.tasks, answers=SET.answers, reviews=reviews, sandbox=sandbox)


@lru_cache(maxsize=1)
def good():
    return score(double("good"))
