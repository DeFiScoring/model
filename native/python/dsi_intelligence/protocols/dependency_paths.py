"""A bounded dependency explanation with verified evidence for every traversed edge."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Sequence
from typing import Any

from ..core.canonical import digest, u16
from ..core.errors import DsiError, refuse
from ..core.kit import is_int
from .evidence import EvidenceResolver
from .graph_view import Relation, State, View, as_of_graph, dependency_steps, find_entities

Json = dict[str, Any]
_CLASSES = ("public", "internal", "restricted")


def explain_shared(
    graph: Json, subjects: Sequence[str], *, at: str, known_at: str, resolver: EvidenceResolver,
    classification: str = "public", max_depth: int = 6, max_steps: int = 512, max_sources: int = 512,
    max_paths: int = 16, max_age_seconds: int | None = None,
) -> Json:
    """Return shortest verified paths from each selected subject to every shared dependency within the limits.

    The output holds dated relations, verified digests and authorized passage locators. No citation URL, evidence text,
    caller-supplied group, private address or private graph ID is serialized. Missing paths never imply independence.
    """
    limits = ((max_depth, 16), (max_steps, 4096), (max_sources, 4096), (max_paths, 128))
    if (classification not in _CLASSES or isinstance(subjects, str) or not 2 <= len(subjects) <= 8
            or not all(isinstance(s, str) for s in subjects) or any(not is_int(n, 1) or n > top for n, top in limits)):
        refuse("invalid_dependency_query")

    resolver.assert_current()
    view = as_of_graph(graph, at=at, known_at=known_at)
    result: Json = {"schema": "dsi.dependency-paths.v1", "release": resolver.release, "at": at, "known_at": known_at,
                    "limits": {"depth": max_depth, "steps": max_steps, "sources": max_sources, "paths": max_paths}}
    entities = []
    for query in subjects:
        hits = [view["entities"][query]] if query in view["entities"] else find_entities(view, query)
        if len(hits) != 1:
            return {**result, "status": "abstained", "reason": "ambiguous_entity" if hits else "unknown_entity"}
        entities.append(hits[0]["id"])
    if len(set(entities)) != len(entities):
        return {**result, "status": "abstained", "reason": "distinct_entities_required"}

    walk = _VerifiedGraph(graph, view, resolver, classification, max_age_seconds, max_sources, max_steps)
    try:
        paths = {i: walk.paths(i, max_depth) for i in entities}
        shared = set.intersection(*(set(p) for p in paths.values())) - set(entities)
        ranked = sorted(shared, key=lambda x: (sum(len(p[x]) for p in paths.values()), u16(x)))[:max_paths]
        shown = [{"dependency": walk.entity(dep), "paths": [{"subject": walk.entity(i), "hops": paths[i][dep]} for i in entities]} for dep in ranked]
        # An authorized release or replay can change while a long query is running.
        walk.recheck(shown)
    except DsiError as error:
        return {**result, "status": "abstained", "reason": error.code, "gaps": dict(sorted(walk.gaps.items()))}
    if not shown:
        return {**result, "status": "abstained", "reason": "depth_limit" if walk.truncated else "no_supported_shared_path",
                "gaps": dict(sorted(walk.gaps.items()))}
    return {**result, "status": "ok", "meaning": "shared_dependency", "shared": shown, "depth_limited": walk.truncated,
            "paths_omitted": max(0, len(shared) - len(ranked)), "gaps": dict(sorted(walk.gaps.items()))}


class _VerifiedGraph:
    def __init__(
        self, graph: Json, view: View, resolver: EvidenceResolver, classification: str, max_age: int | None, source_limit: int, step_limit: int,
    ) -> None:
        self.view, self.resolver, self.classification, self.max_age = view, resolver, classification, max_age
        self.src_left, self.steps_left = source_limit, step_limit
        self.raw = {r["id"]: r for r in graph["relations"]}
        self.gaps: Counter[str] = Counter()
        self.checked: dict[str, list[Json]] = {}
        self.by_digest: dict[str, Relation] = {}
        self.truncated = False

    def entity(self, id: str) -> Json:
        node = self.view["entities"][id]
        name = id if self.view["synthetic"] else digest([self.view["graph_id"], id])
        return {"id": name, "kind": node["kind"], "network": node["network"]}

    def sources(self, edge: Relation, *, refresh: bool = False) -> list[Json]:
        out = []
        if edge.get("disputed") or edge["evidence_status"] not in ("observed", "documented"):
            self.gaps["disputed_edge" if edge.get("disputed") else "unverified_edge"] += 1
            return out
        statement = digest(self.raw[edge["id"]])
        self.by_digest[statement] = edge
        network = self.view["entities"][edge["subject"]]["network"]
        for source in edge["sources"]:
            if not refresh:
                self.src_left -= 1
                if self.src_left < 0:
                    refuse("dependency_source_budget")
            try:
                proven = self.resolver.resolve(
                    source["record_id"], source["citation"], source["digest"], relation_digest=statement, locator=source["locator"],
                    at=self.view["at"], known_at=self.view["known_at"], max_age_seconds=self.max_age,
                    require_finalized=edge["evidence_status"] == "observed",
                )
                if network is not None and proven.identity.chain_id != network:
                    refuse("other_chain")
                if _CLASSES.index(proven.classification) > _CLASSES.index(self.classification):
                    refuse("rights_exceeded")
            except DsiError as error:
                self.gaps[error.code] += 1
                continue
            out.append({"proof": proven.provenance_digest, "passage_digest": source["digest"], "locator": source["locator"],
                        "origin": proven.origin, "observed_at": proven.observed_at, "known_at": proven.known_at, "finality": proven.finality,
                        "block_digest": proven.block.evidence_digest if proven.block else None})
        return sorted(out, key=lambda p: p["proof"])

    def hop(self, edge: Relation, start: State, end: State) -> Json | None:
        id = edge["id"]
        if id not in self.checked:
            self.checked[id] = self.sources(edge)
        evidence = self.checked[id]
        if not evidence:
            return None
        return {"statement": digest(self.raw[id]), "from": self.entity(start[0]), "to": self.entity(end[0]),
                "direction": "forward" if start[0] == edge["subject"] else "reverse", "relationship": edge["predicate"],
                "effective": edge["effective"], "known_at": edge["known_at"],
                "independent_origins": len({p["origin"] for p in evidence}), "evidence": evidence}

    def paths(self, source: str, max_depth: int) -> dict[str, list[Json]]:
        initial = (source, False)
        seen = {initial}
        queue = deque([(initial, [])])
        reached: dict[str, list[Json]] = {}
        while queue:
            state, path = queue.popleft()
            for edge, end in dependency_steps(self.view, *state):
                self.steps_left -= 1
                if self.steps_left < 0:
                    refuse("dependency_step_budget")
                if end in seen:
                    continue
                if len(path) == max_depth:
                    self.truncated = True
                    break
                hop = self.hop(edge, state, end)
                if hop is None:
                    continue
                seen.add(end)
                next_path = [*path, hop]
                reached.setdefault(end[0], next_path)
                queue.append((end, next_path))
        return reached

    def recheck(self, shown: list[Json]) -> None:
        self.resolver.assert_current()
        checked = set()
        for row in shown:
            for path in row["paths"]:
                for hop in path["hops"]:
                    statement = hop["statement"]
                    if statement in checked:
                        continue
                    checked.add(statement)
                    if self.sources(self.by_digest[statement], refresh=True) != hop["evidence"]:
                        refuse("provenance_changed")
        self.resolver.assert_current()
