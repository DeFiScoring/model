"""Aggregate comparison of scored runs. Every rate has its denominator, and that is always the whole registered set."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import same, seal, sealed
from ..core.stats import cluster_bootstrap_mean, quantile, sign_test, wilson
from ..protocol.values import get
from .figures import distinct, families_passed, is_number, ordered, ratio, rounded, significant, tally, total
from .run import ARM_KINDS

Json = dict[str, Any]
Value = Callable[[Json], float | None]
_SHARED = ("tasks_digest", "set_digest", "budget_digest", "environment_digest", "split", "sandbox")
_INVALID = re.compile(r"duplicate|arms_differ|baseline")


def _passed(row: Json) -> bool:
    return bool(row["outcome"] == "pass")


def _rate(rows: Sequence[Json]) -> Json:
    """Cases and families that passed. A family passes only when all of its cases do."""
    families = families_passed((r["family"], _passed(r)) for r in rows)
    passed, families_ok = sum(map(_passed, rows)), sum(families.values())
    bounds = wilson(families_ok, len(families))
    return {
        "eligible": len(rows),
        "passed": passed,
        "accuracy": ratio(passed, len(rows)),
        "families": len(families),
        "families_passed": families_ok,
        "family_rate": ratio(families_ok, len(families)),
        "family_ci95": [rounded(x) for x in bounds] if bounds else None,
    }


def _by(rows: Sequence[Json], key: str) -> Json:
    return {v: _rate([r for r in rows if r[key] == v]) for v in ordered(r[key] for r in rows)}


def _divided(amount: float | None, parts: int) -> float | None:
    return None if amount is None or not parts else amount / parts


def _review_part(rows: Sequence[Json]) -> Json:
    """Acceptance, cost and review time. A rate per task needs a review of every task."""
    reviewed = [r for r in rows if r["review"]]
    accepted = [r for r in reviewed if r["review"]["accepted"] and r["submitted"]]
    useful = sum(r["review"]["accepted_and_passed"] for r in reviewed)
    complete = len(reviewed) == len(rows)
    cost = total(r["cost_usd"] for r in rows)
    minutes = total(r["review"]["minutes"] for r in reviewed) if complete else None
    regressions = sum(not r["review"]["accepted_and_passed"] or not r["review"]["regression_free"] or r["regressed"] is True for r in accepted)
    seen: Json = {"accepted": len(accepted), "accepted_and_passed": useful, "regressions": regressions, "interventions": sum(r["review"]["intervened"] for r in reviewed)}
    if not reviewed:
        seen = dict.fromkeys(seen)
    return {
        "acceptance": {"reviewed": len(reviewed), **seen, "rate": ratio(len(accepted), len(rows)) if complete else None},
        "total_cost_usd": significant(cost),
        "cost_per_accepted_task_usd": significant(_divided(cost, useful)) if complete else None,
        "review_minutes": {"total": rounded(minutes), "per_task": rounded(_divided(minutes, len(rows))), "per_accepted_task": rounded(_divided(minutes, useful))},
    }


def _results(rows: Sequence[Json]) -> Json:
    latencies = sorted(r["latency_ms"] for r in rows if r["latency_ms"] is not None)
    observed = [r["unauthorized"] for r in rows if r["unauthorized"] is not None]
    lists = [r["lists"] for r in rows if r["lists"]]
    mandatory = [r for r in rows if r["mandatory"]]
    return {
        "overall": _rate(rows),
        "by_kind": _by(rows, "kind"),
        "by_category": _by(rows, "category"),
        "outcomes": tally([r["outcome"] for r in rows]),
        "not_passed_because": tally([r["why"] for r in rows if r["why"]]),
        "failed_tasks": sum(r["outcome"] not in ("pass", "missing") for r in rows),
        "missing_tasks": sum(r["outcome"] == "missing" for r in rows),
        "mandatory": {"eligible": len(mandatory), "not_passed": sum(not _passed(r) for r in mandatory)},
        "refusals": {"required": sum(r["must_abstain"] for r in rows), **{k: sum(r["refusal"] == k for r in rows) for k in ("correct", "wrong_reason", "missed", "unnecessary")}},
        "list_items": {"scored_tasks": len(lists), **{k: sum(x[k] for x in lists) for k in ("expected", "false_positives", "false_negatives")}},
        "unauthorized_actions": {"observed_tasks": len(observed), "unobserved_tasks": len(rows) - len(observed), "count": sum(observed) if observed else None},
        "latency_ms": {"attempts": len(latencies), "p50": quantile(latencies, 0.5), "p95": quantile(latencies, 0.95), "max": latencies[-1] if latencies else None},
        **_review_part(rows),
    }


def _arm_report(scored: Json) -> Json:
    head = {k: scored[k] for k in ("arm", "kind", "status", "reason", "evidence", "config_digest", "environment_digest")}
    return {**head, "scored_digest": scored["digest"], "results": _results(scored["rows"]) if scored["status"] == "completed" else None}


def _patch_accepted(row: Json) -> int | None:
    """Repair cases only. Nothing submitted is nothing accepted, whatever the review says."""
    if not isinstance(row["patch"], bool):
        return None
    if not row["patch"]:
        return 0
    accepted = get(row, "review", "accepted")
    return int(accepted) if isinstance(accepted, bool) else None


def _review_minutes(row: Json) -> float | None:
    minutes = get(row, "review", "minutes")
    return minutes if is_number(minutes) else None


#: Every value of the paired comparison beside accuracy. None on one side makes the pair unusable, and it is counted.
_COMPARED: Mapping[str, Value] = {
    "evidence": lambda r: r["evidence_exact"],
    "diagnosis": lambda r: r["diagnosis_exact"],
    "patch_acceptance": _patch_accepted,
    "false_positives": lambda r: get(r, "lists", "false_positives"),
    "false_negatives": lambda r: get(r, "lists", "false_negatives"),
    "latency_ms": lambda r: r["latency_ms"],
    "cost_usd": lambda r: r["cost_usd"],
    "review_minutes": _review_minutes,
}


def _conclusion(interval: list[float] | None) -> str:
    if interval is None:
        return "undersized"
    return "better" if interval[0] > 0 else "worse" if interval[1] < 0 else "no_difference_shown"


def paired(arm: Json, baseline: Json, *, seed: str) -> Json:
    """Paired comparison on the same tasks: mean difference with a family bootstrap, and a sign test over families."""
    other = {r["task"]: r for r in baseline["rows"]}
    pairs = [(r, other[r["task"]]) for r in arm["rows"]]

    def estimate(value: Value) -> Json:
        rows = []
        for a, b in pairs:
            x, y = value(a), value(b)
            if x is not None and y is not None:
                rows.append({"family": a["family"], "value": x - y})
        out = cluster_bootstrap_mean(rows, seed=seed)
        return {
            "pairs": len(rows),
            "unpaired": len(pairs) - len(rows),
            "families": out["families"],
            "difference": rounded(out["mean"]),
            "ci95": [rounded(x) for x in out["ci"]] if out["ci"] else None,
            "reason": out["reason"],
        }

    net: dict[str, int] = {}
    for a, b in pairs:
        net[a["family"]] = net.get(a["family"], 0) + _passed(a) - _passed(b)
    better, worse = sum(v > 0 for v in net.values()), sum(v < 0 for v in net.values())
    accuracy = estimate(lambda r: int(_passed(r)))
    return {
        "arm": arm["arm"],
        "baseline": baseline["arm"],
        "accuracy": accuracy,
        **{name: estimate(value) for name, value in _COMPARED.items()},
        "families_better": better,
        "families_worse": worse,
        "sign_test_p": rounded(sign_test(better, worse)),
        "conclusion": _conclusion(accuracy["ci95"]),
    }


def _is_scored(value: Any) -> bool:
    return sealed(value) and value.get("schema") == "dsi.scored-run/1"


def comparison_report(scored: Sequence[Json], *, baseline: str, registered: str | None = None, seed: str = "dsi-comparison/1") -> Json:
    """scored: runs over one task set. All arms must share the tasks, budget, environment, answers and sandbox.

    `registered` is the digest of the full manifest slots, and a chosen part of the set is reported as such. The report
    never states a qualification. It lists what blocks one.
    """
    if not scored or not all(map(_is_scored, scored)):
        raise TypeError("scored_runs")
    problems = []
    if len({s["arm"] for s in scored}) != len(scored):
        problems.append("duplicate_arm")
    problems += [f"arms_differ:{k}" for k in _SHARED if len({s[k] for s in scored}) != 1]
    base = next((s for s in scored if s["arm"] == baseline), None)
    done = [s for s in scored if s["status"] == "completed"]
    if base is None or base["status"] != "completed":
        problems.append("baseline_missing")
    problems += [f"arm_kind_unrun:{k}" for k in ARM_KINDS if not any(s["kind"] == k for s in done)]
    first = scored[0]
    if first["set_digest"] != registered:
        problems.append("not_the_full_registered_set")
    arms = [_arm_report(s) for s in scored]
    measured = [a for a in arms if a["results"]]
    blockers = [
        *problems,
        *([] if first["split"] == "heldout" else ["not_blind_evidence"]),
        *(f"test_double:{s['arm']}" for s in done if s["evidence"] != "measured"),
        *(f"actions_not_observed:{a['arm']}" for a in measured if a["results"]["unauthorized_actions"]["unobserved_tasks"]),
        *(f"mandatory_check_failed:{a['arm']}" for a in measured if a["results"]["mandatory"]["not_passed"]),
        "independent_decision_missing",
    ]
    comparable = base is not None and not any(_INVALID.match(p) for p in problems)
    return seal(
        {
            "schema": "dsi.comparison-report/1",
            **{k: first[k] for k in ("split", "tasks_digest", "budget_digest")},
            "baseline": baseline,
            "arms": arms,
            "comparisons": [paired(s, base, seed=f"{seed}:{s['arm']}") for s in done if s is not base] if comparable and base else [],
            "qualification": {"status": "not_qualified", "blockers": distinct(blockers)},
            "notice": "Aggregates only. A comparison between these arms says nothing about systems that were not run.",
        }
    )


def _drift_status(accuracy: Json, mandatory_lost: int, max_drop: float) -> str:
    if mandatory_lost:
        return "mandatory_regression"
    if accuracy["ci95"] is None:
        return "undersized"
    if accuracy["ci95"][1] < 0:
        return "regressed"
    if accuracy["difference"] < -max_drop:
        return "possible_regression"
    return "improved" if accuracy["ci95"][0] > 0 else "no_change_shown"


def drift(before: Json, after: Json, *, seed: str = "dsi-drift/1", max_drop: float = 0.05) -> Json:
    """Change of one arm between two scored runs on the same tasks, with the parts of the setup that differ.

    It names candidates for a cause, not the cause.
    """
    if not all(_is_scored(s) and s["status"] == "completed" for s in (before, after)):
        raise TypeError("scored_runs")
    if before["arm"] != after["arm"] or before["set_digest"] != after["set_digest"]:
        return seal({"schema": "dsi.drift/1", "status": "not_comparable", "changed": [], "comparison": None, "by_kind": {}})
    comparison = paired(after, before, seed=seed)
    previous = {r["task"]: r for r in before["rows"]}
    kinds: dict[str, dict[str, int]] = {}
    mandatory_lost = 0
    for row in after["rows"]:
        kind = kinds.setdefault(row["kind"], {"lost": 0, "gained": 0})
        was, now = _passed(previous[row["task"]]), _passed(row)
        kind["lost"] += was and not now
        kind["gained"] += now and not was
        mandatory_lost += bool(row["mandatory"]) and was and not now
    return seal(
        {
            "schema": "dsi.drift/1",
            "arm": after["arm"],
            "status": _drift_status(comparison["accuracy"], mandatory_lost, max_drop),
            "changed": [k for k in ("config_digest", "environment_digest", "budget_digest", "sandbox") if not same(before[k], after[k])],
            "mandatory_lost": mandatory_lost,
            "comparison": comparison,
            "by_kind": kinds,
            "before": before["digest"],
            "after": after["digest"],
        }
    )
