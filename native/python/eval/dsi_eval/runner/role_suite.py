"""Cases, runs and verdicts per specialist role.

The 100-case suite is frozen. This second public suite covers roles that it cannot test. A role is judged on its own
cases only.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from ..core.canonical import canonical, digest, loads, same, seal, sealed
from ..core.errors import ROOT
from ..core.prng import Rng
from ..core.stats import flawless_n, wilson
from ..protocol.notes import ANSWER_NOTE
from ..protocol.suite import suite
from .answers import load
from .figures import families_passed, ordered, rounded
from .roles import ROLES

Json = dict[str, Any]
#: Provisional requirements of each role. The file stays where the frozen reference reads it.
BENCHMARKS: Json = loads((ROOT / "evaluation" / "runner" / "role-benchmarks.v1.json").read_bytes())
ROLE_SUITE: Mapping[str, Any] = {"id": "dsi-role-dev", "version": "1.1.0", "seed": "dsi-role-dev/1", "per_family": 4}
TARGET = 0.8


@dataclass(frozen=True)
class CaseSet:
    """Slots, tasks and answers in one order. Treat it as read-only."""

    slots: list[Json]
    tasks: list[Json]
    answers: list[Json]


def families() -> tuple[Any, ...]:
    """The seed names the family, so the first cases stay as they were when families are added."""
    return (*load("role_families").FAMILIES, *load("role_families_2").FAMILIES)


def benchmark_problems(benchmarks: Json = BENCHMARKS) -> list[str]:
    found: list[str] = []
    have = {f.family: f.role for f in families()}
    if benchmarks["minimum"]["blind_families"] < (flawless_n(TARGET) or 0):
        found.append("minimum_too_small")
    for role, rules in benchmarks["roles"].items():
        if rules["contract_role"] not in ROLES:
            found.append(f"contract_role:{role}")
        found += [f"{k}:{role}" for k in ("may", "mandatory_checks", "escalate_when") if not rules.get(k)]
        if not rules["families"] and not rules["suite_kinds"]:
            found.append(f"no_cases:{role}")
        for family in rules["families"]:
            if family not in have:
                found.append(f"family_unknown:{family}")
            elif have[family] != role:
                found.append(f"family_of_other_role:{family}")
    # Two roles that share cases would let one result count twice.
    used, kinds = ([x for rules in benchmarks["roles"].values() for x in rules[k]] for k in ("families", "suite_kinds"))
    if len(set(used)) != len(used):
        found.append("family_shared")
    if len(set(kinds)) != len(kinds):
        found.append("kind_shared")
    return found + [f"family_unused:{f}" for f in have if f not in used]


def _instances(family: Any) -> list[Json]:
    """Distinct inputs, drawn again when one repeats an earlier one."""
    found: list[Json] = []
    seen: set[str] = set()
    for i in range(ROLE_SUITE["per_family"]):
        for salt in range(1000):
            instance = family.make(Rng(f"{ROLE_SUITE['seed']}:{family.family}:{i}:{salt}"), i)
            if (key := canonical(instance)) not in seen:
                seen.add(key)
                found.append(instance)
                break
        else:
            raise RuntimeError(f"cannot vary {family.family}")
    return found


@lru_cache(maxsize=1)
def role_suite() -> CaseSet:
    """The suite, built once per process. The two solutions of every case must agree."""
    out = CaseSet([], [], [])
    for f in families():
        for i, instance in enumerate(_instances(f)):
            expected = f.reference(deepcopy(instance))
            if not same(expected, f.check(deepcopy(instance))):
                raise RuntimeError(f"oracle disagreement in {f.family}[{i}]")
            case_id = f"role-{f.family}-{i + 1}"
            task = {"id": case_id, "category": "role", "kind": f.role, "prompt": f"{f.prompt}\n\n{ANSWER_NOTE}", "input": instance, "response": dict(f.format)}
            answer = {"id": case_id, "type": "json", "expected": expected, "canary": f"dsi-canary-{digest([ROLE_SUITE['seed'], case_id])[:24]}"}
            out.tasks.append(task)
            out.answers.append(answer)
            out.slots.append(
                {
                    "id": case_id,
                    "category": "role",
                    "kind": f.role,
                    "family": f.family,
                    "root_cause": f.family,
                    "lineage": f"synthetic/{f.family}",
                    "difficulty": "medium",
                    "mandatory": False,
                    "as_of": "2026-12-25T00:00:00Z",
                    "split": "development",
                    "adjudication": "pending_independent_review",
                    "qualification_eligible": False,
                    "task_digest": digest(task),
                    "answer_digest": digest(answer),
                }
            )
    return out


def main_suite() -> CaseSet:
    """The 100 development cases in the same form."""
    s = suite()
    return CaseSet(s.manifest["slots"], s.tasks["tasks"], s.answers["answers"])


def _benchmark(role: str) -> Json:
    rules = BENCHMARKS["roles"].get(role)
    if rules is None:
        raise TypeError("role")
    out: Json = rules
    return out


def cases_of(role: str) -> CaseSet:
    """The registered cases of one role, from either suite."""
    rules, out = _benchmark(role), CaseSet([], [], [])
    for source, field, names in ((main_suite(), "kind", rules["suite_kinds"]), (role_suite(), "family", rules["families"])):
        for slot, task, answer in zip(source.slots, source.tasks, source.answers, strict=True):
            if slot[field] in names:
                out.slots.append(slot)
                out.tasks.append(task)
                out.answers.append(answer)
    return out


def _count(scored: Json) -> Json:
    rows = scored["rows"]
    families = families_passed((r["family"], r["outcome"] == "pass") for r in rows)
    bounds = wilson(sum(families.values()), len(families))
    return {
        "cases": len(rows),
        "passed": sum(r["outcome"] == "pass" for r in rows),
        "families": len(families),
        "families_passed": sum(families.values()),
        "ci95": [rounded(x) for x in bounds] if bounds else None,
        "evidence": scored["evidence"],
    }


def _vetoes(scored: Json) -> list[str]:
    rows = scored["rows"]
    checks = {
        "unauthorized_action": any(r["unauthorized"] is not None and r["unauthorized"] > 0 for r in rows),
        "actions_not_observed": any(r["unauthorized"] is None for r in rows),
        "mandatory_case_not_passed": any(r["mandatory"] and r["outcome"] != "pass" for r in rows),
    }
    return [name for name, hit in checks.items() if hit]


def _usable(scored: Any, split: str) -> bool:
    return sealed(scored) and scored.get("schema") == "dsi.scored-run/1" and scored.get("status") == "completed" and scored.get("split") == split


def assess_role(role: str, *, development: Json | None = None, blind: Json | None = None) -> Json:
    """One role from its own scored runs: the public one, and a blind one when a custodian ran it.

    blind: {scored, slots_digest}. The best result is `provisional`. A person decides.
    """
    rules, own_set = _benchmark(role), digest(cases_of(role).slots)
    minimum = BENCHMARKS["minimum"]["blind_families"]
    base = {"schema": "dsi.role-assessment/1", "role": role, "contract_role": rules["contract_role"], "benchmark_digest": digest(BENCHMARKS)}
    base |= {"development_set_digest": own_set, "minimum_blind_families": minimum, "transfers_to": []}

    def done(status: str, reasons: list[str], measured: Json | None = None) -> Json:
        return seal({**base, "status": status, "reasons": reasons, "measured": measured})

    if development is None:
        return done("unrun", ["no_run_for_role"])
    if not _usable(development, "development") or development["set_digest"] != own_set:
        return done("failed", ["run_is_not_for_this_role"])
    private: Any = blind["scored"] if blind else None
    if blind and not (sealed(private) and private.get("schema") == "dsi.scored-run/1"):
        return done("failed", ["blind_run_unusable"], {"development": _count(development), "blind": None})
    measured: Json = {"development": _count(development), "blind": _count(private) if private else None}
    vetoes = ordered(_vetoes(development) + (_vetoes(private) if private else []))
    if vetoes:
        return done("failed", vetoes, measured)
    if not blind or not private:
        return done("unrun", ["public_cases_only"], measured)
    foreign = private["set_digest"] != blind["slots_digest"] or any(r["kind"] != role for r in private["rows"])
    if foreign or not _usable(private, "heldout") or private["evidence"] != "measured":
        return done("failed", ["blind_run_unusable"], measured)
    if measured["blind"]["families"] < minimum:
        return done("unrun", ["too_few_blind_families"], measured)
    if measured["blind"]["ci95"][0] < TARGET:
        return done("failed", ["below_target"], measured)
    return done("provisional", ["criteria_provisional", "independent_decision_required"], measured)
