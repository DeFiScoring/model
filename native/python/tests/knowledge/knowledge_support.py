"""A synthetic release channel: throw-away keys, candidates through the real intake, admissions, releases and notices. Test-only."""

from __future__ import annotations

import base64
import io
import json
import signal
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from legacy import ROOT

from dsi_intelligence.core.canonical import digest, sha256, u16
from dsi_intelligence.core.errors import DsiError, refuse
from dsi_intelligence.core.times import iso as long_iso
from dsi_intelligence.intake.importer import current_candidate, import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.parsers.index import parse_member
from dsi_intelligence.intake.store import Store, open_store
from dsi_intelligence.knowledge.release.envelope import TYPES, seal_envelope
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.record import admission_subject, admit
from dsi_intelligence.knowledge.release.store import ReleaseStore, open_release_store
from dsi_intelligence.knowledge.release.wire import build_notice, build_release

Record = dict[str, Any]
HOUR = 3_600_000
T0 = 1_769_904_000_000
AT = "2026-02-01T00:00:00Z"
USE = {"purpose": "engineering", "audience": "programme"}
NONE = exclusion_list(version="none")
THREE = [
    {"path": "a.md", "data": "Parent text about reserve factors."},
    {"path": "b.md", "data": "Child text derived from the parent."},
    {"path": "c.md", "data": "Unrelated text about liquidation."},
]
_FULL = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": False, "redistribution": False}


def iso(ms: int) -> str:
    return long_iso(ms).replace(".000Z", "Z")


def code(run: Callable[[], Any]) -> str | None:
    """The code of the refusal, or None. Any other error reaches the test."""
    try:
        run()
        return None
    except DsiError as e:
        return e.code


# Exports


def key(name: str) -> str:
    return f"src_{sha256(name)[:32]}"


def parse(*, name: str, bytes: bytes) -> Record:
    return {"ok": True, "result": parse_member(name=name, bytes=bytes)}


def make_export(members: Iterable[Record], *, id: str = "syn-1", at: str = "2026-01-10T00:00:00Z") -> Record:
    """members: [{path, data, source?, ...overrides}]. Gives the arguments of import_export() except the store."""
    files: dict[str, bytes] = {}
    listed = []
    for m in members:
        data = m["data"].encode() if isinstance(m["data"], str) else m["data"]
        files[m["path"]] = data
        listed.append({
            "bytes": len(data), "sha256": sha256(data), "source_key": key(m.get("source", m["path"])), "revision": f"rev_{sha256(data)[:8]}",
            "modified_at": "2026-01-09T00:00:00Z", "parent_key": None, "access_class": "programme-internal", "disposition": "import",
            "source_state": "proposed", **{k: v for k, v in m.items() if k not in ("data", "source")},
        })
    manifest = {
        "schema": "dsi.export-manifest.v1", "version": 1, "export_id": id, "exported_at": at, "exported_by": "synthetic-exporter", "members": listed,
    }
    return {"manifest_bytes": json.dumps(manifest).encode(), "files": files, "imported_at": max(at, "2026-01-11T00:00:00Z")}


def import_members(store: Store, members: Iterable[Record], **o: Any) -> Record:
    return import_export(store=store, parse=parse, **make_export(members, **o))


def make_zip(entries: Mapping[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def killed_writer(file: Path) -> None:
    """A process that is killed while it holds a store lock."""
    script = "import os, signal, sys\nfrom dsi_intelligence.core.lock import store_lock\nwith store_lock(sys.argv[1]):\n    os.kill(os.getpid(), signal.SIGKILL)"
    assert subprocess.run([sys.executable, "-c", script, str(file)]).returncode == -signal.SIGKILL


# Admissions


def grant_for(source_id: str, *, rights: Mapping[str, bool] | None = None, **over: Any) -> Record:
    return {
        "schema": "dsi.grant.v1", "grant_id": "grant-1", "source_id": source_id, "licence": "Synthetic-1.0", "rights": {**_FULL, **(rights or {})},
        "purposes": ["engineering"], "audience": ["programme"], "granted_by": "rights-owner", "reviewer": "rights-reviewer",
        "issued_at": "2026-01-01T00:00:00Z", "expires_at": "2027-01-01T00:00:00Z", **over,
    }


def framing_for(**over: Any) -> Record:
    return {
        "kind": "note", "title": "Synthetic passage", "depends_on": [], "confidence": "medium", "valid_from": "2026-01-01T00:00:00Z",
        "review_expires_at": "2026-12-01T00:00:00Z", "supersedes": [], **over,
    }


def decision_for(subject: Any, **over: Any) -> Record:
    return {
        "schema": "dsi.decision.v1", "id": "decision.one", "kind": "human-approval", "subject": {"kind": "evidence", "digest": digest(subject)},
        "outcome": "allow", "reason": "reviewed", "decided_by": {"id": "actor.reviewer", "role": "human-owner", "kind": "human"},
        "policy_digest": None, "evidence_ids": [], "decided_at": "2026-01-20T00:00:00Z", "expires_at": "2026-06-01T00:00:00Z", **over,
    }


def ports(store: Store) -> Record:
    return {"resolve": lambda x: resolve_citation(store, x), "current": lambda x: current_candidate(store, x)}


def admit_one(store: Store, c: Record, *, grant: Record | None = None, framing: Record | None = None, **o: Any) -> Record:
    """One admission in simulation, with a decision for exactly this subject unless another is given."""
    grant, framing = grant or grant_for(c["citation"]["source_id"]), framing or framing_for()
    given = {"decision_id": 1, "exclusion": NONE, "at": AT, "simulated": True, **ports(store), **o}
    given.setdefault("decision", decision_for(admission_subject(candidate=c, grant=grant, framing=framing)))
    return admit(candidate=c, grant=grant, framing=framing, **given)


def admit_all(store: Store, members: Sequence[Record], *, exclusion: Any = NONE, export_id: str = "syn-1") -> list[Record]:
    import_members(store, [{k: v for k, v in m.items() if k not in ("grant", "framing")} for m in members], id=export_id)
    of = {key(m.get("source", m["path"])): m for m in members}
    out = []
    for i, c in enumerate(list_candidates(store), 1):
        m, source = of.get(c["citation"]["source_id"], {}), c["citation"]["source_id"]
        out.append(admit_one(store, c, grant=grant_for(source, **m.get("grant", {})), framing=framing_for(**m.get("framing", {})), decision_id=i, exclusion=exclusion))
    return out


# Channel


def raw_public(private: Ed25519PrivateKey) -> str:
    return base64.urlsafe_b64encode(private.public_key().public_bytes_raw()).rstrip(b"=").decode()


class Channel:
    def __init__(self, base: Path, *, exclusion: Any = NONE, faults: Callable[[str], None] = lambda _: None, private: Ed25519PrivateKey | None = None) -> None:
        base.mkdir(parents=True, exist_ok=True)
        self.private = private or Ed25519PrivateKey.generate()
        self.base, self.exclusion, self.faults, self.time = base, exclusion, faults, T0
        self.signer: Record = {"key_id": "test-key", "sign": self.private.sign}
        self.keyring = {
            "test-key": {
                "identity": "release", "status": "active", "public_key": raw_public(self.private), "not_before": "2026-01-01T00:00:00Z",
                "not_after": "2027-01-01T00:00:00Z",
            },
        }
        self.last: Record | None = None
        self.last_notice: Record | None = None
        self.intake = open_store(base / "research")

    def open(self, **o: Any) -> ReleaseStore:
        given = {
            "dir": self.base / "release", "watermark": self.base / "mark" / "release.json", "keyring": self.keyring, "channel": "synthetic",
            "exclusion": self.exclusion, "now": lambda: self.time, "faults": self.faults, **o,
        }
        return open_release_store(**given)

    def release(self, records: Sequence[Record], *, generation: int | None = None, keep: bool = True, **o: Any) -> Record:
        """{envelope, objects}: the arguments of activate()."""
        generation = generation or (self.last["generation"] if self.last else 0) + 1
        built = build_release(
            simulated=True, channel="synthetic", generation=generation, previous=o.get("previous", self.last), records=records, created_at=iso(self.time),
            expires_at=iso(self.time + 240 * HOUR), release_id=f"rel_synthetic-{generation}",
        )
        if keep:
            self.last = {"generation": generation, "manifest_sha256": digest(built["manifest"])}
        return {"envelope": self.seal("manifest", built["manifest"]), "objects": built["objects"]}

    def notice(self, add: Any = None, **over: Any) -> bytes:
        given = {
            "previous": self.last_notice, "channel": "synthetic", "issued_at": iso(self.time), "expires_at": iso(self.time + 47 * HOUR),
            "add": {} if add is None else add, **over,
        }
        notice = build_notice(**given)
        self.last_notice = {"notice": notice, "sha256": digest(notice)}
        return self.seal("notice", notice)

    def seal(self, kind: str, payload: Any) -> bytes:
        return seal_envelope(type=TYPES[kind], payload=payload, **self.signer)

    def revoke(self, store: ReleaseStore, add: Record, **o: Any) -> Record:
        self.time += HOUR
        return store.apply_notice(self.notice(add, **o))

    def start(self, records: Sequence[Record]) -> ReleaseStore:
        """A ready store with one release of these records."""
        store = self.open()
        store.apply_notice(self.notice())
        store.activate(**self.release(records))
        return store

    def ready(self, members: Sequence[Record], **o: Any) -> tuple[ReleaseStore, list[Record]]:
        records = admit_all(self.intake, members, exclusion=self.exclusion, **o)
        return self.start(records), records


def starting_with(records: Sequence[Record], text: str) -> Record:
    return next(r for r in records if r["data"]["text"].startswith(text))


def family(ch: Channel) -> tuple[list[Record], Record, Record, Record]:
    """Records with b depending on a. Built by hand, because intake order follows opaque keys."""
    records = admit_all(ch.intake, THREE)
    a, b, c = (starting_with(records, x) for x in ("Parent", "Child", "Unrelated"))
    b["depends_on"] = [a["record_id"]]
    return records, a, b, c


def texts(store: ReleaseStore, **o: Any) -> list[str]:
    return sorted((p["text"] for p in store.view(**{**USE, **o})["passages"]), key=u16)


def reasons(store: ReleaseStore, **o: Any) -> list[str]:
    return [x["reason"] for x in store.view(**{**USE, **o})["excluded"]]


# Authority


def context(**over: Any) -> Record:
    return {
        "purpose": "delivery", "actor": "host-1", "task_id": "task.recovery", "issue": 47, "repo": "synthetic-owner/synthetic-repo", "revision": "a" * 40,
        "authors": ["host-1"], **over,
    }


class StandInLedger:
    """Stands in for the authority, which is not part of this package. It proves how this package asks, and nothing about the authority.

    An envelope is only good when approve() made it for exactly this request. standing() answers like the real ledger: None
    while an admission is recorded and nobody has withdrawn its reviewer.
    """

    def __init__(self) -> None:
        self._approved: dict[str, Record] = {}
        self._done: dict[str, Record] = {}
        self._withdrawn: set[str] = set()

    def approve(self, request: Record, *, by: str = "owner-1") -> Record:
        decision = decision_for(None, id=f"decision.n{len(self._approved) + 1}", decided_by={"id": by, "role": "human-owner", "kind": "human"})
        decision["subject"] = request["subject"]
        envelope = {"request": digest(request), "decision": decision}
        self._approved[digest(envelope)] = envelope
        return envelope

    def withdraw(self, reviewer: str) -> None:
        self._withdrawn.add(reviewer)

    def standing(self, request: Record) -> str | None:
        done = self._done.get(digest(request))
        if done is None:
            return "not_recorded"
        return "reviewer_withdrawn" if done["decided_by"]["id"] in self._withdrawn else None

    def run(self, service: Any, given: Record, envelope: Record, request: Record) -> Record:
        """service: {subject_of, admit, probe}. The service has to ask authenticate(), or nothing is recorded as signed."""
        good = self._approved.get(digest(envelope))
        if good is None or good["request"] != digest(request):
            return {"status": "refused", "code": "envelope_not_authorized"}
        asked = []

        def authenticate(shown: Any, asked_for: Record) -> Record:
            if asked_for["purpose"] != "knowledge_admit" or digest(shown) != digest(good) or digest(asked_for["subject"]) != request["input_digest"]:
                refuse("envelope_not_authorized")
            asked.append(True)
            return good["decision"]

        try:
            result = service.admit({**given, "decision": envelope, "authenticate": authenticate})
        except Exception as e:
            if asked and service.probe(given) == "done":
                self._done[digest(request)] = good["decision"]
                return {"status": "done"}
            return {"status": "refused", "code": getattr(e, "code", type(e).__name__)}
        assert asked, "the service did not ask who decided"
        self._done[digest(request)] = good["decision"]
        return {"status": "done", "result": result}


def request_for(service: Any, given: Record, ctx: Record) -> Record:
    """The request that a person approves. The real one comes from the adapter of the authority."""
    subject = digest(service.subject_of(given))
    return {
        "operation": "knowledge_admit", "audience": "knowledge", **ctx, "input_digest": subject, "patch_digest": None,
        "subject": {"kind": "evidence", "digest": subject}, "authors": service.authors_of(given),
    }


# The legacy reference


def node(script: str, given: Any) -> Any:
    """Runs a module of the legacy reference with JSON in and out. `given` and `load(file)` are defined for the script, and out(x) answers."""
    head = (
        'import { readFileSync } from "node:fs"; const { root, given } = JSON.parse(readFileSync(0, "utf8"));'
        "const load = (f) => import(`${root}/${f}.mjs`), out = (x) => process.stdout.write(JSON.stringify(x));"
        "const code = (fn) => { try { fn(); return null; } catch (e) { return e.code ?? e.name; } };\n"
    )
    r = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", head + script], input=json.dumps({"root": ROOT, "given": given}).encode(), capture_output=True,
    )
    assert r.returncode == 0, r.stderr.decode()[-2000:]
    return json.loads(r.stdout)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()
