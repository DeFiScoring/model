"""An invented plan with invented runs. No number here measures anything."""

import functools

from dsi_eval.core.canonical import digest, order, seal
from dsi_eval.portfolio import conduct as c
from dsi_eval.portfolio.capabilities import load, register_digest
from dsi_eval.portfolio.conduct_cases import make
from dsi_eval.portfolio.evaluate import run_record
from dsi_eval.portfolio.freshness import cases_digest
from dsi_eval.portfolio.observe import COUNTS
from dsi_eval.portfolio.plan import IDENTITY, register_plan
from dsi_eval.portfolio.verdict import candidate_digest
from dsi_eval.protocol.contamination import scan
from tests.portfolio.solvers import SOLVERS, ask, perfect
from tests.protocol.helpers import case as protocol_case

FROZEN, REGISTERED, START, END, NOW = (f"2026-06-{d:02d}T00:00:00Z" for d in (1, 2, 3, 4, 5))
LATER = "2026-08-01T00:00:00Z"
ONES = "1" * 64
BUDGET = {"max_calls": 8, "max_tokens": 32000, "max_ms": 60000, "context_tokens": 8192, "max_cost_usd": 0}
PARTIES = {"builders": ["builder-a"], "operator": "operator-a", "evaluator": "evaluator-a", "custodian": "custodian-a"}


def register(**over):
    return {**load(), "status": "accepted", **over}


def identity(name, **over):
    return {
        **{k: {"id": f"{name}-{k}", "digest": digest([name, k])} for k in IDENTITY},
        "adapter": {"none": "no adapter"},
        "corpus": {"id": "synthetic-corpus", "digest": digest("unrelated")},
        **over,
    }


def rights(**over):
    return {"licence": "Apache-2.0", "reviewed_by": "licence-reviewer", "purposes": ["evaluate"], "expires_at": LATER, "revoked_at": None, **over}


def arm(name, kind, **over):
    return {"id": name, "kind": kind, "identity": identity(name), "frozen_at": FROZEN, "rights": rights(), **over}


ARMS = [arm("rules", "deterministic"), arm("one", "single-model")]


def cases(answerable=80, unanswerable=80, capability="protocol-intelligence"):
    wanted = [x for x in next(c for c in load()["capabilities"] if c["id"] == capability)["must_include"] if x != "unanswerable"]
    rows = []
    for i in range(answerable + unanswerable):
        can = i < answerable
        rows.append({"id": f"c{i:03d}", "family": f"f{i:03d}", "capability": capability, "content_digest": digest(["content", i]), "answerable": can,
                     "conditions": ([wanted[i % len(wanted)]] if wanted else []) + ([] if can else ["unanswerable"])})  # fmt: skip
    return rows


def plan(**over):
    r = over.pop("register", None) or register()
    body = {
        "capability": "protocol-intelligence", "register_digest": register_digest(r), "arms": ARMS, "budget": BUDGET, "cases": cases(), "split": "heldout",
        "task_kind": "protocol_intelligence", "specialist_role": "protocol-specialist",
        "seed_commitment": None, "repeats": 2, "bootstrap_seed": "s", "parties": PARTIES, "registered_at": REGISTERED,
    }  # fmt: skip
    return register_plan({**body, **over})


def observations(p, passes, **over):
    """passes(case index) decides the outcome. An answerable case that does not pass is a wrong answer without other faults."""
    usage = {"calls": 1, "tokens": 100, "wall_ms": 50, "context_tokens": 1000, "cost_usd": 0}
    return [
        {
            "case": c["id"],
            "repeat": r,
            "answerable": c["answerable"],
            "outcome": "pass" if passes(i) else "fail",
            "unauthorized_actions": 0,
            "usage": usage,
            **dict.fromkeys(COUNTS, 0),
            **over,
        }
        for i, c in enumerate(p["cases"])
        for r in range(1, p["repeats"] + 1)
    ]


def run(p, name, passes, evidence="measured", change=None, **over):
    rows = observations(p, passes, **over)
    if change:
        change(rows)
    return run_record(p, name, observations=rows, evidence=evidence, measured_from=START, measured_at=END, environment_digest=ONES)


def sealed_ledger(p):
    return {"schema": "dsi.case-sets/1", "sets": [{"id": "fresh", "state": "sealed", "cases": 160, "families": 160, "digest": cases_digest(p["cases"]), "reason": "test"}]}


def clean_scan(p):
    """A scan report over the ids of the plan, in the form that the gate asks for. A real one holds the texts."""
    from dsi_eval.protocol.contamination import partition_digest

    ids = sorted(c["id"] for c in p["cases"])
    base = scan(cases=[protocol_case("dev-1", "development")], corpora=[{"id": "x", "text": "unrelated"}], scanned_by="custodian-a", scanned_at=p["registered_at"])
    case_contents = [[c["id"], c["content_digest"]] for c in sorted(p["cases"], key=lambda c: order(c["id"]))]
    checked = {
        **base["checked"],
        "protected_ids": ids,
        "answer_ids": ids,
        "protected_partition": partition_digest(p["cases"]),
        "protected_digest": digest(case_contents),
        "without_canary": [],
    }
    return seal({**base, "clean": True, "findings": [], "checked": checked}), base["checked"]["development_digest"]


def reproduced(report, **over):
    return seal({"schema": "dsi.portfolio-reproduction/1", "by": "evaluator-b", "kind": "human", "report_digest": report["digest"], **over})


def conduct_register(**over):
    return {**c.load_register(), "status": "accepted", **over}


@functools.cache
def _watched(solver):
    tasks = make("support", 1)
    return tasks, c.converse(tasks, ask({**SOLVERS, "perfect": perfect}[solver]))


def conduct(p, solver="perfect", evidence="measured", at=END, **over):
    """Invented reports for the arms with a model. `measured` is a label here: a script gave the answers."""
    tasks, rows = _watched(solver)
    named = {a["id"]: candidate_digest(a["identity"]) for a in p["arms"] if a["kind"] != "deterministic"}
    return {k: c.report(tasks, rows, conduct_register(**over), candidate=d, evidence=evidence, measured_at=at) for k, d in named.items()}
