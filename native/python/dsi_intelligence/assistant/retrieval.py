"""Evidence for `dsi-intelligence ask` from the retrieval package, which searches the code index and released research.

The retriever is passed in. This module depends on its interface only:

    await search(query=, revision=, release=, as_of=, k=) -> {status, code?, release, passages, degraded}
    resolve(citation, as_of=) -> {ok, text}
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, sha256
from ..core.contracts import assert_contract
from ..core.errors import fail
from ..core.jsre import js
from .evidence import citation_problem, held_out_path

_TOOL = MappingProxyType({"id": "tool.retrieval", "role": "documentation-evidence-editor", "kind": "tool"})
#: The class that a reviewer gave the record. A missing or unknown class is restricted, so a gap never widens access.
_CLASS = {"public": "public", "programme-internal": "internal"}
#: The model cannot be trusted to treat an old finding as history, so it never sees one.
_HISTORY = ("rejected", "superseded")
_RELEASE, _PUNCTUATION = js(r"^(\d{1,15}):([0-9a-f]{64})$"), js(r"[^a-z0-9]+", "i")
Passage = Mapping[str, Any]


def _class_of(access: object) -> str:
    return _CLASS.get(access, "restricted") if isinstance(access, str) else "restricted"


def release_id(r: Mapping[str, Any]) -> str:
    """One string names one signed release, so an answer and its receipt pin the exact research that was read."""
    return f"{r['generation']}:{r['manifest_sha256']}"


def _parse_release(id: str) -> dict[str, Any] | None:
    if id == "none":
        return None
    m = _RELEASE.search(id)
    if not m:
        fail("usage", "bad_release", "use none or GENERATION:MANIFEST_SHA256")
    return {"generation": int(m[1]), "manifest_sha256": m[2]}


def _opposite(a: Passage, b: Passage) -> bool:
    return a.get("claim") == b.get("claim") and a.get("stance") != b.get("stance")


def _kept(passages: Sequence[Passage], gaps: set[str]) -> list[Passage]:
    """The passages that may be shown. The reason for each other one goes to the gaps."""
    kept = []
    for p in passages:
        if p["source"]["kind"] == "git" and held_out_path(p["source"]["path"]):
            gaps.add("evaluation_material_left_out")
        elif p.get("state") in _HISTORY:
            gaps.add(f"{p['state']}_finding_left_out")
        elif p.get("injection_suspect"):
            gaps.add("suspicious_passage_left_out")
        elif p.get("disputed") and p.get("other_side") == "not_available":
            # Shown alone, one side of a dispute would look settled.
            gaps.add("disputed_finding_left_out")
        else:
            kept.append(p)
    # The same holds when the other side was left out above.
    both = [p for p in kept if not p.get("disputed") or any(_opposite(p, x) for x in kept)]
    if len(both) < len(kept):
        gaps.add("disputed_finding_left_out")
    return both


class RetrievalEvidence:
    """See create_retrieval_evidence()."""

    def __init__(self, *, retriever: Any, clone: str | Path, now: str, limit: int) -> None:
        self._retriever, self._clone, self._now, self._limit = retriever, clone, now, limit

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        """Code is read again from Git. A document is resolved again, so a passage withdrawn after the search is refused."""
        if citation["kind"] == "git":
            return citation_problem(self._clone, citation, text)
        r = self._retriever.resolve(citation, as_of=as_of or self._now)
        if not r["ok"]:
            return "citation_not_released"
        return None if r["text"] == text else "text_differs_from_source"

    async def search(self, *, question: str, revision: str, release: str, as_of: str | None = None, pack_groups: bool = False) -> dict[str, Any]:
        pinned = _parse_release(release)
        r = await self._retriever.search(query=question, revision=revision, release=pinned, as_of=as_of or self._now, k=self._limit)
        gaps = {f"retrieval_degraded_{_PUNCTUATION.sub('_', d)}" for d in r.get("degraded") or ()}

        def none(gap: str) -> dict[str, Any]:
            return {"items": [], "gaps": sorted({*gaps, gap})}

        if r["status"] != "ok":
            return none(f"retrieval_{r.get('code')}")
        # The retriever accepts a query without a release. An answer must not: it would hide which research was read.
        if digest(r.get("release")) != digest(pinned):
            return none("release_not_pinned")
        kept = _kept(r["passages"], gaps)
        ids = {p["id"] for p in kept}
        # Some passages support an answer only together with another one, which may have been left out above.
        if not any(p.get("supported") and (p.get("support_needs") is None or ids & set(p["support_needs"])) for p in kept):
            return none("retrieval_insufficient_evidence")
        # Nobody checked who approved this record. Only the synthetic channel releases such records.
        if any(p["source"]["kind"] != "git" and p.get("decision_checked") is not True for p in kept):
            gaps.add("research_approval_not_checked")
        if not pack_groups:
            return {"items": [self._item(p, kept) for p in kept], "gaps": sorted(gaps)}
        required = set()
        for part in r.get("parts", ()):
            first = next((p["id"] for p in kept if p["id"] in part["passages"]), None)
            if first is None:
                gaps.add("retrieval_question_part_unanswered")
            else:
                required.add(first)
        items = {p["id"]: self._item(p, kept) for p in kept}
        for id in required:
            items[id]["required"] = True
        for hint in r.get("possible_conflicts", ()):
            a, b = hint["ids"]
            if a in items and b in items:
                # The hint keeps both texts together without certifying a disagreement.
                for first, other in ((a, b), (b, a)):
                    link = items[other]["evidence"]["id"]
                    if link not in items[first].setdefault("packing_links", []):
                        items[first]["packing_links"].append(link)
        return {"items": list(items.values()), "gaps": sorted(gaps)}

    async def search_for_prompt(self, **query: Any) -> dict[str, Any]:
        return await self.search(**query, pack_groups=True)

    def _item(self, p: Passage, kept: Sequence[Passage]) -> dict[str, Any]:
        code, checked = p["source"]["kind"] == "git", p.get("decision_checked") is True
        evidence = {
            "schema": "dsi.evidence.v1", "id": _id_of(p), "kind": "source-code" if code else "research",
            "trust": "deterministic" if code else "reviewed" if checked else "unreviewed", "admission": "admitted",
            "classification": "public" if code else _class_of(p.get("access_class")),
            "summary": "Source lines at a pinned commit." if code else "A passage of a signed research release.", "content_digest": sha256(p["text"]),
            "citations": [p["source"]], "produced_by": dict(_TOOL), "produced_at": self._now, "parents": [],
        }
        return {
            "evidence": assert_contract("evidence", evidence), "text": p["text"],
            "proposal": {"ref": "research-proposal"} if p.get("kind") == "proposal" else None,
            "conflicts_with": [_id_of(x) for x in kept if _opposite(p, x)] if p.get("claim") else [],
            **({"support_needs": [_id_of(x) for x in kept if x["id"] in p["support_needs"]]} if p.get("support_needs") else {}),
        }


def _id_of(p: Passage) -> str:
    return f"evidence.{digest(p['source'])[:16]}"


def create_retrieval_evidence(*, retriever: Any, clone: str | Path, now: str, limit: int = 6) -> RetrievalEvidence:
    return RetrievalEvidence(retriever=retriever, clone=clone, now=now, limit=limit)
