"""The stable way for other modules and the planner to read engineering memory. It has no call that writes.

lookup(...)      the same as open_memory().lookup(), so that a caller of memory takes this object as it is
advice(...)      what may be used, and apart from it what may not
check_plan(...)  is every entry that a pending plan was built on still current

Within v1, fields are only added.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import u16
from ..core.errors import fail
from ._text import covers

MEMORY_ACCESS = "dsi.memory-access.v1"
_LESSON = ("id", "kind", "scope", "counterevidence", "environment_matches", "receipt_digests", "decision_digest", "admitted_at", "body")


def _about(hit: dict[str, Any], paths: Sequence[str] | None) -> bool:
    return paths is None or any(covers(s, p) or covers(p, s) for s in hit["scope"] for p in paths)


def _is_signed(hit: dict[str, Any]) -> bool:
    return hit["authenticated"] is True and hit["trust"] == "reviewed" and hit.get("decision_status") == "current"


def _ended(hit: dict[str, Any]) -> dict[str, Any]:
    """An ended entry shows its reason and its cause, never its repair."""
    cause = hit["body"].get("cause")
    return {"id": hit["id"], "kind": hit["kind"], "status": hit["status"], "cause": {k: cause[k] for k in ("id", "text")} if cause else None}


class MemoryAccess:
    """See open_access()."""

    __slots__ = ("_memory",)
    interface = MEMORY_ACCESS

    def __init__(self, memory: Any) -> None:
        self._memory = memory

    def lookup(self, **question: Any) -> dict[str, Any]:
        found = self._memory.lookup(**question)
        hits = [h for h in found["hits"] if h.get("decision_status", "current") == "current"]
        history = [h for h in found["history"] if h.get("decision_status", "current") == "current"]
        withheld = found["withheld"] + len(found["hits"]) - len(hits) + len(found["history"]) - len(history)
        return {**found, "hits": hits, "history": history, "withheld": withheld}

    def advice(
        self, *, repo: str, as_of: str, paths: Sequence[str] | None = None, fingerprint: str | None = None, kind: str | None = None,
        environment: dict[str, Any] | None = None, replay: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """advice: current entries that an authenticated person approved, for these paths and not for another environment.

        status: "ok"; "ambiguous", when one symptom has several proven causes; or "none", which means that nothing is
        proven and not that there is nothing to know. not_advice says why the rest was left out.
        """
        if not isinstance(repo, str) or not repo:
            fail("usage", "repo_required")
        found = self.lookup(repo=repo, as_of=as_of, environment=environment, replay=replay, fingerprint=fingerprint, kind=kind)
        hits = [h for h in found["hits"] if _about(h, paths)]
        signed = [h for h in hits if _is_signed(h) and h["status"] == "current"]
        signed_ids = {h["id"] for h in signed}
        use = [h for h in signed if h["environment_matches"] is not False]
        causes = {h["body"]["cause"]["id"] for h in use if h["kind"] == "repair"}
        return {
            "schema": MEMORY_ACCESS, "repo": repo, "as_of": as_of, "revocation_sequence": found["revocation_sequence"],
            "status": "none" if not use else "ambiguous" if len(causes) > 1 else "ok",
            "advice": [{k: h[k] for k in _LESSON} for h in use],
            "not_advice": {
                "history": [_ended(h) for h in found["history"] if _about(h, paths)],
                "not_authenticated": [h["id"] for h in hits if h["id"] not in signed_ids],
                "other_environment": [h["id"] for h in signed if h["environment_matches"] is False],
                "other_paths": len(found["hits"]) - len(hits), "withheld": found["withheld"],
            },
        }

    def check_plan(self, *, plan_id: Any, memory_ids: Any, as_of: str) -> dict[str, Any]:
        """A plan is stale as soon as one entry was reverted, replaced, withdrawn or expired, is unknown, was approved by
        nobody that was authenticated, or may not be shown any more. Then it has to be made again.
        """
        if not isinstance(plan_id, str) or not isinstance(memory_ids, list) or not all(isinstance(i, str) for i in memory_ids):
            fail("usage", "plan_malformed")
        status_reader = getattr(self._memory, "plan_statuses", None)
        if callable(status_reader):
            statuses = status_reader(memory_ids, as_of=as_of)
        else:
            shown = {h["id"]: "current" if _is_signed(h) else "not_authenticated" for h in self.lookup(as_of=as_of)["hits"]}
            statuses = {e["id"]: shown.get(e["id"], "withheld") if e["status"] == "current" else e["status"] for e in self._memory.entries(as_of=as_of)}
        reasons = []
        for id in sorted(set(memory_ids), key=u16):
            status = statuses.get(id, "unknown")
            if status != "current":
                reasons.append({"id": id, "status": status})
        return {"plan_id": plan_id, "status": "stale" if reasons else "current", "reasons": reasons}


def open_access(memory: Any) -> MemoryAccess:
    if not callable(getattr(memory, "lookup", None)) or not callable(getattr(memory, "entries", None)):
        fail("usage", "bad_memory")
    return MemoryAccess(memory)
