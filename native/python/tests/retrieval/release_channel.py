"""A synthetic release for retrieval tests: throw-away key, candidates through the real intake, admission, release and notice."""

from __future__ import annotations

from base64 import urlsafe_b64encode
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from intake.intake_support import bundle, parse

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.intake.importer import current_candidate, import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.envelope import TYPES, seal_envelope
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.record import admission_subject, admit
from dsi_intelligence.knowledge.release.store import ReleaseStore, open_release_store
from dsi_intelligence.knowledge.release.wire import build_notice, build_release

START, NONE = "2026-02-01T00:00:00Z", exclusion_list(version="none")


def _base64url(data: bytes) -> str:
    return urlsafe_b64encode(data).decode().rstrip("=")


def _admitted(store: Any, candidate: dict[str, Any], number: int) -> dict[str, Any]:
    rights = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": False, "redistribution": False}
    grant = {
        "schema": "dsi.grant.v1", "grant_id": "grant-1", "source_id": candidate["citation"]["source_id"], "licence": "Synthetic-1.0", "rights": rights,
        "purposes": ["engineering"], "audience": ["programme"], "granted_by": "rights-owner", "reviewer": "rights-reviewer",
        "issued_at": "2026-01-01T00:00:00Z", "expires_at": "2027-01-01T00:00:00Z",
    }
    framing = {
        "kind": "note", "title": "Synthetic passage", "depends_on": [], "confidence": "medium", "valid_from": "2026-01-01T00:00:00Z",
        "review_expires_at": "2026-12-01T00:00:00Z", "supersedes": [],
    }
    decision = {
        "schema": "dsi.decision.v1", "id": "decision.one", "kind": "human-approval", "outcome": "allow", "reason": "reviewed",
        "subject": {"kind": "evidence", "digest": digest(admission_subject(candidate=candidate, grant=grant, framing=framing))},
        "decided_by": {"id": "actor.reviewer", "role": "human-owner", "kind": "human"}, "policy_digest": None, "evidence_ids": [],
        "decided_at": "2026-01-20T00:00:00Z", "expires_at": "2026-06-01T00:00:00Z",
    }
    return admit(
        simulated=True, candidate=candidate, grant=grant, framing=framing, decision=decision, decision_id=number, exclusion=NONE,
        resolve=lambda c: resolve_citation(store, c), current=lambda c: current_candidate(store, c), at=START,
    )


def released(base: Path, members: list[dict[str, Any]]) -> ReleaseStore:
    """A ready store with one release of these members: [{path, data}]."""
    key = Ed25519PrivateKey.generate()
    intake = open_store(base / "research")
    import_export(store=intake, parse=parse, **bundle(members))
    records = [_admitted(intake, c, i) for i, c in enumerate(list_candidates(intake), 1)]
    signer = {
        "identity": "release", "status": "active", "public_key": _base64url(key.public_key().public_bytes_raw()), "not_before": "2026-01-01T00:00:00Z",
        "not_after": "2027-01-01T00:00:00Z",
    }
    store = open_release_store(
        dir=base / "release", watermark=base / "mark" / "release.json", keyring={"test-key": signer}, channel="synthetic", exclusion=NONE, now=lambda: utc_ms(START),
    )
    sign = {"key_id": "test-key", "sign": key.sign}
    notice = build_notice(channel="synthetic", issued_at=START, expires_at="2026-02-02T23:00:00Z", add={})
    store.apply_notice(seal_envelope(type=TYPES["notice"], payload=notice, **sign))
    release = build_release(
        simulated=True, channel="synthetic", generation=1, previous=None, records=records, created_at=START, expires_at="2026-02-11T00:00:00Z",
        release_id="rel_synthetic-1",
    )
    store.activate(envelope=seal_envelope(type=TYPES["manifest"], payload=release["manifest"], **sign), objects=release["objects"])
    return store
