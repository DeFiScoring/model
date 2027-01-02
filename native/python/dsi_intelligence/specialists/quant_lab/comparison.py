"""Join outer losses by decision and resample independent synthetic entity histories."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from .features import Example
from .metrics import interval

MIN_EFFECTIVE_ENTITIES = 6
# Rounded-up two-sided 95% Student t critical values. Use the next lower listed degrees of freedom.
T95 = ((120, 1.980), (60, 2.001), (30, 2.043), (20, 2.086), (15, 2.132), (12, 2.179),
       (10, 2.229), (8, 2.307), (7, 2.365), (6, 2.447), (5, 2.571))


@dataclass(frozen=True, order=True, slots=True)
class Observation:
    fold: int
    entity: str
    at: int
    horizon_seconds: int
    example_id: str


def observation(fold: int, example: Example, horizon_seconds: int) -> Observation:
    return Observation(fold, example.identity, example.at, horizon_seconds, digest([example.identity, example.at, horizon_seconds]))


@dataclass(frozen=True, slots=True)
class Loss:
    observation: Observation
    value: float
    abstained: bool


def by_observation(rows: Sequence[Loss], expected: Mapping[Observation, Example]) -> dict[Observation, Loss]:
    out: dict[Observation, Loss] = {}
    for row in rows:
        if row.observation in out:
            fail("refused", "duplicate_loss_observation")
        if not math.isfinite(row.value) or row.value < 0 or type(row.abstained) is not bool:
            fail("refused", "invalid_observation_loss")
        out[row.observation] = row
    if out.keys() != expected.keys():
        fail("refused", "mismatched_loss_observations")
    return out


def entity_clusters(
    examples: Mapping[Observation, Example], *, protocol_groups: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Join whole histories through shared lineage and, when supplied, declared protocols."""
    parent = {key.entity: key.entity for key in examples}
    if protocol_groups is not None and not parent.keys() <= protocol_groups.keys():
        fail("refused", "missing_protocol_group")
    owner: dict[tuple[str, str], str] = {}

    def root(entity: str) -> str:
        while parent[entity] != entity:
            parent[entity] = parent[parent[entity]]
            entity = parent[entity]
        return entity

    for key, example in sorted(examples.items()):
        links = [("source", source) for source in example.lineage]
        if protocol_groups is not None:
            links.append(("protocol", protocol_groups[key.entity]))
        for link in links:
            a, b = sorted((root(owner.setdefault(link, key.entity)), root(key.entity)))
            parent[b] = a
    return {entity: root(entity) for entity in parent}


def paired_gain(
    control: Mapping[Observation, Loss], candidate: Mapping[Observation, Loss], clusters: Mapping[str, str], *, seed: str,
) -> dict[str, Any]:
    """Positive gain favours the candidate. Probability loss includes abstentions."""
    if control.keys() != candidate.keys() or not control:
        fail("refused", "mismatched_loss_observations")
    keys = sorted(control)
    differences = [(clusters[key.entity], control[key].value - candidate[key].value) for key in keys]
    groups: dict[str, list[float]] = defaultdict(list)
    for group, change in differences:
        groups[group].append(change)
    effective = len(keys) ** 2 / sum(len(v) ** 2 for v in groups.values())
    if effective < MIN_EFFECTIVE_ENTITIES:
        result = {"mean": math.fsum(d for _, d in differences) / len(keys), "low": None, "high": None, "groups": len(groups)}
    else:
        result = interval(differences, seed=seed)
        # A percentile interval alone undercovers when the number of independent clusters is small.
        mean = result["mean"]
        variation = math.fsum((math.fsum(v) - len(v) * mean) ** 2 for v in groups.values())
        error = math.sqrt(variation * len(groups) / (len(groups) - 1)) / len(keys)
        critical = next(t for df, t in T95 if df <= int(effective) - 1)
        result["low"] = min(result["low"], mean - critical * error)
        result["high"] = max(result["high"], mean + critical * error)
    return result | {
        "observations": len(keys), "effective_clusters": effective,
        "status": "insufficient_evidence" if result["low"] is None else "estimated",
        "candidate_abstentions": sum(row.abstained for row in candidate.values()),
        "control_abstentions": sum(row.abstained for row in control.values()),
        "both_abstained": sum(candidate[key].abstained and control[key].abstained for key in keys),
        "observation_digest": digest([[key.fold, key.entity, key.at, key.horizon_seconds, key.example_id] for key in keys]),
    }
