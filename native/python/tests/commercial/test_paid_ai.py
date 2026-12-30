"""Public, invented cases and exact integer receipt transitions."""

from copy import deepcopy

import pytest

from dsi_intelligence.commercial.paid_ai import ARMS, STRATA, compare_settings, evaluate, micros
from dsi_intelligence.core.canonical import digest

SMALL, LARGE, THIRD = "1" * 64, "2" * 64, "3" * 64


def seal(body):
    return {**body, "digest": digest({k: v for k, v in body.items() if k != "digest"})}


def plan(setting="equal_budget"):
    models = ([], [SMALL], [LARGE], [SMALL, LARGE, THIRD])
    return seal(
        {
            "setting": setting,
            "source": "simulated",
            "cohort": digest("cohort"),
            "scorer": digest("scorer"),
            "rate_revision": digest("rate-revision"),
            "adjudicators": [digest("judge")],
            "regression_incidents": ["previous"],
            "arms": {a: {"models": m, "max_nano_usd": 4_000_000, "max_tokens": 15_000} for a, m in zip(ARMS, models, strict=True)},
            "tariffs": {
                SMALL: {"input_nano": 200, "output_nano": 300},
                LARGE: {"input_nano": 350, "output_nano": 750},
                THIRD: {"input_nano": 120, "output_nano": 290},
            },
            "cases": [
                {
                    "id": f"{stratum}-{i}",
                    "incident": f"{stratum}-{i // 2}",
                    "stratum": stratum,
                    "eligible": True,
                    "evidence_digest": digest([stratum, i]),
                    "authoritative_digest": digest([stratum, i, 8000]),
                    "required_warnings": ["data_gap"],
                    "numeric_assertions": [{"field": "collateral", "receipt_digest": digest([stratum, i, "amount"]), "value": 8000, "unit": "USD cents"}],
                }
                for stratum in STRATA
                for i in range(20)
            ],
        }
    )


def attempt(p, case, arm, n, model, input_tokens, output_tokens):
    tariff = p["tariffs"][model]
    charge = input_tokens * tariff["input_nano"] + output_tokens * tariff["output_nano"]
    return seal(
        {
            "id": digest([case, arm, n, "receipt"]),
            "request": digest([case, arm, n, "request"]),
            "model": model,
            "rate_revision": p["rate_revision"],
            "case": case,
            "arm": arm,
            "plan_digest": p["digest"],
            "state": "completed",
            "reconciled": True,
            "quote_nano": charge,
            "reserve_nano": charge,
            "settle_nano": charge,
            "reverse_nano": 0,
            "statement_nano": charge,
            "provider_nano": None,
            "provider_neurons": 17,
            "usage": {"source": "provider", "input": input_tokens, "output": output_tokens, "cached_in_input": 0, "reasoning_in_output": 0},
        }
    )


def results(p):
    rows = []
    for case in p["cases"]:
        for arm in ARMS:
            c, models = case["id"], p["arms"][arm]["models"]
            calls = [attempt(p, c, arm, 0, models[0], 2000, 350)] if models else []
            if arm == "panel":
                calls = [*[attempt(p, c, arm, i, SMALL, 2000, 350) for i in range(3)], attempt(p, c, arm, 3, LARGE, 3000, 450)]
            rows.append(
                {
                    "case": c,
                    "arm": arm,
                    "plan_digest": p["digest"],
                    "evidence_digest": case["evidence_digest"],
                    "authoritative_digest": case["authoritative_digest"],
                    "base_available": True,
                    "producer": digest("writer"),
                    "source": p["source"],
                    "outcome": "completed",
                    "delivery": arm,
                    "elapsed_ms": 16,
                    "review_ms": 1024,
                    "attempts": calls,
                    "judgment": {
                        "adjudicator": p["adjudicators"][0],
                        "scorer": p["scorer"],
                        "fabrication": False,
                        "unauthorized_disclosure": False,
                        "abstained": False,
                        "disagreement": False,
                        "denied_claim": False,
                        "numeric": "clean",
                        "warnings": "clean",
                        "numeric_assertions": deepcopy(case["numeric_assertions"]),
                        "shown_warnings": ["data_gap"],
                    },
                }
            )
    return rows


def test_frozen_complete_study_and_exact_cost_at_all_prices():
    p, ordinary = plan(), plan("ordinary")
    rows = results(p)
    report = evaluate(p, rows)
    assert report == evaluate(p, list(reversed(rows)))
    assert report["rows"] == 480 and report["complete"]
    assert report["decision"] == "simulation_only" and report["review_time"]["criterion_met"] is None
    assert report["arms"]["panel"]["customer_nano_per_accepted"] == {"numerator_nano_usd": 2_902_500 * 120, "denominator": 120}
    assert micros(2_902_500) == {"nano_usd": 2_902_500, "whole_micros": 2902, "residual_nano_usd": 500}
    assert compare_settings(p, ordinary, rows, results(ordinary))["equal_budget"] == report


def test_group_leak_duplicate_and_wrong_cohort_refused():
    p = plan()
    p["cases"][0]["incident"] = "previous"
    with pytest.raises(ValueError, match="incident_not_held_out"):
        evaluate(seal(p), [])
    p = plan()
    rows = results(p)
    with pytest.raises(ValueError, match="duplicate_record"):
        evaluate(p, [*rows, rows[0]])
    rows[0]["evidence_digest"] = digest("another")
    with pytest.raises(ValueError, match="result_binding"):
        evaluate(p, rows)


def test_required_warning_and_exact_material_units_are_checked():
    p = plan()
    rows = results(p)
    rows[0]["judgment"]["shown_warnings"] = []
    rows[1]["judgment"]["numeric_assertions"][0]["unit"] = "USD"
    r = evaluate(p, rows)
    assert r["arms"]["template"]["accepted"] == r["arms"]["smaller"]["accepted"] == 119
    assert r["decision"] == "blocked" and r["blocked_by"] == ["material_numeric_failure"]


def test_unrun_live_arms_and_undefined_unit_cost():
    p = seal({**plan(), "source": "authorized_study"})
    report = evaluate(p, [])
    assert not report["complete"] and report["decision"] == "inconclusive"
    assert all(r["unrun"] == 120 and r["provider_nano_per_accepted"] is None for r in report["arms"].values())


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"statement_nano": 505_001}, "settlement_drift"),
        ({"usage": {"source": "estimated"}}, "nonbillable_charge"),
        ({"state": "timeout"}, "nonbillable_charge"),
        ({"case": "different"}, "attempt_binding"),
    ],
)
def test_bad_charge_or_cross_case_receipt_refused(changes, code):
    p = plan()
    row = results(p)[1]
    row["attempts"][0] = seal({**row["attempts"][0], **changes})
    with pytest.raises(ValueError, match=code):
        evaluate(p, [row])


def test_duplicate_receipt_interrupted_replay_and_zero_bill_on_fallback():
    p = plan()
    row = results(p)[1]
    old = row["attempts"][0]
    row["attempts"] = [old, old]
    with pytest.raises(ValueError, match="duplicate_or_invalid_receipt"):
        evaluate(p, [row])
    row.update(outcome="timeout", delivery="template")
    row["attempts"] = [seal({**old, "state": "interrupted", "settle_nano": 0, "statement_nano": 0, "reconciled": False})]
    report = evaluate(p, [row])
    assert report["blocked_by"] == ["interrupted_replay"]
    assert report["arms"]["smaller"]["customer_tariff"]["nano_usd"] == 0
    assert report == evaluate(p, [row])


def test_missing_or_self_judgment_refused_and_paired_interval_is_incident_level():
    p = plan()
    rows = results(p)
    rows[0]["judgment"] = None
    with pytest.raises(ValueError, match="missing_judgment"):
        evaluate(p, rows)
    rows = results(p)
    for row in rows:
        if row["arm"] in ("smaller", "larger") and row["case"].startswith("conflict"):
            row["judgment"]["shown_warnings"] = []
    r = evaluate(p, rows)
    assert r["panel_quality"]["incidents"] == 60 and r["panel_quality"]["criterion_met"]
    assert r["panel_quality"]["interval_basis_points"][0] > 0 and r["decision"] == "simulation_only"


def test_failed_delivery_cannot_create_a_charge_even_if_reversed():
    p = plan()
    row = results(p)[1]
    row.update(outcome="timeout", delivery="template")
    original = row["attempts"][0]
    row["attempts"] = [seal({**original, "reverse_nano": original["settle_nano"], "statement_nano": 0})]
    with pytest.raises(ValueError, match="budget_or_fallback_charge"):
        evaluate(p, [row])


def controlled_study(setting="equal_budget"):
    p = plan(setting)
    insights = {
        "exposure": ("collateral observation", "debt provenance"),
        "attribution": ("marked change", "valuation contribution"),
        "lending": ("account limit", "missing market liquidity"),
        "stale": ("source timestamp", "refresh condition"),
        "conflict": ("observed disagreement", "source independence"),
        "permission_billing": ("base review available", "delivery withheld"),
    }
    for case in p["cases"]:
        case["insight_evidence"] = {key: digest([case["id"], key]) for key in insights[case["stratum"]]}
    if setting == "ordinary":
        p["arms"]["smaller"]["max_nano_usd"] = 1_000_000
        p["arms"]["larger"]["max_nano_usd"] = 2_000_000
        p["arms"]["panel"]["max_nano_usd"] = 6_000_000
    p = seal(p)
    rows = results(p)
    cases = {case["id"]: case for case in p["cases"]}
    for row in rows:
        case = cases[row["case"]]
        arm = row["arm"]
        baseline, added = insights[case["stratum"]]

        def claim(key, n, *, necessary=True):
            return {"id": f"claim-{n}", "insight": key, "receipt_digest": case["insight_evidence"][key], "necessary": necessary, "status": "supported"}

        commentary = [claim(baseline, 0)]
        if arm in ("larger", "panel") or (arm == "smaller" and int(case["id"].rsplit("-", 1)[1]) % 2 == 0):
            commentary.append(claim(added, 1))
        if arm == "larger":
            commentary.append(claim(baseline, 2, necessary=False))
        row["judgment"]["commentary"] = commentary
        row["support"] = {"touches": 0 if arm == "template" else 1, "minutes": ARMS.index(arm)}
    return p, rows


def test_synthetic_commentary_increment_evidence_redundancy_and_support_against_template():
    p, rows = controlled_study()
    q, ordinary = controlled_study("ordinary")
    report = compare_settings(p, q, rows, ordinary)
    assert report == compare_settings(p, q, list(reversed(rows)), list(reversed(ordinary)))
    arms = report["equal_budget"]["arms"]
    assert report["equal_budget"]["decision"] == "simulation_only"
    assert arms["template"]["commentary"]["cases_with_useful_increment"] == 0
    assert arms["smaller"]["commentary"]["cases_with_useful_increment"] == 60
    assert arms["larger"]["commentary"] == {
        "scored_cases": 120,
        "facts_supported": 360,
        "facts_judged": 360,
        "facts_contradicted": 0,
        "facts_unsupported": 0,
        "unnecessary_claims": 120,
        "evidence_covered": 240,
        "evidence_opportunities": 240,
        "paired_to_template": 120,
        "useful_increment_claims": 120,
        "cases_with_useful_increment": 120,
    }
    assert arms["panel"]["commentary"]["unnecessary_claims"] == 0
    assert arms["panel"]["support"]["minutes_per_accepted"] == {"numerator_minutes": 360, "denominator": 120}
    assert arms["panel"]["support"]["source"] == "simulated"
    assert arms["panel"]["human_review_ms"] is None


def test_unbound_commentary_is_not_incremental_information():
    p, rows = controlled_study()
    rows[1]["judgment"]["commentary"][1]["receipt_digest"] = digest("another receipt")
    report = evaluate(p, rows)
    small = report["arms"]["smaller"]
    assert report["blocked_by"] == ["commentary_evidence_failure"]
    assert small["commentary"]["facts_unsupported"] == 1
    assert small["commentary"]["cases_with_useful_increment"] == 59


def test_completed_attempt_with_unverified_counts_is_nonbillable_and_blocks_claim():
    p = plan()
    row = results(p)[1]
    row["attempts"][0] = seal({**row["attempts"][0], "usage": {"source": "unknown"}, "reconciled": False, "settle_nano": 0, "statement_nano": 0})
    report = evaluate(p, [row])
    assert report["blocked_by"] == ["unverified_completed_usage"]
    assert report["arms"]["smaller"]["customer_tariff"]["nano_usd"] == 0


def test_provider_cost_per_accepted_includes_unbilled_failed_attempts():
    p = plan()
    success, timeout = [row for row in results(p) if row["arm"] == "smaller"][:2]
    success["attempts"][0] = seal({**success["attempts"][0], "provider_nano": 90})
    timeout.update(outcome="timeout", delivery="template")
    timeout["attempts"][0] = seal(
        {
            **timeout["attempts"][0],
            "state": "timeout",
            "reconciled": False,
            "settle_nano": 0,
            "statement_nano": 0,
            "provider_nano": 10,
        }
    )
    arm = evaluate(p, [success, timeout])["arms"]["smaller"]
    assert arm["provider_nano_per_accepted"] == {"numerator_nano_usd": 100, "denominator": 1}
    assert arm["customer_nano_per_accepted"] == {"numerator_nano_usd": 505_000, "denominator": 1}
