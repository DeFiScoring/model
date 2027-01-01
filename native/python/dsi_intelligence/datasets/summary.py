"""Aggregate evidence from a current signed release and an independently permitted dataset."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from ..core.canonical import digest
from ..core.errors import refuse
from ..core.kit import Authenticate, has_exactly, is_digest, is_int
from ..core.times import iso, utc_ms
from ..knowledge.release.exclusion import ExclusionList
from ..knowledge.release.store import ReleaseStore
from .authority import DatasetDecisions
from .build import PURPOSES, Record, check_dataset, corrections_of
from .materials import from_view
from .use import approve_use, recheck_dataset

SCHEMA = "dsi.corpus-summary.v2"
PRODUCER = "dsi.datasets.summary.v1"
_RELEASE = ("channel", "generation", "manifest_sha256")


def _generation(store: ReleaseStore, view: Record, manifest: Record) -> Record:
    release = {k: view["release"][k] for k in _RELEASE}
    live = store.status()
    mark = {k: release[k] for k in ("generation", "manifest_sha256")}
    if live["active"] != mark or view["notice"] != live["notice"]:
        refuse("corpus_source_changed")
    if live["high"] != mark or release["generation"] < manifest["release"]["generation"]:
        refuse("corpus_generation_rollback")
    if release != manifest["release"]:
        refuse("corpus_release_changed")
    return release


def summarize(
    manifest: Any, *, store: ReleaseStore, facts: Sequence[Any], exclusion: ExclusionList | None, decision: Any, built_by: str,
    purpose: str, now: Callable[[], float], authenticate: Authenticate | None = None, simulated: bool = False, authority: DatasetDecisions | None = None,
) -> Record:
    """Summarize one exact manifest, with a second view of current standing before returning anything."""
    m = check_dataset(manifest)
    if purpose != m["purpose"]:
        refuse("corpus_purpose_mismatch")
    bound = m["release"]
    if not has_exactly(bound, _RELEASE) or not is_int(bound["generation"], 1) or not is_digest(bound["manifest_sha256"]):
        refuse("corpus_release_required")
    if bound["channel"] != "synthetic":
        refuse("test_authority_only")
    if not isinstance(m["separate_from"], list) or not all(is_digest(item) for item in m["separate_from"]):
        refuse("corpus_separation_malformed")
    if exclusion is None or not is_digest(exclusion.digest) or exclusion.digest != m["exclusion"]:
        refuse("corpus_exclusion_changed")
    if not m["items"]:
        refuse("corpus_empty")
    if any(x["kind"] != "passage" for x in m["items"]):
        refuse("corpus_source_unverified")
    if authority is not None and (simulated or authenticate is not None):
        refuse("dataset_authority_ambiguous")
    if authority is None and not simulated:
        refuse("authentication_required")

    at = iso(now())
    uses, _ = PURPOSES[purpose]
    view = store.view(use=uses[-1], purpose=m["grant_purpose"], audience=m["audience"])
    release = _generation(store, view, m)
    notice = store.notice_state()
    if notice["sequence"] != view["notice"]["sequence"]:
        refuse("corpus_source_changed")
    materials = from_view(view, facts)
    # The verified active view has already removed withdrawn records and their descendants.
    recheck = recheck_dataset(m, materials, at=at, exclusion=exclusion, withdrawn=())
    ids = {x["id"] for x in m["items"]}
    if not recheck["usable"]:
        # A signed view can withhold an expired or withdrawn member before the dataset recheck sees it.
        hidden = {x["id"]: x["reason"] for x in view["excluded"] if x["id"] in ids}
        first = recheck["problems"][0]
        refuse("corpus_not_current", hidden.get(first["id"], first["reason"]))
    cutoff = utc_ms(m["as_of"])
    if purpose != "research" and any(old in ids and utc_ms(when) <= cutoff for old, when in corrections_of(facts)):
        refuse("corpus_corrected")

    found = {x["id"]: x for x in materials}
    sources = set()
    claims: dict[str, set[str]] = {}
    provenance = []
    ends = [view["release"]["expires_at"], notice["expires_at"]]
    for item in m["items"]:
        live = found[item["id"]]
        sources.add(item["source_id"])
        if item["claim"]:
            claims.setdefault(item["claim"], set()).add(item["stance"])
        provenance.append([item["id"], item["digest"], item["source_id"], item["source_digest"], item["revision"], digest(live["grant"])])
        ends.append(live["grant"]["expires_at"])
        if live["review_expires_at"] is not None:
            ends.append(live["review_expires_at"])
    rights_expire_at = min(ends, key=utc_ms)
    if authority is None:
        permit = approve_use(m, recheck, decision, at=at, built_by=built_by, authenticate=authenticate, simulated=simulated)
    else:
        permit = authority.record(m, recheck, decision, at=at, built_by=built_by, notice=view["notice"], rights_expire_at=rights_expire_at)
    expires = min(rights_expire_at, permit["expires_at"], key=utc_ms)
    body = {
        "schema": SCHEMA, "producer": PRODUCER, "id": f"corpus.{m['digest']}", "digest": m["digest"],
        "synthetic": True, "items": len(ids),
        "purpose": purpose, "grant_purpose": m["grant_purpose"], "audience": m["audience"], "as_of": m["as_of"],
        "rights_checked_at": at, "rights_expire_at": expires, "withdrawn": False,
        "permit": permit["decision_digest"], "authority": "authenticated" if authority is not None else "simulated",
        "release": {k: release[k] for k in _RELEASE if k != "channel"},
        "notice": view["notice"], "exclusion": exclusion.digest, "separate_from": m["separate_from"],
        "provenance": {"digest": digest(provenance), "sources": len(sources)},
        "conflicting_claims": sum({"supports", "disputes"} <= stances for stances in claims.values()),
        "excluded": dict(Counter(x["reason"] for x in view["excluded"])),
    }
    seal = digest(body)
    if authority is not None:
        authority.require_current(m, at=iso(now()), built_by=built_by, notice=view["notice"], rights_expire_at=rights_expire_at)
    standing = store.recheck(view, ids)
    _generation(store, view, m)
    if not standing["same_state"] or len(standing["live"]) != len(ids):
        refuse("corpus_source_changed")
    if now() >= utc_ms(expires):
        refuse("corpus_rights_expired")
    return {**body, "evidence_digest": seal}


def diagnostic(summary: Record) -> Record:
    """The legacy read format, always marked synthetic to prevent an operational pass."""
    return {
        **{k: summary[k] for k in ("id", "digest", "items", "purpose", "rights_checked_at", "rights_expire_at", "withdrawn")},
        "schema": "dsi.corpus-summary.v1", "synthetic": True,
    }
