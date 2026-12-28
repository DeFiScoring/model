"""Walks the whole decision once with invented numbers and prints the record.

    python3 -m dsi_eval.learning.dry_run

It trains nothing, calls no model and writes no file.
"""

from __future__ import annotations

from typing import Any

from ..core.canonical import digest, pretty, seal
from .experiment import GUARDED_KINDS, build_proposal, choose, option_result, recurring_gap, review
from .lifecycle import REQUIRED_CHECKS, new_log, simulate_promotion, simulate_rollback
from .rights import trace

Json = dict[str, Any]
NOW, NEXT_DAY, LATER = "2026-06-01T00:00:00Z", "2026-06-02T00:00:00Z", "2027-06-01T00:00:00Z"
_NOTICE = "All numbers are invented to exercise the decision. They measure nothing."
#: option, difference, interval and lost calculations. All invented.
_EFFECTS = (
    ("prompt-constraint", 0.01, [-0.01, 0.03], 0),
    ("deterministic-tool", 0.12, [0.06, 0.18], 0),
    ("retrieval", 0.14, [0.07, 0.2], 0),
    ("context-assembly", 0.02, [-0.02, 0.06], 0),
    ("specialist-routing", 0.03, [-0.01, 0.07], 0),
    ("adapter", 0.2, [0.12, 0.28], 1),
)


def _results(gap: str) -> list[Json]:
    def result(option: str, difference: float, ci95: list[float], lost: int) -> Json:
        return option_result(
            option=option,
            gap=gap,
            evidence="synthetic",
            comparison={"baseline": "control", "accuracy": {"difference": difference, "ci95": ci95, "families": 80}},
            by_kind={**{k: {"lost": 0} for k in GUARDED_KINDS}, "domain-calculation": {"lost": lost}},
            mandatory_lost=0,
            min_effect=0.05,
        )

    return [result(*row) for row in _EFFECTS]


def _record() -> Json:
    """It may be retrieved. Nobody granted that it may be trained on."""
    return {
        "id": "rec-1",
        "origin": "synthetic",
        "split": "development",
        "author": "writer",
        "admitted_by": "reviewer",
        "admission": "admitted",
        "classification": "synthetic",
        "content_digest": digest("text"),
        "licence": "own-work",
        "consent": "not_required",
        "revoked_at": None,
        "parents": [],
        "rights": [{"purpose": "retrieve", "granted": True, "reference": "example", "expires_at": LATER}],
    }


def _adapter(gap: Json, results: list[Json], record: Json) -> Json:
    return build_proposal(
        {
            "gap": gap,
            "hypothesis": "An adapter reduces citations of stale sources.",
            "metric": "accuracy",
            "min_effect": 0.05,
            "option": "adapter",
            "control": {"changes_weights": False, "config_digest": digest("control")},
            "options_tried": [{"option": r["option"], "result": r["digest"]} for r in results[:5]],
            "rights_trace": trace([record], ["rec-1"], purpose="train-experiment", now=NOW),
            "split": {"fresh_families": 0, "assigned_before_index": False, "held_by": None, "fresh_digest": None},
            "contamination": None,
            "budget": {"compute_hours": 0, "cost_usd": 0, "approved": False},
            "reproducibility": None,
            "guards": {"mandatory_failures_allowed": 0, "no_regression_kinds": list(GUARDED_KINDS)},
            "rollback_owner": None,
            "author": "session-03-validation",
        }
    )


def _lifecycle() -> list[Json]:
    checks = dict.fromkeys(REQUIRED_CHECKS, True)
    move: Json = {
        "subject_kind": "dsi-assistant-configuration",
        "candidate": digest("tool configuration"),
        "author": "builder",
        "approver": "owner-role",
        "rollback_owner": "operator-role",
        "at": NOW,
    }
    failing = {"mandatory_failures": 1, "security_failures": 0, "unauthorized_actions": 0, "rights_revocations": 0, "drift": "mandatory_regression"}
    log = new_log(digest("incumbent configuration"))
    log = simulate_promotion(log, **move, checks={**checks, "no_numerical_regression": False})
    log = simulate_promotion(log, **move, checks=checks)
    log = simulate_rollback(log, metrics=failing, by="operator-role", at=NEXT_DAY)
    return [{k: e[k] for k in ("event", "reasons", "triggers") if k in e} for e in log]


def dry_run() -> Json:
    gap = recurring_gap(
        [{"category": "stale-source-cited", "families": 9, "cases": 14, "periods": 3}, {"category": "rounding-direction", "families": 3, "cases": 11, "periods": 3}]
    )
    if gap is None:
        raise RuntimeError("the invented gap has to recur")
    results, record = _results(gap["category"]), _record()
    proposal = _adapter(gap, results, record)
    return seal(
        {
            "schema": "dsi.learning-dry-run/1",
            "notice": _NOTICE,
            "gap": gap,
            "results": results,
            "choice": choose(results),
            "adapter_review": review(proposal, results={r["digest"]: r for r in results}, records=[record], now=NOW),
            "lifecycle": _lifecycle(),
            "training_performed": False,
        }
    )


if __name__ == "__main__":
    print(pretty(dry_run()), end="")
