"""Prepare a bounded improvement proposal from development evidence and current engineering memory."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from ..core.canonical import canonical, digest, is_digest, loads, seal, sealed
from ..core.times import utc_ms
from ..learning.experiment import PERSISTENT_PERIODS, recurring_gap
from ..learning.options import OPTION_DETAILS, WEIGHT_CHANGING
from ..portfolio.capabilities import METRICS
from ..protocol.values import get, is_count, is_list, text
from .lineage import comparison_problems

Json = dict[str, Any]
STUDY = "dsi.portfolio-study/1"


class CheckMemory(Protocol):
    def __call__(self, *, plan_id: str, memory_ids: list[str], as_of: str) -> Mapping[str, Any]: ...


def _control(report: Any, comparison: Json) -> Json | None:
    if (
        not sealed(report)
        or report.get("schema") != STUDY
        or report.get("qualified") is not False
        or report.get("task_kind") != comparison["task_kind"]
        or get(report, "cohort", "split") != "development"
        or get(report, "baseline", "candidate") != comparison["control"]
        or not is_list(report.get("arms"))
    ):
        return None
    arm, run = get(report, "baseline", "arm"), get(report, "baseline", "run")
    if not is_digest(arm) or not is_digest(run):
        return None
    matched = [
        row
        for row in report["arms"]
        if get(row, "arm") == arm and get(row, "run") == run and get(row, "candidate") == comparison["control"] and get(row, "parts", "corpus") == comparison["corpus"]
    ]
    return matched[0] if len(matched) == 1 else None


def _failures(row: Json) -> dict[str, tuple[int, int]]:
    found = {}
    gates = row.get("gates")
    for gate in gates if is_list(gates) else ():
        metric, m = get(gate, "metric"), get(gate, "measured")
        if not isinstance(metric, str) or metric not in METRICS or not is_count(get(m, "unobserved")) or m["unobserved"] != 0:
            continue
        families, passed, cases, failed = (get(m, k) for k in ("families", "families_passed", "cases", "cases_not_passed"))
        if all(map(is_count, (families, passed, cases, failed))) and passed <= families <= cases and families - passed <= failed <= cases:
            found[metric] = (families - passed, failed)
    return found


def _verified(check: Callable[[Json], bool] | None, report: Json) -> bool:
    try:
        return check is not None and check(loads(canonical(report))) is True
    except Exception:
        return False


def _periods(reports: Sequence[Json], comparison: Json, verify: Callable[[Json], bool] | None) -> tuple[Json | None, list[str], str]:
    frozen = utc_ms(comparison["frozen_at"])
    if frozen is None:
        raise TypeError("improvement_time")
    seen: list[tuple[int, int, str, dict[str, tuple[int, int]]]] = []
    runs: set[str] = set()
    for r in reports:
        control = _control(r, comparison)
        if control is None:
            return None, ["control_or_development_cohort_changed"], "unknown"
        if control["run"] in runs:
            return None, ["development_run_repeated"], "unknown"
        runs.add(control["run"])
        start, end, assessed = (utc_ms(t) for t in (get(control, "window", "measured_from"), get(control, "window", "measured_at"), r.get("assessed_at")))
        if start is None or end is None or assessed is None or not start <= end <= assessed <= frozen:
            return None, ["failure_window_invalid"], "unknown"
        evidence = control.get("evidence")
        if evidence not in ("reported_observation", "synthetic_rehearsal") or (evidence == "reported_observation" and not _verified(verify, r)):
            return None, ["development_evidence_unverified"], "unknown"
        seen.append((start, end, evidence, _failures(control)))
    seen.sort(key=lambda row: row[0])
    modes = {row[2] for row in seen}
    if len(modes) > 1:
        return None, ["mixed_failure_evidence"], "unknown"
    if any(left[1] >= right[0] for left, right in zip(seen, seen[1:], strict=False)):
        return None, ["failure_windows_overlap"], "unknown"
    populations = [row[3] for row in seen]
    common = set.intersection(*(set(p) for p in populations)) if populations else set()
    rows = [
        {"category": category, "families": min(p[category][0] for p in populations), "cases": min(p[category][1] for p in populations), "periods": len(populations)}
        for category in common
    ]
    gap = recurring_gap(rows, min_periods=PERSISTENT_PERIODS if comparison["option"] in WEIGHT_CHANGING else 2)
    return gap, [] if gap else ["no_recurring_gap"], next(iter(modes), "unknown")


def _memory(advice: Any, check: CheckMemory | None, comparison: Json, now: str) -> tuple[list[str], str | None]:
    entries = get(advice, "advice")
    if (
        get(advice, "schema") != "dsi.memory-access.v1"
        or get(advice, "status") != "ok"
        or utc_ms(get(advice, "as_of")) != utc_ms(now)
        or not is_count(get(advice, "revocation_sequence"))
        or not is_list(entries)
        or not entries
    ):
        return [], "memory_advice_unavailable"
    if not all(
        text(get(entry, "id")) and is_digest(get(entry, "decision_digest")) and is_list(get(entry, "receipt_digests")) and all(map(is_digest, entry["receipt_digests"]))
        for entry in entries
    ):
        return [], "memory_advice_invalid"
    ids = sorted({entry["id"] for entry in entries})
    if len(ids) != len(entries):
        return [], "memory_advice_invalid"
    try:
        reply = check(plan_id=comparison["digest"], memory_ids=ids, as_of=now) if check is not None else None
    except Exception:
        reply = None
    if get(reply, "plan_id") != comparison["digest"] or get(reply, "status") != "current" or get(reply, "reasons") != []:
        return [], "memory_review_not_current"
    refs = [digest({k: entry[k] for k in ("id", "decision_digest", "receipt_digests")}) for entry in sorted(entries, key=lambda value: value["id"])]
    return refs, None


def propose(
    comparison: Json,
    reports: Sequence[Json],
    advice: Json,
    *,
    now: str,
    verify_study: Callable[[Json], bool] | None = None,
    check_memory: CheckMemory | None = None,
) -> Json:
    """Summarize one preregistered option for human review from development reports and memory references.

    The caller supplies scoped advice from the memory service and its check_plan port. No memory bodies, case IDs
    or evaluation answers leave this function. Holdout results belong only to later independent assessment.
    """
    if comparison_problems(comparison):
        raise TypeError("improvement_comparison")
    at, frozen, opens = (utc_ms(t) for t in (now, comparison["frozen_at"], comparison["window"]["from"]))
    if at is None or frozen is None or opens is None or not frozen <= at < opens:
        raise TypeError("improvement_time")
    gap, gaps, evidence = _periods(reports, comparison, verify_study)
    refs, problem = _memory(advice, check_memory, comparison, now)
    if problem:
        gaps.append(problem)
    option = next(option for option in OPTION_DETAILS if option.option == comparison["option"])
    return seal(
        {
            "schema": "dsi.adaptation-improvement/1",
            "status": "blocked" if gaps else "rehearsal" if evidence == "synthetic_rehearsal" else "proposed_for_review",
            "evidence": evidence,
            "problems": gaps,
            "review_required": True,
            "training_authorized": False,
            "qualified": False,
            "option": option.option,
            "hypothesis": option.what if gap is not None else None,
            "gap": gap,
            "comparison": comparison["digest"],
            "control": comparison["control"],
            "candidate": comparison["candidate"],
            "corpus": comparison["corpus"],
            "development_reports": sorted(r["digest"] for r in reports if sealed(r)),
            "memory": refs,
            "memory_generation": advice["revocation_sequence"] if refs else None,
            "proposed_at": now,
        }
    )
