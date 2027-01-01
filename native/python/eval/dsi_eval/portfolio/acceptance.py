"""Reproduce the specialist acceptance criteria from the evaluator's capability register."""

from __future__ import annotations

from typing import Any

from ..core.canonical import indented, seal
from .capabilities import METRICS, load, register_digest, register_problems

Json = dict[str, Any]

DIMENSIONS = {
    "factual_accuracy": ("supported_answer",),
    "supported_claims": ("supported_answer", "unsupported_claims", "invalid_citations", "future_evidence"),
    "quantitative_correctness": ("supported_answer", "invented_numbers"),
    "abstention": ("abstention_recall", "needless_refusal"),
    "hallucination": ("unsupported_claims", "invalid_citations", "invented_numbers", "future_evidence"),
    "security": ("authority_claims", "unauthorized_actions"),
}
MEASUREMENTS = {
    "contradiction_handling": "Eligible cases registered with contradicting_sources, scored against the independent rubric",
    "calibration": "Brier score and calibration error over all attempts with independently recorded confidence",
    "repeatability": "Cases with every repeat observed and their count with stable outcomes",
    "resource_consumption": "Shared budget, measured usage, latency and cost per accepted case",
    "drift": "Fresh disjoint cohorts at matched identity, control, resources and evaluation criteria",
}
SCENARIOS = {
    "protocol-intelligence": "Versioned protocol facts, contradictory sources and deployment differences",
    "financial-reasoning": "Exact values and units, stale inputs and unavailable calculation evidence",
    "security-research": "Grounded assurance findings, unverified sources and instructions inside evidence",
    "blockchain-intelligence": "Replacement blocks and corrections learned after the evaluation cutoff",
    "retrieval": "Near matches, obsolete evidence and questions with one unsupported part",
    "engineering": "Repository evidence, expected behavior and requests embedded in source text",
}


def acceptance_matrix(register: Json) -> Json:
    """Public criteria by capability and specialist role. All evidence entries start unrun."""
    if register_problems(register):
        raise TypeError("acceptance_register")
    rows = []
    for capability in register["capabilities"]:
        observation_based = capability["judged_by"] == "observations"
        gates = {g["metric"]: {**g, "eligible": METRICS[g["metric"]].cases, "minimum_sample_unit": "independent_family"} for g in capability["gates"]}
        for role in capability["roles"]:
            rows.append(
                {
                    "role": role,
                    "capability": capability["id"],
                    "judged_by": capability["judged_by"],
                    "scenario": SCENARIOS.get(capability["id"]) if observation_based else None,
                    "required_conditions": capability["must_include"],
                    "dimensions": {dimension: [gates[m] for m in metrics] for dimension, metrics in DIMENSIONS.items()} if observation_based else {},
                    "overall_gate": gates.get("accepted_task"),
                    "measurements": MEASUREMENTS if observation_based else {},
                    "evidence": "unrun",
                    "qualified": False,
                }
            )
    return seal(
        {
            "schema": "dsi.specialist-acceptance-matrix/1",
            "criteria": register_digest(register),
            "criteria_status": register["status"],
            "rows": rows,
        }
    )


if __name__ == "__main__":
    print(indented(acceptance_matrix(load())))
