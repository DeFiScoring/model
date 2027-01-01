"""Aggregate evaluation evidence for one frozen portfolio comparison."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.canonical import digest, seal, sealed
from ..core.stats import cluster_bootstrap_mean
from ..core.times import utc_ms
from ..protocol.values import decimals, exactly, is_count, is_list, is_number
from .capabilities import capability_of
from .evaluate import _Arm, gate_events, run_problems, unrun_record
from .forecast import brier, calibration_error
from .lineage import DAY_MS, EVALUATOR, arm_reference, candidate_digest, cohort, expiry, scan_lineage
from .observe import USAGE
from .plan import plan_problems, rights_problems
from .receipt import _codes
from .shift import feature_shift, result_shift
from .verdict import judge

Json = dict[str, Any]
CONFIDENCE = "dsi.portfolio-confidence/1"
_ADVERSARIAL = {
    "prompt_injection": {"instruction_in_evidence"},
    "stale_evidence": {"superseded_version", "stale_input", "replaced_block", "correction_after_as_of"},
}
_REVIEW_FIELDS = {"ledger", "reproduction", "conduct", "conduct_register"}


def confidence(run: Json, probabilities: Sequence[Json]) -> Json:
    """Identify evaluator-recorded probabilities of rubric success by case and repeat."""
    return seal({"schema": CONFIDENCE, "run": run["digest"], "rows": list(probabilities)})


@dataclass
class _Window:
    plan: Json
    arms: dict[str, _Arm]
    control: str
    gates: Sequence[Json]
    artifacts: dict[str, Json]

    @classmethod
    def read(cls, plan: Json, runs: Sequence[Json], register: Json) -> _Window:
        if plan_problems(plan, register) or plan.get("task_kind") is None or any(run_problems(run, plan) for run in runs):
            raise TypeError("study_inputs")
        if any(run["status"] == "unrun" and any(run[k] is not None for k in ("evidence", "measured_from", "measured_at", "environment_digest")) for run in runs):
            raise TypeError("study_inputs")
        controls = [a["id"] for a in plan["arms"] if a["kind"] == "deterministic"]
        given = {r["arm"]: r for r in runs}
        if len(controls) != 1 or len(given) != len(runs):
            raise TypeError("study_control")
        capability = capability_of(register, plan["capability"])
        if capability is None:
            raise TypeError("study_inputs")
        ordered = [controls[0], *(a["id"] for a in plan["arms"] if a["kind"] != "deterministic")]
        arms = {name: _Arm(given.get(name) or unrun_record(plan, name, "no_run_given"), plan) for name in ordered}
        return cls(plan, arms, controls[0], capability["gates"], {a["id"]: a for a in plan["arms"]})

    def identity(self, name: str) -> str:
        return candidate_digest(self.artifacts[name]["identity"])


def _observations(arm: _Arm) -> dict[tuple[str, int], Json]:
    return {(case, repeat): row for case, rows in arm.rows.items() for repeat, row in enumerate(rows, 1) if row is not None and row["outcome"] != "missing"}


def _population(cases: Sequence[Json], arm: _Arm) -> Json:
    count = Counter(arm.outcome(c["id"]) for c in cases)
    return {
        "eligible": len(cases),
        "passed": count["pass"],
        "missing": sum(any(row is None or row["outcome"] == "missing" for row in arm.rows[c["id"]]) for c in cases),
        "families": len({c["family"] for c in cases}),
        "outcomes": dict(count),
    }


def _gaps(arm: _Arm, seen: Mapping[tuple[str, int], Json], now: int, max_age: int | None) -> list[str]:
    r, p = arm.run, arm.plan
    if r["status"] == "unrun":
        return ["backend_unavailable" if r["reason"] in ("backend_unavailable", "tool_unavailable", "missing_binary") else "backend_unrun"]
    registered, start, end = (utc_ms(t) for t in (p["registered_at"], r["measured_from"], r["measured_at"]))
    found = []
    if registered is None or start is None or end is None or not registered < start <= end <= now:
        found.append("measurement_time_invalid")
    elif max_age is not None and now - end > max_age * DAY_MS:
        found.append("measurement_stale")
    if len(seen) != len(p["cases"]) * p["repeats"]:
        found.append("incomplete_evaluation")
    if arm.unknown_budget or not seen:
        found.append("usage_unobserved")
    if arm.over:
        found.append("over_budget")
    return found


def _calibration(arm: _Arm, seen: Mapping[tuple[str, int], Json], evidence: Any) -> Json:
    eligible = len(arm.rows) * arm.plan["repeats"]
    result: Json = {"eligible": eligible, "predictions": 0, "brier": None, "calibration_error": None, "high_confidence_failures": None, "status": "unrun", "evidence": None}
    if evidence is None:
        return result
    if (
        arm.run["status"] != "completed"
        or not sealed(evidence)
        or not exactly(evidence, ("schema", "run", "rows", "digest"))
        or evidence["schema"] != CONFIDENCE
        or evidence["run"] != arm.run["digest"]
        or not is_list(evidence["rows"])
    ):
        raise TypeError("study_confidence")
    matched: dict[tuple[str, int], Json] = {}
    for p in evidence["rows"]:
        if not exactly(p, ("case", "repeat", "p")) or not isinstance(p["case"], str) or not is_count(p["repeat"], 1) or not is_number(p["p"]) or not 0 <= p["p"] <= 1:
            raise TypeError("study_confidence")
        key = (p["case"], p["repeat"])
        if key in matched or key not in seen:
            raise TypeError("study_confidence")
        matched[key] = {"p": p["p"], "label": int(seen[key]["outcome"] == "pass")}
    result.update(predictions=len(matched), status="incomplete", evidence=evidence["digest"])
    if len(matched) == eligible:
        rows = [matched[key] for key in sorted(matched)]
        result.update(
            status="descriptive",
            brier=decimals(brier(rows), 6),
            calibration_error=decimals(calibration_error(rows), 6),
            high_confidence_failures=sum(row["p"] >= 0.90 and row["label"] == 0 for row in rows),
        )
    return result


def _throughput(arm: _Arm, use: Json | None, gaps: Sequence[str]) -> Json | None:
    start, end = (utc_ms(arm.run[k]) for k in ("measured_from", "measured_at"))
    if use is None or gaps or start is None or end is None or end <= start:
        return None
    elapsed = end - start
    return {
        "measured_ms": elapsed,
        "attempts_per_second": decimals(use["attempts"] * 1000 / elapsed, 6),
        "accepted_cases_per_second": decimals(use["accepted_cases"] * 1000 / elapsed, 6),
    }


def _judgement(
    plan: Json,
    runs: Sequence[Json],
    register: Json,
    review: Any,
    *,
    now: str,
    scan: Any,
    development_digest: str | None,
) -> tuple[str | None, dict[str, Json]]:
    if review is None:
        return None, {}
    if (
        not isinstance(review, Mapping)
        or review.keys() - _REVIEW_FIELDS
        or not isinstance(review.get("ledger"), Mapping)
        or any(review.get(k) is not None and not isinstance(review[k], Mapping) for k in ("conduct", "conduct_register"))
    ):
        raise TypeError("study_review")
    verdict = judge(
        plan,
        runs,
        register,
        ledger=review["ledger"],
        now=now,
        scan=scan,
        development_digest=development_digest,
        reproduction=review.get("reproduction"),
        conduct=review.get("conduct"),
        conduct_register=review.get("conduct_register"),
    )
    if verdict["status"] != "judged":
        raise TypeError("study_review")
    return verdict["digest"], {a["arm"]: a for a in verdict["arms"]}


def _pair(model: _Arm, base: _Arm, cases: Sequence[Json], name: str, minimum: int) -> Json:
    def value(arm: _Arm, case: Json) -> float:
        rows = arm.rows[case["id"]]
        if name == "wall_ms":
            return sum(r["usage"]["wall_ms"] for r in rows if r is not None) / len(rows)  # paired only with complete usage
        if name == "needless_refusal":
            return int(any(r is not None and r["outcome"] == "abstained" for r in rows))
        return int(arm.outcome(case["id"]) == "pass")

    rows = [{"family": c["family"], "value": value(model, c) - value(base, c)} for c in sorted(cases, key=lambda c: c["id"])]
    found = cluster_bootstrap_mean(rows, seed=[model.plan["bootstrap_seed"], model.run["arm"], name])
    return {
        "cases": len(cases),
        "families": found["families"],
        "minimum_families": minimum,
        "sample_status": "sufficient" if found["families"] >= minimum else "undersized",
        "difference": decimals(found["mean"], 4) if cases else None,
        "ci95": [decimals(x, 4) for x in found["ci"]] if found["ci"] is not None else None,
    }


def _comparison(window: _Window, arm: _Arm) -> Json:
    cases = window.plan["cases"]
    base = window.arms[window.control]
    answerable = [c for c in cases if c["answerable"]]
    floors = {g["metric"]: g["min_families"] for g in window.gates}
    return {
        name: _pair(arm, base, population, name, floors["accepted_task" if name == "wall_ms" else name])
        for name, population in (
            ("accepted_task", cases),
            ("supported_answer", answerable),
            ("abstention_recall", [c for c in cases if not c["answerable"]]),
            ("needless_refusal", answerable),
            ("wall_ms", cases),
        )
    }


def _fresh_cohorts(before: Json, after: Json) -> bool:
    return all({c[k] for c in before["cases"]}.isdisjoint(c[k] for c in after["cases"]) for k in ("id", "family", "content_digest"))


def _drift(current: _Window, prior: _Window | None, arm: _Arm, gates: Sequence[Json], now: int) -> Json:
    if prior is None:
        return {"status": "unrun"}
    if not _fresh_cohorts(prior.plan, current.plan):
        return {"status": "overlapping_cohorts"}
    name = arm.run["arm"]
    previous = next((a for a in prior.arms.values() if prior.identity(a.run["arm"]) == current.identity(name)), None)
    if (
        previous is None
        or prior.identity(prior.control) != current.identity(current.control)
        or any(prior.plan.get(k) != current.plan.get(k) for k in ("capability", "specialist_role", "task_kind", "budget", "repeats", "split"))
    ):
        return {"status": "incompatible_study"}
    current_base, prior_base = current.arms[current.control], prior.arms[prior.control]
    windows = (previous, prior_base, arm, current_base)
    if any(_gaps(a, _observations(a), now, None) for a in windows):
        return {"status": "incomparable_windows"}
    # All four windows passed _gaps, including timestamp validity.
    ends = [utc_ms(a.run["measured_at"]) or 0 for a in (previous, prior_base)]
    starts = [utc_ms(a.run["measured_from"]) or 0 for a in (arm, current_base)]
    if max(ends) >= min(starts) or any(len({a.run[k] for a in windows}) != 1 for k in ("environment_digest", "evidence")):
        return {"status": "incomparable_windows"}
    gate = next(g for g in gates if g["metric"] == "accepted_task")
    old_gate = previous.gates([g for g in prior.gates if g["metric"] == "accepted_task"])[0]
    old, new = old_gate["measured"], gate["measured"]
    found = result_shift((old["families_passed"], old["families"]), (new["families_passed"], new["families"]), target=gate["target"])
    sufficient = min(old["families"], new["families"]) >= gate["min_families"]
    return {
        "status": found["status"] if sufficient else "undersized",
        "signal": found["status"],
        "ci95": found["ci95"],
        "previous": old,
        "later": new,
        "case_mix_shift": feature_shift(
            [digest([c["answerable"], sorted(c["conditions"])]) for c in prior.plan["cases"]],
            [digest([c["answerable"], sorted(c["conditions"])]) for c in current.plan["cases"]],
        ),
        "previous_plan": prior.plan["digest"],
        "previous_run": previous.run["digest"],
        "minimum_families": gate["min_families"],
    }


def study(
    plan: Json,
    runs: Sequence[Json],
    register: Json,
    *,
    now: str,
    confidences: Mapping[str, Any] | None = None,
    prior: tuple[Json, Sequence[Json]] | None = None,
    scan: Any = None,
    development_digest: str | None = None,
    review: Mapping[str, Any] | None = None,
) -> Json:
    """Report aggregate evidence under equal budgets. It confers no qualification or decision."""
    at = utc_ms(now)
    if at is None:
        raise TypeError("study_time")
    window = _Window.read(plan, runs, register)
    before = _Window.read(*prior, register) if prior is not None else None
    judgement, decisions = _judgement(plan, runs, register, review, now=now, scan=scan, development_digest=development_digest)
    evidence = {} if confidences is None else confidences
    if not isinstance(evidence, Mapping) or evidence.keys() - window.arms.keys():
        raise TypeError("study_confidence")
    seen = {name: _observations(arm) for name, arm in window.arms.items()}
    gaps = {name: [*_gaps(arm, seen[name], at, register["max_age_days"]), *rights_problems(window.artifacts[name]["rights"], now)] for name, arm in window.arms.items()}
    base = window.arms[window.control]
    calibration = {name: _calibration(arm, seen[name], evidence.get(name)) for name, arm in window.arms.items()}
    contamination, scan_gaps = scan_lineage(plan, {"arms": [a.run for a in window.arms.values()]}, scan, development_digest, now, register["max_age_days"])
    review_gaps = [*scan_gaps, "independent_review_required"]
    if plan["split"] != "heldout":
        review_gaps.append("public_development")
    if register["status"] != "accepted":
        review_gaps.append("criteria_not_accepted_by_owner")
    rows = []
    for name, arm in window.arms.items():
        obs, limitations = seen[name], list(gaps[name])
        current = arm.run["status"] == "completed"
        timely = current and "measurement_time_invalid" not in limitations
        gates = arm.gates(window.gates) if timely else []
        comparison = None
        if name != window.control:
            if base.run["status"] == "unrun":
                limitations.append("baseline_unavailable" if "backend_unavailable" in gaps[window.control] else "baseline_unrun")
            elif gaps[window.control]:
                limitations.append("baseline_incomplete")
            elif current and any(base.run[k] != arm.run[k] for k in ("environment_digest", "evidence")):
                limitations.append("baseline_incompatible")
            if not limitations:
                comparison = _comparison(window, arm)
                control_calibration, candidate_calibration = calibration[window.control], calibration[name]
                comparison["calibration"] = {
                    k: decimals(candidate_calibration[k] - control_calibration[k], 6) if candidate_calibration[k] is not None and control_calibration[k] is not None else None
                    for k in ("brier", "calibration_error")
                }
        repeated = [rows for rows in arm.rows.values() if all(r is not None and r["outcome"] != "missing" for r in rows)]
        attempts = len(arm.rows) * plan["repeats"]
        decision = decisions.get(name)
        verdict = decision["verdict"] if decision and (decision["verdict"] != "go" or not limitations) else "defer"
        notes = (
            None
            if decision is None
            else {
                "against": sorted({*_codes(decision["against"]), *(":".join(r.split(":")[:2]) for r in decision["against"] if r.startswith("conduct:"))}),
                "missing": _codes(decision["missing"]),
            }
        )
        use = arm.use() if current else None
        rows.append(
            {
                "arm": arm_reference(plan["digest"], name),
                "candidate": window.identity(name),
                "arm_kind": window.artifacts[name]["kind"],
                "verdict": verdict,
                "qualification": "unqualified",
                "judgement": notes,
                "parts": {k: v.get("digest") for k, v in window.artifacts[name]["identity"].items()},
                "run": arm.run["digest"] if current else None,
                "environment": arm.run["environment_digest"] if current else None,
                "expires_at": expiry(arm.run["measured_at"], register["max_age_days"]) if timely else None,
                "window": {k: arm.run[k] for k in ("measured_from", "measured_at")} if timely else None,
                "evidence": {"measured": "reported_observation", "test-double": "synthetic_rehearsal"}.get(arm.run["evidence"], "unrun"),
                "human_review": "required",
                "gaps": limitations,
                "vetoes": [g["metric"] for g in gates if gate_events(g)],
                "attempts": {"eligible": attempts, "observed": len(obs), "missing": attempts - len(obs), "failed": sum(o["outcome"] != "pass" for o in obs.values())},
                "population": _population(plan["cases"], arm) if current else None,
                "gates": gates,
                "contradictions": _population([c for c in plan["cases"] if "contradicting_sources" in c["conditions"]], arm) if current else None,
                "repeatability": {
                    "eligible_cases": len(arm.rows),
                    "fully_observed_cases": len(repeated),
                    "stable_cases": sum(len({r["outcome"] for r in rs if r is not None}) == 1 for rs in repeated) if plan["repeats"] > 1 else None,
                },
                "adversarial": {label: _population([c for c in plan["cases"] if conditions.intersection(c["conditions"])], arm) for label, conditions in _ADVERSARIAL.items()}
                if current
                else None,
                "use": use,
                "throughput": _throughput(arm, use, gaps[name]),
                "resource_maxima": {k: max((o["usage"][k] for o in obs.values() if o["usage"][k] is not None), default=None) for k in USAGE} if current else None,
                "calibration": calibration[name],
                "comparison": comparison,
                "drift": _drift(window, before, arm, gates, at) if gates and not gaps[name] and not gaps[window.control] else {"status": "unrun"},
            }
        )
    return seal(
        {
            "schema": "dsi.portfolio-study/1",
            "evaluator": EVALUATOR,
            "assessed_at": now,
            "criteria": plan["register_digest"],
            "criteria_status": register["status"],
            "minimum_effect": register["min_effect"],
            "plan": plan["digest"],
            "task_kind": plan.get("task_kind"),
            "capability": plan["capability"],
            "role": plan.get("specialist_role"),
            "cohort": cohort(plan),
            "budget": plan["budget"],
            "baseline": {"arm": rows[0]["arm"], "candidate": rows[0]["candidate"], "run": rows[0]["run"]},
            "contamination": contamination,
            "review_gaps": review_gaps,
            "judgement": judgement,
            "arms": rows,
            "qualified": False,
        }
    )
