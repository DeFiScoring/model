"""Reverse map from knowledge records to everything derived from them.

Chunks, embeddings, caches, memories, drafts, plans and answers. A revocation or correction walks the map and marks each
descendant.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any

from ...core.canonical import digest, u16
from ...core.errors import refuse

#: What happens to a derived artifact when one of its parents is withdrawn.
ON_WITHDRAWAL: Mapping[str, str] = MappingProxyType({
    "chunk": "purge", "embedding": "purge", "cache": "purge", "memory": "invalidate", "dossier": "invalidate",
    "draft": "stale", "plan": "stale", "answer": "stale", "queue_item": "stale",
})


def _sorted(ids: Iterable[str]) -> list[str]:
    return sorted(set(ids), key=u16)


class ImpactMap:
    def __init__(self, state: Mapping[str, Any] | None = None) -> None:
        if state and (state.get("schema") != "dsi.impact-map.v1" or digest({**state, "digest": None}) != state.get("digest")):
            refuse("impact_map_corrupt")
        state = state or {}
        self._artifacts: dict[str, dict[str, Any]] = {a["id"]: dict(a) for a in state.get("artifacts", ())}
        # Kept for ever, so an artifact that is registered late, or restored from a backup, is still marked.
        self._withdrawn: set[str] = set(state.get("withdrawn", ()))
        self._children: dict[str, set[str]] = {}
        for a in self._artifacts.values():
            self._attach(a)
        if self._withdrawn:
            self._mark(self.affected(self._withdrawn))

    def _attach(self, artifact: dict[str, Any]) -> None:
        for p in artifact["parents"]:
            self._children.setdefault(p, set()).add(artifact["id"])

    def _reach(self, ids: Iterable[str]) -> set[str]:
        seen: set[str] = set()
        queue = list(ids)
        while queue:
            for c in self._children.get(queue.pop(), ()):
                if c not in seen:
                    seen.add(c)
                    queue.append(c)
        return seen

    def _mark(self, ids: Iterable[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"purge": [], "invalidate": [], "stale": []}
        for i in ids:
            a = self._artifacts[i]
            if a["status"] == "live":
                a["status"] = ON_WITHDRAWAL[a["kind"]]
                out[a["status"]].append(i)
        return out

    def register(self, *, id: str, kind: str, parents: list[str]) -> str:
        """Returns the status. An artifact below something withdrawn is marked at once."""
        if not isinstance(kind, str) or kind not in ON_WITHDRAWAL or not isinstance(id, str) or not id:
            refuse("artifact_malformed")
        if not isinstance(parents, list | tuple) or not parents or not all(isinstance(p, str) for p in parents):
            refuse("artifact_malformed")
        parents = _sorted(parents)
        old = self._artifacts.get(id)
        if old:
            if old["kind"] != kind or old["parents"] != parents:
                refuse("artifact_changed", "a new derivation needs a new id")
            return old["status"]
        a = {"id": id, "kind": kind, "parents": parents, "status": "live"}
        self._artifacts[id] = a
        self._attach(a)
        if id in self._withdrawn or any(p in self._withdrawn or (p in self._artifacts and self._artifacts[p]["status"] != "live") for p in parents):
            self._mark([id, *self._reach([id])])
        return a["status"]

    def affected(self, ids: Iterable[str]) -> list[str]:
        """Everything that would change. Nothing is marked."""
        roots = set(ids)
        return _sorted((roots & self._artifacts.keys()).union(self._reach(roots)))

    def withdraw(self, ids: Iterable[str]) -> dict[str, list[str]]:
        ids = list(ids)
        self._withdrawn.update(ids)
        return self._mark(self.affected(ids))

    def reinstate(self, ids: Iterable[str]) -> None:
        """Lets new artifacts use these IDs again.

        For example after a clean release contains the record that a revoked generation also had. What was withdrawn
        before stays withdrawn.
        """
        self._withdrawn.difference_update(ids)

    def is_live(self, id: str) -> bool:
        """Only a registered artifact with no withdrawn ancestor is live."""
        a = self._artifacts.get(id)
        return a is not None and a["status"] == "live"

    def withdrawn(self) -> list[str]:
        return _sorted(self._withdrawn)

    def snapshot(self) -> dict[str, Any]:
        artifacts = [{**a, "parents": list(a["parents"])} for _, a in sorted(self._artifacts.items(), key=lambda x: u16(x[0]))]
        body = {"schema": "dsi.impact-map.v1", "withdrawn": self.withdrawn(), "artifacts": artifacts, "digest": None}
        return {**body, "digest": digest(body)}


def create_impact_map(state: Mapping[str, Any] | None = None) -> ImpactMap:
    """state: a value from snapshot(), or nothing."""
    return ImpactMap(state)
