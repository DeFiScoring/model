"""Opt-in specialist entry point for evidence that must resolve before inference."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ..core.canonical import digest, sha256
from ..core.errors import DsiError, refuse
from ..core.kit import injection_suspect
from .evidence import EvidenceResolver

Json = dict[str, Any]
_CLASSES = ("public", "internal", "restricted")


def resolve_entries(
    resolver: EvidenceResolver, task: Json, entries: Iterable[tuple[str, Json]], *, require_finalized: bool,
) -> tuple[list[Json], list[Json], list[str]]:
    """Input is (admitted record ID, retrieval item). Caller-declared about metadata is never read."""
    if resolver.release != task["release"]:
        refuse("release_identity_mismatch")
    subject, classification = task["subject"], task["classification"]
    kept, omitted, proofs = [], [], []
    for record, item in entries:
        e = item["evidence"]
        try:
            if e["classification"] not in _CLASSES or _CLASSES.index(e["classification"]) > _CLASSES.index(classification):
                refuse("rights_exceeded")
            if e["admission"] != "admitted" or sha256(item["text"]) != e["content_digest"] or len(e["citations"]) != 1:
                refuse("passage_identity_mismatch")
            if injection_suspect(item["text"]):
                refuse("reads_like_an_instruction")
            p = resolver.resolve(record, e["citations"][0], e["content_digest"], at=task["as_of"], known_at=task["as_of"],
                                 max_age_seconds=task.get("max_age_seconds"), require_finalized=require_finalized)
            if _CLASSES.index(p.classification) > _CLASSES.index(classification) or p.classification != e["classification"]:
                refuse("rights_exceeded")
            about = p.profile_metadata()
            if subject["chain_ids"] and about["chain_id"] not in subject["chain_ids"]:
                refuse("other_chain")
            for field in ("version", "deployment", "protocol"):
                if subject[field] is not None and about[field] != subject[field]:
                    refuse(f"other_{field}")
        except DsiError as error:
            omitted.append({"evidence_digest": digest([resolver.release, e["id"]]), "reason": error.code})
            continue
        kept.append({"item": item, "about": about})
        proofs.append(p.provenance_digest)
    return kept, omitted, proofs


async def run_verified_specialist(
    task: Json, *, resolver: EvidenceResolver, entries: Iterable[tuple[str, Json]], ctx: Mapping[str, Any],
    require_finalized: bool = True, port: Any, tools: Any = None, infer: Any = None,
) -> Json:
    """Resolve and refresh every admitted passage before dispatch and before returning a result."""
    from ..inference.ports import value_of
    from ..specialists.profiles.run import _check_task, run_specialist

    _check_task(task)
    resolver.assert_current()
    items = list(entries)
    verified, omitted, proofs = resolve_entries(resolver, task, items, require_finalized=require_finalized)

    def recheck() -> None:
        resolver.assert_current()
        _, _, live = resolve_entries(resolver, task, items, require_finalized=require_finalized)
        if live != proofs:
            refuse("provenance_changed")

    async def dispatch(**request: Any) -> Any:
        recheck()
        return await value_of(infer(**request))

    result = await run_specialist(task, evidence=verified, port=port, tools=tools, infer=dispatch if infer is not None else None, ctx=ctx)
    recheck()
    # The original specialist receipt is unchanged. This adapter returns its evidence trace alongside it.
    return {"result": result, "omitted": omitted, "provenance_digests": proofs}
