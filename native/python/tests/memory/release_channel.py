"""A synthetic release channel for tests: a throw-away key, candidates through the real intake, releases and notices."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from intake.intake_support import bundle, key, parse
from samples import sample

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.times import iso, utc_ms
from dsi_intelligence.intake.importer import current_candidate, import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.envelope import TYPES, seal_envelope
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.record import admission_subject, admit
from dsi_intelligence.knowledge.release.store import open_release_store
from dsi_intelligence.knowledge.release.wire import build_notice, build_release

USE = {"purpose": "engineering", "audience": "programme"}
HOUR, NONE = 3_600_000, exclusion_list(version="none")
_RIGHTS = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": False, "redistribution": False}
_FRAMING = {
    "kind": "note", "title": "Synthetic passage", "depends_on": [], "confidence": "medium", "valid_from": "2026-01-01T00:00:00Z",
    "review_expires_at": "2026-12-01T00:00:00Z", "supersedes": [],
}


def _grant(source_id: str) -> dict[str, Any]:
    return {
        "schema": "dsi.grant.v1", "grant_id": "grant-1", "source_id": source_id, "licence": "Synthetic-1.0", "rights": _RIGHTS,
        "purposes": ["engineering"], "audience": ["programme"], "granted_by": "rights-owner", "reviewer": "rights-reviewer",
        "issued_at": "2026-01-01T00:00:00Z", "expires_at": "2027-01-01T00:00:00Z",
    }


class Channel:
    def __init__(self, base: Path) -> None:
        self._key, self._last, self._notice = Ed25519PrivateKey.generate(), None, None
        public = self._key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.time, self.intake = utc_ms("2026-02-01T00:00:00Z") or 0, open_store(base / "research")
        self.store = open_release_store(
            dir=base / "release", watermark=base / "mark" / "release.json", channel="synthetic", exclusion=NONE, now=lambda: self.time,
            keyring={"test-key": {
                "identity": "release", "status": "active", "public_key": base64.urlsafe_b64encode(public).decode().rstrip("="),
                "not_before": "2026-01-01T00:00:00Z", "not_after": "2027-01-01T00:00:00Z",
            }},
        )

    def admit_all(self, texts: dict[str, str]) -> list[dict[str, Any]]:
        """texts: path -> text. Returns the admitted records in the order of the store."""
        import_export(store=self.intake, parse=parse, **bundle([{"path": p, "data": t} for p, t in texts.items()]))
        assert {c["citation"]["source_id"] for c in list_candidates(self.intake)} == set(map(key, texts))
        out = []
        for i, c in enumerate(list_candidates(self.intake), 1):
            grant = _grant(c["citation"]["source_id"])
            subject = admission_subject(candidate=c, grant=grant, framing=_FRAMING)
            decision = sample(
                "decision", subject={"kind": "evidence", "digest": digest(subject)}, decided_at="2026-01-20T00:00:00Z",
                expires_at="2026-06-01T00:00:00Z", decided_by={"id": "actor.reviewer", "role": "human-owner", "kind": "human"},
            )
            out.append(admit(
                simulated=True, candidate=c, grant=grant, framing=_FRAMING, decision=decision, decision_id=i, exclusion=NONE,
                resolve=lambda x: resolve_citation(self.intake, x), current=lambda x: current_candidate(self.intake, x), at="2026-02-01T00:00:00Z",
            ))
        return out

    def _seal(self, type: str, payload: Any) -> bytes:
        return seal_envelope(type=TYPES[type], payload=payload, key_id="test-key", sign=self._key.sign)

    def release(self, records: list[dict[str, Any]]) -> None:
        """Builds, signs and activates the next generation."""
        generation = (self._last["generation"] if self._last else 0) + 1
        r = build_release(
            simulated=True, channel="synthetic", generation=generation, previous=self._last, records=records, created_at=iso(self.time),
            expires_at=iso(self.time + 240 * HOUR), release_id=f"rel_synthetic-{generation}",
        )
        self._last = {"generation": generation, "manifest_sha256": digest(r["manifest"])}
        self.store.activate(envelope=self._seal("manifest", r["manifest"]), objects=r["objects"])

    def notice(self, *revoked: str) -> bytes:
        """The next signed notice, which revokes these record IDs."""
        add = {"records": [{"record_id": i, "reason_code": "incorrect"} for i in revoked]}
        n = build_notice(previous=self._notice, channel="synthetic", issued_at=iso(self.time), expires_at=iso(self.time + 47 * HOUR), add=add)
        self._notice = {"notice": n, "sha256": digest(n)}
        return self._seal("notice", n)

    def ready(self, texts: dict[str, str]) -> list[dict[str, Any]]:
        records = self.admit_all(texts)
        self.store.apply_notice(self.notice())
        self.release(records)
        return records
