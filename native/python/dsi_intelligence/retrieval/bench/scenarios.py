"""Development cases for protocol research, architecture, contradictions, time and engineering history."""

from __future__ import annotations

from typing import Any

from ...knowledge.release.exclusion import exclusion_list
from ...protocols.graph_synthetic import synthetic_graph
from ...protocols.graph_view import graph_entities
from .corpus import load_cases, pools_of

SCENARIOS = load_cases("scenarios.v1.json")


def scenario_pools() -> dict[str, Any]:
    """Every setting sees the same passages, the same exclusions and the same graph."""
    exclusion = exclusion_list(version="scenarios", families=SCENARIOS["excluded_families"])
    return {**pools_of(SCENARIOS, exclusion), "entities": graph_entities(synthetic_graph())}
