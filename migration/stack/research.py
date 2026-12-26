"""Makes a signed synthetic research release with the installed Python part. It runs with the interpreter of that part.

research.py FOLDER ACCESS_CLASS TEXT prints the ID of the release and writes FOLDER/knowledge.json. The key is thrown away.
"""

import base64
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.intake.importer import current_candidate, import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.parsers.index import parse_member
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.envelope import TYPES, seal_envelope
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.record import admission_subject, admit
from dsi_intelligence.knowledge.release.store import open_release_store
from dsi_intelligence.knowledge.release.wire import build_notice, build_release

HOUR = 3600
USE = {"purpose": "engineering", "audience": "programme"}


def main(folder: Path, access_class: str, note: str) -> None:
    now = int(time.time())

    def at(hours: int) -> str:
        return datetime.fromtimestamp(now + hours * HOUR, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    data, none = note.encode(), exclusion_list(version="none")
    member = {
        "path": "note.md",
        "bytes": len(data),
        "sha256": sha256(data),
        "source_key": f"src_{sha256(b'note.md')[:32]}",
        "revision": "rev_1",
        "modified_at": at(-72),
        "parent_key": None,
        "access_class": access_class,
        "disposition": "import",
        "source_state": "proposed",
    }
    manifest = {"schema": "dsi.export-manifest.v1", "version": 1, "export_id": "syn-1", "exported_at": at(-48), "exported_by": "synthetic", "members": [member]}
    store = open_store(folder / "research")

    def parse(*, name: str, bytes: bytes) -> dict[str, Any]:
        return {"ok": True, "result": parse_member(name=name, bytes=bytes)}

    import_export(store=store, parse=parse, manifest_bytes=json.dumps(manifest).encode(), files={"note.md": data}, imported_at=at(-47))
    records = []
    for number, candidate in enumerate(list_candidates(store), 1):
        rights = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": False, "redistribution": False}
        grant = {"schema": "dsi.grant.v1", "grant_id": "grant-1", "source_id": candidate["citation"]["source_id"], "licence": "Synthetic-1.0", "rights": rights}
        grant |= {"purposes": [USE["purpose"]], "audience": [USE["audience"]], "granted_by": "owner", "reviewer": "reviewer"}
        grant |= {"issued_at": at(-100), "expires_at": at(1000)}
        framing = {"kind": "note", "title": "Synthetic", "depends_on": [], "confidence": "medium", "valid_from": at(-100), "supersedes": []}
        framing["review_expires_at"] = at(1000)
        subject: Any = {"kind": "evidence", "digest": digest(admission_subject(candidate=candidate, grant=grant, framing=framing))}
        decision: dict[str, Any] = {"schema": "dsi.decision.v1", "id": "decision.one", "kind": "human-approval", "subject": subject, "outcome": "allow", "reason": "reviewed"}
        decision |= {"decided_by": {"id": "actor.reviewer", "role": "human-owner", "kind": "human"}, "policy_digest": None, "evidence_ids": []}
        decision |= {"decided_at": at(-24), "expires_at": at(500)}
        given = {"decision": decision, "decision_id": number, "exclusion": none, "at": at(-1), "simulated": True}
        ports = {"resolve": lambda x: resolve_citation(store, x), "current": lambda x: current_candidate(store, x)}
        records.append(admit(candidate=candidate, grant=grant, framing=framing, **given, **ports))
    key = Ed25519PrivateKey.generate()
    public = base64.urlsafe_b64encode(key.public_key().public_bytes_raw()).rstrip(b"=").decode()
    keyring = {"k": {"identity": "release", "status": "active", "public_key": public, "not_before": at(-100), "not_after": at(1000)}}
    place = {"dir": str(folder / "release"), "watermark": str(folder / "mark/release.json"), "keyring": keyring, "channel": "synthetic"}
    released = open_release_store(**place, exclusion=none, now=lambda: now * 1000)

    def seal(kind: str, payload: Any) -> bytes:
        sealed: bytes = seal_envelope(type=TYPES[kind], payload=payload, key_id="k", sign=key.sign)
        return sealed

    released.apply_notice(seal("notice", build_notice(previous=None, channel="synthetic", issued_at=at(0), expires_at=at(24), add={})))
    times = {"created_at": at(0), "expires_at": at(200)}
    built = build_release(simulated=True, channel="synthetic", generation=1, previous=None, records=records, release_id="rel_synthetic-1", **times)
    released.activate(envelope=seal("manifest", built["manifest"]), objects=built["objects"])
    (folder / "knowledge.json").write_text(json.dumps({**place, **USE}))
    print(release_id(released.view(**USE)["release"]))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
