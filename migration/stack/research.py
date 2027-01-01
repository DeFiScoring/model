"""Makes a signed synthetic research release with the installed Python part. It runs with the interpreter of that part.

research.py FOLDER make ACCESS_CLASS TEXT... prints the ID of the release and writes FOLDER/knowledge.json.
research.py FOLDER revoke withdraws every passage of that release. The key is for this folder only and signs nothing else.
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
NOW = int(time.time())
USE = {"purpose": "engineering", "audience": "programme"}


def at(hours: int) -> str:
    return datetime.fromtimestamp(NOW + hours * HOUR, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Channel:
    """One signed release channel in a folder."""

    def __init__(self, folder: Path) -> None:
        self.file = folder / "signer.json"
        kept = json.loads(self.file.read_text()) if self.file.exists() else {"key": Ed25519PrivateKey.generate().private_bytes_raw().hex(), "last": None}
        self.last, self.records = kept["last"], kept.get("records", [])
        self.key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(kept["key"]))
        public = base64.urlsafe_b64encode(self.key.public_key().public_bytes_raw()).rstrip(b"=").decode()
        keyring = {"k": {"identity": "release", "status": "active", "public_key": public, "not_before": at(-100), "not_after": at(1000)}}
        place = {"dir": str(folder / "release"), "watermark": str(folder / "mark/release.json"), "keyring": keyring, "channel": "synthetic"}
        self.store = open_release_store(**place, exclusion=exclusion_list(version="none"), now=lambda: NOW * 1000)
        (folder / "knowledge.json").write_text(json.dumps({**place, **USE}))

    def seal(self, kind: str, payload: Any) -> bytes:
        sealed: bytes = seal_envelope(type=TYPES[kind], payload=payload, key_id="k", sign=self.key.sign)
        return sealed

    def notice(self, add: Any) -> None:
        notice = build_notice(previous=self.last, channel="synthetic", issued_at=at(0), expires_at=at(24), add=add)
        self.store.apply_notice(self.seal("notice", notice))
        self.last = {"notice": notice, "sha256": digest(notice)}

    def release(self, records: list[Any]) -> None:
        times = {"created_at": at(0), "expires_at": at(200)}
        built = build_release(simulated=True, channel="synthetic", generation=1, previous=None, records=records, release_id="rel_synthetic-1", **times)
        self.store.activate(envelope=self.seal("manifest", built["manifest"]), objects=built["objects"])
        self.records = [r["record_id"] for r in records]

    def close(self) -> str:
        self.file.write_text(json.dumps({"key": self.key.private_bytes_raw().hex(), "last": self.last, "records": self.records}))
        return str(release_id(self.store.view(**USE)["release"]))


def admitted(folder: Path, access_class: str, notes: list[str], *, purposes: tuple[str, ...] = ("engineering",)) -> list[Any]:
    """Imports the notes, and admits every passage with a synthetic licence and decision."""
    files = {f"note{n}.md": text.encode() for n, text in enumerate(notes)}
    common = {"revision": "rev_1", "modified_at": at(-72), "parent_key": None, "access_class": access_class, "disposition": "import", "source_state": "proposed"}
    members = [{"path": p, "bytes": len(b), "sha256": sha256(b), "source_key": f"src_{sha256(p.encode())[:32]}", **common} for p, b in files.items()]
    manifest = {"schema": "dsi.export-manifest.v1", "version": 1, "export_id": "syn-1", "exported_at": at(-48), "exported_by": "synthetic", "members": members}
    store = open_store(folder / "research")

    def parse(*, name: str, bytes: bytes) -> dict[str, Any]:
        return {"ok": True, "result": parse_member(name=name, bytes=bytes)}

    import_export(store=store, parse=parse, manifest_bytes=json.dumps(manifest).encode(), files=files, imported_at=at(-47))
    records = []
    for number, candidate in enumerate(list_candidates(store), 1):
        rights = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": False, "redistribution": False}
        grant = {"schema": "dsi.grant.v1", "grant_id": f"grant-{number}", "source_id": candidate["citation"]["source_id"], "licence": "Synthetic-1.0"}
        grant |= {"rights": rights, "purposes": list(purposes), "audience": [USE["audience"]], "granted_by": "owner", "reviewer": "reviewer"}
        grant |= {"issued_at": at(-100), "expires_at": at(1000)}
        framing = {"kind": "note", "title": "Synthetic", "depends_on": [], "confidence": "medium", "valid_from": at(-100), "supersedes": []}
        framing["review_expires_at"] = at(1000)
        subject: Any = {"kind": "evidence", "digest": digest(admission_subject(candidate=candidate, grant=grant, framing=framing))}
        decision: dict[str, Any] = {"schema": "dsi.decision.v1", "id": f"decision.n{number}", "kind": "human-approval", "subject": subject, "outcome": "allow"}
        decision |= {"reason": "reviewed", "decided_by": {"id": "actor.reviewer", "role": "human-owner", "kind": "human"}, "policy_digest": None}
        decision |= {"evidence_ids": [], "decided_at": at(-24), "expires_at": at(500)}
        given = {"decision": decision, "decision_id": number, "exclusion": exclusion_list(version="none"), "at": at(-1), "simulated": True}
        ports = {"resolve": lambda x: resolve_citation(store, x), "current": lambda x: current_candidate(store, x)}
        records.append(admit(candidate=candidate, grant=grant, framing=framing, **given, **ports))
    return records


def main(folder: Path, action: str, *more: str) -> None:
    channel = Channel(folder)
    if action == "make":
        channel.notice({})
        channel.release(admitted(folder, more[0], list(more[1:])))
    elif action == "revoke":
        channel.notice({"records": [{"record_id": r, "reason_code": "incorrect"} for r in channel.records]})
    else:
        raise SystemExit("make or revoke")
    print(channel.close())


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
