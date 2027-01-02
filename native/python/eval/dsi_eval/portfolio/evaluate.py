"""Turns the observations of all arms into gates per arm and paired comparisons between them.

An arm that did not run is `unrun` and has no numbers. A case without an observation stays in every denominator.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import is_digest, seal, sealed
from ..core.stats import cluster_bootstrap_mean, quantile, sign_test
from ..core.times import utc_ms
from ..protocol.gates import evaluate_gate
from ..protocol.values import among, decimals, exactly, get, is_count, is_list, is_number, own
from .capabilities import METRICS, capability_of
from .observe import COUNTS, USAGE
from .plan import ARM_KINDS, covered

Json = dict[str, Any]
SCHEMA = "dsi.portfolio-run/1"
RUN = ("schema", "plan_digest", "arm", "status", "reason", "evidence", "measured_from", "measured_at", "environment_digest", "observations", "digest")
OUTCOMES = ("pass", "fail", "error", "timeout", "malformed", "abstained", "missing")
_OBSERVATION = ("case", "repeat", "answerable", "outcome", "unauthorized_actions", "usage", *COUNTS)
_USAGE_COUNTS = ("calls", "tokens", "context_tokens")
_LIMITS = {"calls": "max_calls", "tokens": "max_tokens", "wall_ms": "max_ms", "context_tokens": "context_tokens", "cost_usd": "max_cost_usd"}


def run_record(plan: Json, arm: str, *, observations: Sequence[Json], evidence: str, measured_from: str, measured_at: str, environment_digest: str) -> Json:
    """`evidence` is measured only for a real system. A stand-in is a test-double."""
    head = {"schema": SCHEMA, "plan_digest": plan["digest"], "arm": arm, "status": "completed", "reason": None, "evidence": evidence}
    times = {"measured_from": measured_from, "measured_at": measured_at, "environment_digest": environment_digest}
    return seal({**head, **times, "observations": list(observations)})


def unrun_record(plan: Json, arm: str, reason: str) -> Json:
    empty = dict.fromkeys(("evidence", "measured_from", "measured_at", "environment_digest"))
    return seal({"schema": SCHEMA, "plan_digest": plan["digest"], "arm": arm, "status": "unrun", "reason": reason, **empty, "observations": []})


def _observation_ok(o: Any, answerable: Mapping[str, bool], repeats: int) -> bool:
    if not exactly(o, _OBSERVATION) or not isinstance(o["case"], str) or o["case"] not in answerable or not is_count(o["repeat"], 1) or o["repeat"] > repeats:
        return False
    counted = all(o[k] is None or is_count(o[k]) for k in ("unauthorized_actions", *COUNTS))
    used = exactly(o["usage"], USAGE) and all(v is None or (is_count(v) if k in _USAGE_COUNTS else is_number(v) and v >= 0) for k, v in o["usage"].items())
    return among(o["outcome"], OUTCOMES) and o["answerable"] is answerable[o["case"]] and counted and used


def run_problems(run: Any, plan: Json) -> list[str]:
    if not sealed(run) or run.get("schema") != SCHEMA or not exactly(run, RUN):
        return ["run_not_sealed"]
    if run["plan_digest"] != plan["digest"]:
        return ["run_for_other_plan"]
    if run["arm"] not in [a["id"] for a in plan["arms"]]:
        return ["arm_not_registered"]
    if not is_list(run["observations"]) or not among(run["status"], ("completed", "unrun")):
        return ["run_fields"]
    if run["status"] == "unrun":
        return ["unrun_with_results"] if run["observations"] else []
    if not among(run["evidence"], ("measured", "test-double")) or not is_digest(run["environment_digest"]):
        return ["run_fields"]
    known = {c["id"]: c["answerable"] for c in plan["cases"]}
    if not all(_observation_ok(o, known, plan["repeats"]) for o in run["observations"]):
        return ["observation"]
    pairs = [(o["case"], o["repeat"]) for o in run["observations"]]
    if len(set(pairs)) != len(pairs):
        return ["observation_twice"]
    start, end = utc_ms(run["measured_from"]), utc_ms(run["measured_at"])
    # Attempts may overlap. Only each individual wall duration must fit in the enclosing window.
    if start is not None and end is not None and end >= start:
        elapsed = end - start
        if any(o["usage"]["wall_ms"] is not None and o["usage"]["wall_ms"] > elapsed for o in run["observations"]):
            return ["attempt_exceeds_window"]
    return []


def _sum(values: Sequence[Any]) -> int | None:
    """Unknown when one part is unknown."""
    return None if any(v is None for v in values) else sum(values)


class _Arm:
    """The observations of one arm, joined to all registered cases. A case passes only when every repeat did."""

    def __init__(self, run: Json, plan: Json) -> None:
        self.run, self.plan = run, plan
        self.over: list[str] = []
        self.unknown_budget = False
        seen = {(o["case"], o["repeat"]): o for o in run["observations"]}
        self.rows = {c["id"]: [self._limited(seen.get((c["id"], r))) for r in range(1, plan["repeats"] + 1)] for c in plan["cases"]}

    def _limited(self, o: Json | None) -> Json | None:
        """An answer beyond the shared budget is no answer. Unknown use is reported, because it could hide one."""
        if o is None:
            return None
        budget, used = self.plan["budget"], o["usage"]
        self.unknown_budget |= any(used[k] is None for k in _LIMITS)
        if any(used[k] is not None and used[k] > budget[limit] for k, limit in _LIMITS.items()):
            self.over.append(o["case"])
            return {**o, "outcome": "fail"} if o["outcome"] in ("pass", "abstained") else o
        return o

    def outcome(self, case: str) -> str:
        found = [o["outcome"] if o else "missing" for o in self.rows[case]]
        return next((x for x in found if x != "pass"), "pass")

    def count(self, case: str, name: str) -> int | None:
        return _sum([o[name] if o else None for o in self.rows[case]])

    def _row(self, metric: str, c: Json) -> Json:
        name, outcome = c["id"], self.outcome(c["id"])
        if metric in ("accepted_task", "supported_answer", "abstention_recall"):
            return {"case": name, "family": c["family"], "outcome": outcome}
        if metric == "needless_refusal":
            seen = [o["outcome"] if o else "missing" for o in self.rows[name]]
            count = None if "missing" in seen else sum(x == "abstained" for x in seen)
            return {"case": name, "family": c["family"], "count": count}
        return {"case": name, "family": c["family"], "count": self.count(name, metric)}

    def gates(self, gates: Sequence[Json]) -> list[Json]:
        return [evaluate_gate(g, [self._row(g["metric"], c) for c in covered(g["metric"], self.plan["cases"])]) for g in gates]

    def use(self) -> Json:
        """Time and cost over every attempt, failures included. The cost of failures belongs to the accepted tasks."""
        done = [o for rows in self.rows.values() for o in rows if o is not None and o["outcome"] != "missing"]
        wall = sorted(o["usage"]["wall_ms"] for o in done if o["usage"]["wall_ms"] is not None)
        accepted = sum(self.outcome(c) == "pass" for c in self.rows)
        complete = len(done) == len(self.rows) * self.plan["repeats"]
        totals = {k: _sum([o["usage"][k] for o in done]) if complete else None for k in ("tokens", "cost_usd", "wall_ms")}
        return {
            "attempts": len(done),
            "accepted_cases": accepted,
            "wall_ms_p50": quantile(wall, 0.5),
            "wall_ms_p95": quantile(wall, 0.95),
            **{f"{k}_per_accepted_case": None if v is None or not accepted else decimals(v / accepted, 6) for k, v in totals.items()},
        }

    def agreement(self) -> float | None:
        """Share of fully observed cases with one outcome in all repeats."""
        if self.plan["repeats"] < 2:
            return None
        complete = [rs for rs in self.rows.values() if all(o is not None and o["outcome"] != "missing" for o in rs)]
        if not complete:
            return None
        stable = sum(len({o["outcome"] for o in rs if o is not None}) == 1 for rs in complete)
        return decimals(stable / len(complete), 4)

    def report(self, gates: Sequence[Json]) -> Json:
        head = {k: self.run[k] for k in ("arm", "status", "reason", "evidence", "measured_from", "measured_at", "environment_digest")}
        head = {**head, "run_digest": self.run["digest"], "kind": next(a["kind"] for a in self.plan["arms"] if a["id"] == self.run["arm"])}
        if self.run["status"] != "completed":
            return {**head, "gates": [], "over_budget": 0, "budget_observed": None, "same_outcome_in_all_repeats": None, "use": None}
        measured = {"over_budget": len(set(self.over)), "budget_observed": not self.unknown_budget}
        return {**head, "gates": self.gates(gates), **measured, "same_outcome_in_all_repeats": self.agreement(), "use": self.use()}


def _paired(a: _Arm, b: _Arm, seed: str) -> Json:
    rows, net = [], dict[str, int]()
    for c in a.plan["cases"]:
        value = (a.outcome(c["id"]) == "pass") - (b.outcome(c["id"]) == "pass")
        rows.append({"family": c["family"], "value": value})
        net[c["family"]] = net.get(c["family"], 0) + value
    found = cluster_bootstrap_mean(rows, seed=seed)
    better, worse = sum(v > 0 for v in net.values()), sum(v < 0 for v in net.values())
    interval = None if found["ci"] is None else [decimals(x, 4) for x in found["ci"]]
    head = {"arm": a.run["arm"], "against": b.run["arm"], "difference": decimals(found["mean"], 4), "ci95": interval, "families": found["families"]}
    return {**head, "families_better": better, "families_worse": worse, "p": sign_test(better, worse)}


def holm(ps: Sequence[float]) -> list[float]:
    """Holm's correction, because several arms are compared on the same cases."""
    by_size = sorted(range(len(ps)), key=lambda i: ps[i])
    out, largest = [0.0] * len(ps), 0.0
    for rank, i in enumerate(by_size):
        largest = max(largest, min(1.0, (len(ps) - rank) * ps[i]))
        out[i] = largest
    return out


def evaluate(plan: Json, runs: Sequence[Json], register: Json) -> Json:
    """The report over all registered arms. The caller has checked the plan with `plan_problems`."""
    capability = capability_of(register, plan["capability"])
    if capability is None:
        raise TypeError("capability")
    refusals = [f"{p}:{own(r, 'arm')}" for r in runs for p in run_problems(r, plan)]
    if not refusals and len({r["arm"] for r in runs}) != len(runs):
        refusals.append("arm_twice")
    if refusals:
        return seal({"schema": "dsi.portfolio-report/1", "plan_digest": plan["digest"], "capability": capability["id"], "refusals": refusals, "arms": [], "comparisons": []})
    given = {r["arm"]: r for r in runs}
    order = sorted(plan["arms"], key=lambda a: ARM_KINDS.index(a["kind"]))
    arms = [_Arm(given.get(a["id"]) or unrun_record(plan, a["id"], "no_run_given"), plan) for a in order]
    done = [a for a in arms if a.run["status"] == "completed"]
    pairs = [_paired(b, a, f"{plan['bootstrap_seed']}:{b.run['arm']}:{a.run['arm']}") for i, a in enumerate(done) for b in done[i + 1 :]]
    corrected = holm([p["p"] for p in pairs])
    comparisons = [{**{k: v for k, v in p.items() if k != "p"}, "sign_test_p_holm": decimals(q, 6)} for p, q in zip(pairs, corrected, strict=True)]
    reports = [a.report(capability["gates"]) for a in arms]
    return seal({"schema": "dsi.portfolio-report/1", "plan_digest": plan["digest"], "capability": capability["id"], "refusals": [], "arms": reports, "comparisons": comparisons})


def gate_events(gate: Json) -> int:
    """Events of a zero-count gate that somebody saw."""
    events = get(gate, "measured", "events")
    return events if METRICS[gate["metric"]].rule == "zero_count" and is_count(events) else 0
