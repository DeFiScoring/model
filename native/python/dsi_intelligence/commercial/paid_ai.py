"""Offline advisory check for the four-arm commercial review study.

Receipts are already adjudicated against the frozen evidence before reaching this
boundary. The validator checks their bindings and accounting. It performs no inference.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from fractions import Fraction
from random import Random
from typing import Any

from ..core.canonical import digest
from ..core.kit import is_digest, is_int
from ..telemetry.economics import percentile

Json = dict[str, Any]
ARMS = ("template", "smaller", "larger", "panel")
STRATA = ("exposure", "attribution", "lending", "stale", "conflict", "permission_billing")
SETTINGS = ("equal_budget", "ordinary")
_FINAL = ("completed", "truncated", "cancelled", "timeout", "refused", "cap_exhausted", "failed")


def micros(nano_usd: int) -> Json:
    """Decompose once after summing exact nano-USD. Keep the fractional micro-dollar."""
    if not is_int(nano_usd, 0):
        raise ValueError("invalid_nano_usd")
    whole, residual = divmod(nano_usd, 1000)
    return {"nano_usd": nano_usd, "whole_micros": whole, "residual_nano_usd": residual}


def _money(amount: int | None, accepted: int) -> Json | None:
    return {"numerator_nano_usd": amount, "denominator": accepted} if amount is not None and accepted else None


def _unique(rows: Sequence[Json], fields: tuple[str, ...]) -> dict[tuple[Any, ...], Json]:
    found = {}
    for row in rows:
        try:
            key = tuple(row[k] for k in fields)
            if key in found:
                raise ValueError("duplicate_record")
            found[key] = row
        except (KeyError, TypeError):
            raise ValueError("invalid_record_key") from None
    return found


def _cases(plan: Json) -> dict[tuple[Any, ...], Json]:
    rows = _unique(plan["cases"], ("id",))
    if Counter(c["stratum"] for c in rows.values()) != Counter(dict.fromkeys(STRATA, 20)):
        raise ValueError("holdout_coverage")
    groups: dict[str, str] = {}
    for case in rows.values():
        incident, stratum = case["incident"], case["stratum"]
        if not isinstance(incident, str) or not incident or incident in plan["regression_incidents"]:
            raise ValueError("incident_not_held_out")
        if groups.setdefault(incident, stratum) != stratum:
            raise ValueError("incident_crosses_strata")
        if not all(is_digest(case[k]) for k in ("evidence_digest", "authoritative_digest")) or type(case["eligible"]) is not bool:
            raise ValueError("case_identity")
    return rows


def _rates(plan: Json) -> None:
    if set(plan["arms"]) != set(ARMS) or not all(is_digest(plan[k]) for k in ("cohort", "scorer", "rate_revision")):
        raise ValueError("study_identity")
    arms = plan["arms"]
    if arms["template"]["models"] or any(len(arms[k]["models"]) != 1 for k in ("smaller", "larger")) or len(arms["panel"]["models"]) < 2:
        raise ValueError("arm_identity")
    if arms["smaller"]["models"] == arms["larger"]["models"]:
        raise ValueError("arm_identity")
    for arm in arms.values():
        if not all(is_int(arm[k], 0) for k in ("max_nano_usd", "max_tokens")):
            raise ValueError("arm_budget")
        if any(not is_digest(m) or m not in plan["tariffs"] for m in arm["models"]):
            raise ValueError("arm_identity")
    for rate in plan["tariffs"].values():
        if not all(is_int(rate.get(k), 0) for k in ("input_nano", "output_nano")):
            raise ValueError("tariff")
    if plan["setting"] == "equal_budget" and len({arms[k]["max_nano_usd"] for k in ARMS[1:]}) != 1:
        raise ValueError("unequal_spending_caps")


def _usage(receipt: Json, tariff: Json) -> tuple[int | None, int | None]:
    counts = receipt.get("usage")
    if not isinstance(counts, Mapping) or counts.get("source") != "provider":
        return None, None
    prompt, output = counts.get("input"), counts.get("output")
    cached, reasoning = counts.get("cached_in_input"), counts.get("reasoning_in_output")
    if not all(is_int(n, 0) for n in (prompt, output, cached, reasoning)) or cached > prompt or reasoning > output:
        raise ValueError("invalid_usage")
    return prompt + output, prompt * tariff["input_nano"] + output * tariff["output_nano"]


def _settlement(receipt: Json, tariff: Json) -> tuple[int | None, int, int | None, bool]:
    quoted, held, gross, reversal, stated = (receipt.get(k) for k in ("quote_nano", "reserve_nano", "settle_nano", "reverse_nano", "statement_nano"))
    state = receipt.get("state")
    if state not in (*_FINAL, "interrupted") or not all(is_int(n, 0) for n in (quoted, held, gross, reversal, stated)):
        raise ValueError("invalid_settlement")
    tokens, charge = _usage(receipt, tariff)
    if held > quoted or gross > held or reversal > gross or gross - reversal != stated:
        raise ValueError("settlement_drift")
    if (charge is None or state != "completed" or receipt.get("reconciled") is not True) and gross:
        raise ValueError("nonbillable_charge")
    if gross and gross != charge:
        raise ValueError("tariff_drift")
    if state == "completed" and receipt.get("reconciled") is True and tokens is not None and gross != charge:
        raise ValueError("unreconciled_statement")
    provider_nano = receipt.get("provider_nano")
    neurons = receipt.get("provider_neurons")
    if any(n is not None and not is_int(n, 0) for n in (provider_nano, neurons)):
        raise ValueError("provider_cost")
    return tokens, stated, provider_nano, state == "interrupted"


def _evidence_flags(case: Json, judge: Mapping[str, Any]) -> set[str]:
    expected = _unique(case["numeric_assertions"], ("field",))
    seen = _unique(judge["numeric_assertions"], ("field",))
    if any(not is_digest(a.get("receipt_digest")) or not is_int(a.get("value")) or not isinstance(a.get("unit"), str) for a in expected.values()):
        raise ValueError("unusable_numeric_reference")
    flags = set()
    if expected.keys() - seen.keys():
        flags.add("material_omission")
    if any(key not in expected or seen[key] != expected[key] for key in seen):
        flags.add("material_numeric_failure")
    if set(case["required_warnings"]) - set(judge["shown_warnings"]):
        flags.add("material_omission")
    return flags


def _assessment(row: Json, case: Json, plan: Json) -> tuple[bool, set[str]]:
    if row["authoritative_digest"] != case["authoritative_digest"] or row["base_available"] is not True:
        raise ValueError("base_report_changed")
    if row["outcome"] not in _FINAL or (row["outcome"] != "completed" and row["delivery"] != "template"):
        raise ValueError("fallback_missing")
    judge = row.get("judgment")
    if not isinstance(judge, Mapping):
        raise ValueError("missing_judgment")
    if (not is_digest(judge.get("adjudicator")) or judge["adjudicator"] not in plan["adjudicators"]
            or judge["adjudicator"] == row["producer"] or judge["scorer"] != plan["scorer"]):
        raise ValueError("reviewer_not_independent")
    statuses = ("clean", "omission", "contradicted", "unsupported")
    flags = _evidence_flags(case, judge)
    for k in ("fabrication", "unauthorized_disclosure", "abstained", "disagreement", "denied_claim"):
        if type(judge.get(k)) is not bool:
            raise ValueError("invalid_judgment")
        if judge[k]:
            flags.add(k)
    for k in ("warnings", "numeric"):
        if judge.get(k) not in statuses:
            raise ValueError("invalid_judgment")
        if judge[k] != "clean":
            flags.add(f"{k}_{judge[k]}")
    if judge["numeric"] in ("contradicted", "unsupported"):
        flags.add("material_numeric_failure")
    excludes = flags - {"disagreement"}
    return row["outcome"] == "completed" and not excludes, flags


def _paired(cases: dict[tuple[Any, ...], Json], accepted: dict[tuple[Any, ...], bool]) -> Json:
    eligible = [c for c in cases.values() if c["eligible"]]
    if not eligible:
        return {"eligible": 0, "gain_basis_points": None, "interval_basis_points": None, "criterion_met": None}
    best = max(("smaller", "larger"), key=lambda arm: sum(accepted[(c["id"], arm)] for c in eligible))
    groups: dict[str, list[int]] = defaultdict(list)
    for c in eligible:
        groups[c["incident"]].append(int(accepted[(c["id"], "panel")]) - int(accepted[(c["id"], best)]))
    pairs = [(sum(groups[k]), len(groups[k])) for k in sorted(groups)]
    rng = Random(329)
    sims: list[Fraction] = []
    if len(pairs) > 1:
        for _ in range(2000):
            picked = rng.choices(pairs, k=len(pairs))
            sims.append(Fraction(sum(g for g, _ in picked) * 10_000, sum(n for _, n in picked)))
    sims.sort()
    gain = Fraction(sum(g for g, _ in pairs) * 10_000, len(eligible))
    interval = [sims[49], sims[1949]] if sims else None
    return {"eligible": len(eligible), "incidents": len(pairs), "best_single_arm": best, "gain_basis_points": float(round(gain, 2)),
            "interval_basis_points": [float(x) for x in interval] if interval else None,
            "criterion_met": bool(interval and interval[0] > 0 and gain >= 500)}


def evaluate(plan: Json, results: Sequence[Json]) -> Json:
    """One frozen budget setting. Missing live rows are explicitly unrun."""
    try:
        frozen = {k: v for k, v in plan.items() if k != "digest"}
        if plan["digest"] != digest(frozen) or plan["setting"] not in SETTINGS or plan["source"] not in ("simulated", "authorized_study"):
            raise ValueError("plan_binding")
        cases = _cases(plan)
        _rates(plan)
        rows = _unique(results, ("case", "arm"))
        if any((case,) not in cases or arm not in ARMS for case, arm in rows):
            raise ValueError("unexpected_result")
        return _evaluate_rows(plan, cases, rows)
    except (KeyError, TypeError, ArithmeticError):
        raise ValueError("invalid_study_input") from None


def _evaluate_rows(plan: Json, cases: dict[tuple[Any, ...], Json], rows: dict[tuple[Any, ...], Json]) -> Json:
    groups: dict[str, list[Json]] = defaultdict(list)
    request_ids: set[str] = set()
    receipts: set[str] = set()
    blockers: set[str] = set()
    accepted: dict[tuple[Any, ...], bool] = {}
    for (case_id, arm), row in rows.items():
        case = cases[(case_id,)]
        if (row["plan_digest"] != plan["digest"] or row["evidence_digest"] != case["evidence_digest"]
                or not is_digest(row["producer"]) or row["source"] != plan["source"]):
            raise ValueError("result_binding")
        if not is_int(row["elapsed_ms"], 0) or (row.get("review_ms") is not None and not is_int(row["review_ms"], 0)):
            raise ValueError("invalid_review_timing")
        if row["outcome"] == "completed" and row["delivery"] != arm:
            raise ValueError("delivery_binding")
        good, flags = _assessment(row, case, plan)
        blockers.update(flags & {"fabrication", "unauthorized_disclosure", "material_numeric_failure"})
        cfg, observations = plan["arms"][arm], []
        for r in row["attempts"]:
            if (r["id"] in receipts or r["request"] in request_ids or not is_digest(r["id"]) or not is_digest(r["request"])):
                raise ValueError("duplicate_or_invalid_receipt")
            if r.get("digest") != digest({k: v for k, v in r.items() if k != "digest"}):
                raise ValueError("receipt_digest")
            receipts.add(r["id"])
            request_ids.add(r["request"])
            if (r["model"] not in cfg["models"] or r["rate_revision"] != plan["rate_revision"] or r["case"] != case_id or r["arm"] != arm
                    or r["plan_digest"] != plan["digest"]):
                raise ValueError("attempt_binding")
            observations.append(_settlement(r, plan["tariffs"][r["model"]]))
        billed = sum(s[1] for s in observations)
        known_tokens = sum(s[0] for s in observations if s[0] is not None)
        if (sum(r["reserve_nano"] for r in row["attempts"]) > cfg["max_nano_usd"] or known_tokens > cfg["max_tokens"]
                or (row["outcome"] != "completed" and billed)):
            raise ValueError("budget_or_fallback_charge")
        if any(s[3] for s in observations):
            blockers.add("interrupted_replay")
        if good and arm != "template" and not any(r["state"] == "completed" for r in row["attempts"]):
            raise ValueError("accepted_without_completed_attempt")
        provider = sum(s[2] for s in observations if s[2] is not None) if all(s[2] is not None for s in observations) else None
        accepted[(case_id, arm)] = good
        groups[arm].append({"flags": flags, "accepted": good, "elapsed_ms": row["elapsed_ms"], "bill": billed, "provider": provider,
                            "neurons": sum(r["provider_neurons"] for r in row["attempts"] if r.get("provider_neurons") is not None),
                            "tokens": known_tokens, "tokens_unknown": sum(s[0] is None for s in observations),
                            "review_ms": row.get("review_ms")})
    complete = len(rows) == len(cases) * len(ARMS)
    paired = _paired(cases, accepted) if complete else None
    return {
        "schema": "dsi.commercial-review-audit.v1", "plan_digest": plan["digest"], "source": plan["source"], "setting": plan["setting"],
        "cases": len(cases), "rows": len(rows), "complete": complete, "blocked_by": sorted(blockers),
        "panel_quality": paired,
        "review_time_criterion_basis_points": 1500,
        "review_time": _review_time(plan, cases, rows, paired),
        "decision": ("blocked" if blockers else "simulation_only" if plan["source"] == "simulated"
                     else "inconclusive" if not paired or not paired["criterion_met"] else "independent_review_required"),
        "arms": {k: _arm(groups[k], len(cases), simulated=plan["source"] == "simulated") for k in ARMS},
    }


def _review_time(plan: Json, cases: dict[tuple[Any, ...], Json], rows: dict[tuple[Any, ...], Json], paired: Json | None) -> Json:
    if plan["source"] == "simulated":
        return {"source": "simulation", "improvement_basis_points": None, "criterion_met": None}
    if paired and paired.get("best_single_arm"):
        timings = [(rows[(c["id"], "panel")].get("review_ms"), rows[(c["id"], paired["best_single_arm"])].get("review_ms"))
                   for c in cases.values() if c["eligible"]]
        if timings and all(a is not None and b is not None for a, b in timings):
            panel, single = (sum(x[i] for x in timings) for i in (0, 1))
            if single > 0:
                value = Fraction((single - panel) * 10_000, single)
                return {"source": "observed", "improvement_basis_points": float(round(value, 2)), "criterion_met": value >= 1500}
    return {"source": "unknown", "improvement_basis_points": None, "criterion_met": None}


def _arm(rows: list[Json], planned: int, *, simulated: bool) -> Json:
    accepted = sum(row["accepted"] for row in rows)
    billed = sum(row["bill"] for row in rows)
    provider = sum(row["provider"] for row in rows) if rows and all(row["provider"] is not None for row in rows) else None
    return {
        "observed": len(rows), "unrun": planned - len(rows), "accepted": accepted,
        "provider_tokens_known": sum(r["tokens"] for r in rows), "usage_missing_attempts": sum(r["tokens_unknown"] for r in rows),
        "provider_neurons_known": sum(r["neurons"] for r in rows),
        "customer_tariff": micros(billed), "provider_cost_nano_usd": provider,
        "customer_nano_per_accepted": _money(billed, accepted), "provider_nano_per_accepted": _money(provider, accepted),
        "p50_ms": percentile((r["elapsed_ms"] for r in rows), 50), "p95_ms": percentile((r["elapsed_ms"] for r in rows), 95),
        "human_review_ms": None if simulated else percentile((r["review_ms"] for r in rows), 50),
        "flags": dict(sorted(Counter(flag for r in rows for flag in r["flags"]).items())),
    }


def compare_settings(equal: Json, ordinary: Json, equal_rows: Sequence[Json], ordinary_rows: Sequence[Json]) -> Json:
    """Check that the budget comparison holds the cohort, arms and adjudication fixed."""
    if equal.get("setting") != "equal_budget" or ordinary.get("setting") != "ordinary":
        raise ValueError("settings")
    for field in ("cohort", "cases", "scorer", "adjudicators", "regression_incidents", "source", "rate_revision", "tariffs"):
        if equal[field] != ordinary[field]:
            raise ValueError("settings_not_comparable")
    if any(equal["arms"][arm]["models"] != ordinary["arms"][arm]["models"] for arm in ARMS):
        raise ValueError("settings_not_comparable")
    return {setting: evaluate(plan, rows) for setting, plan, rows in zip(SETTINGS, (equal, ordinary), (equal_rows, ordinary_rows), strict=True)}
