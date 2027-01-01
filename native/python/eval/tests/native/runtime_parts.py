"""Asks parts of the Python runtime that no public command shows. It runs in a process of the runtime.

    PYTHONPATH=native/python PYTHON native/python/eval/tests/native/runtime_parts.py

This file is the only one here that imports the runtime. The evaluator starts it and never imports it. It speaks version 1
of the process protocol. `ask` prints citations and no text, no command makes a signed release, `memory.lookup` leaves the
text out, and no command packs passages for a model. Every key, approval and store is made up and is gone after the question.
"""

import os
import sys
import tempfile
from base64 import urlsafe_b64encode
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dsi_intelligence.assistant.code_index import load_index
from dsi_intelligence.assistant.evidence import create_git_evidence, git_citation
from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError, fail
from dsi_intelligence.core.git import list_tree, read_blobs
from dsi_intelligence.core.state import store_dir
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.core.wire import serve
from dsi_intelligence.intake.importer import current_candidate, import_export, list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.envelope import TYPES, seal_envelope
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.knowledge.release.record import admission_subject, admit
from dsi_intelligence.knowledge.release.store import open_release_store
from dsi_intelligence.knowledge.release.wire import build_notice, build_release
from dsi_intelligence.memory.admission import experience_subject
from dsi_intelligence.memory.store import open_memory
from dsi_intelligence.retrieval.code_pool import code_pool
from dsi_intelligence.retrieval.pack import pack_context

EARLIER, NOW, LATER = "2026-01-10T00:00:00Z", "2026-02-01T00:00:00Z", "2026-02-02T23:00:00Z"
FROM, UNTIL = "2026-01-01T00:00:00Z", "2027-01-01T00:00:00Z"
NONE = exclusion_list(version="marker-trial")  # it names nothing, so only the rules of the runtime protect


def clock():
    return utc_ms(NOW)


def approval(subject):
    return {
        "schema": "dsi.decision.v1", "id": "decision.trial", "kind": "human-approval", "outcome": "allow", "reason": "synthetic",
        "subject": {"kind": "evidence", "digest": digest(subject)}, "decided_by": {"id": "actor.reviewer", "role": "human-owner", "kind": "human"},
        "policy_digest": None, "evidence_ids": [], "decided_at": "2026-01-20T00:00:00Z", "expires_at": "2026-06-01T00:00:00Z",
    }  # fmt: skip


def unless_refused(step):
    """The result, or None when the runtime calls it evaluation material. Any other refusal ends the trial: it would look clean."""
    try:
        return step()
    except DsiError as error:
        if (error.kind, error.code) == ("refused", "evaluation_material"):
            return None
        raise


def files_of(value):
    entries = [e for e in list_tree(value["clone"], value["revision"]) if e.type == "blob"]
    blobs = read_blobs(value["clone"], [e.oid for e in entries])
    return [(e.path, e.oid, blobs[e.oid]) for e in entries]


def evidence(value):
    """What the plain word search of `ask --path` gives to the answer, for each question. The command prints only its citations."""
    source = create_git_evidence(clone=value["clone"], repo=value["name"], scope=value["scope"], now=NOW, limit=50)
    return [source.search(question=q, revision=value["revision"], release="none", as_of=NOW) for q in value["questions"]]


def release(value):
    """Every file through intake, admission, a signed release and its view. No approval is refused, so only the rules of the runtime protect."""
    with tempfile.TemporaryDirectory(prefix="dsi-release-") as made:
        base = Path(made).resolve()
        store = open_store(base / "research")
        for number, (path, _, data) in enumerate(files_of(value), 1):
            _import(store, number, path, data)
        records = [unless_refused(lambda c=c, i=i: _record(store, c, i)) for i, c in enumerate(list_candidates(store), 1)]
        return _view(base, [r for r in records if r is not None])


def _import(store, number, path, data):
    """One export for each file, because an export refuses two paths that differ in their capitals only."""
    member = {
        "path": path, "bytes": len(data), "sha256": sha256(data), "source_key": f"src_{sha256(path)[:32]}", "revision": f"rev_{sha256(data)[:8]}",
        "modified_at": EARLIER, "parent_key": None, "access_class": "public", "disposition": "import", "source_state": "proposed",
    }  # fmt: skip
    head = {"schema": "dsi.export-manifest.v1", "version": 1, "export_id": f"trial-{number}", "exported_at": EARLIER, "exported_by": "synthetic-exporter"}
    manifest = canonical({**head, "members": [member]}).encode()
    report = import_export(store=store, manifest_bytes=manifest, files={path: data}, imported_at="2026-01-11T00:00:00Z")
    if report["counts"]["candidate"] != 1:
        fail("failed", "trial_file_not_imported")


def _record(store, candidate, number):
    rights = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": False, "redistribution": False}
    grant = {
        "schema": "dsi.grant.v1", "grant_id": "grant-1", "source_id": candidate["citation"]["source_id"], "licence": "Synthetic-1.0", "rights": rights,
        "purposes": ["engineering"], "audience": ["programme"], "granted_by": "rights-owner", "reviewer": "rights-reviewer", "issued_at": FROM, "expires_at": UNTIL,
    }  # fmt: skip
    framing = {"kind": "note", "title": "Synthetic", "depends_on": [], "confidence": "medium", "valid_from": FROM, "review_expires_at": "2026-12-01T00:00:00Z", "supersedes": []}
    return admit(
        simulated=True, candidate=candidate, grant=grant, framing=framing, decision=approval(admission_subject(candidate=candidate, grant=grant, framing=framing)),
        decision_id=number, exclusion=NONE, resolve=lambda c: resolve_citation(store, c), current=lambda c: current_candidate(store, c), at=NOW,
    )  # fmt: skip


def _view(base, records):
    key = Ed25519PrivateKey.generate()
    public = urlsafe_b64encode(key.public_key().public_bytes_raw()).decode().rstrip("=")
    keyring = {"trial-key": {"identity": "release", "status": "active", "public_key": public, "not_before": FROM, "not_after": UNTIL}}
    store = open_release_store(dir=base / "release", watermark=base / "mark" / "release.json", keyring=keyring, channel="synthetic", exclusion=NONE, now=clock)
    signer = {"key_id": "trial-key", "sign": key.sign}
    store.apply_notice(seal_envelope(type=TYPES["notice"], payload=build_notice(channel="synthetic", issued_at=NOW, expires_at=LATER, add={}), **signer))
    made = build_release(
        simulated=True, channel="synthetic", generation=1, previous=None, records=records, created_at=NOW, expires_at="2026-02-11T00:00:00Z", release_id="rel_trial-1"
    )
    store.activate(envelope=seal_envelope(type=TYPES["manifest"], payload=made["manifest"], **signer), objects=made["objects"])
    return store.view(purpose="engineering", audience="programme")


def memory(value):
    """A finding about every file, with the file as its citation, admitted and looked up again. excluded_digests: what the evaluation owner names."""
    named = exclusion_list(version="marker-trial", digests=value.get("excluded_digests", ()))
    with tempfile.TemporaryDirectory(prefix="dsi-memory-") as made:
        base = Path(made).resolve()
        store = open_memory(
            attempts=base / "attempts", verified=base / "verified", watermarks=base / "marks", impact=create_impact_map(), exclusion=named, simulated=True,
            revocations=lambda: {"sequence": 1, "withdrawn": []}, now=clock,
        )  # fmt: skip
        for number, (path, blob, data) in enumerate(files_of(value), 1):
            lines = data.count(b"\n")
            citation = git_citation(repo=value["name"], commit=value["revision"], path=path, blob=blob, data=data, start_line=1, end_line=lines)
            finding = {"statement": data.decode(), "subject_digest": sha256(data), "severity": "low", "resolution": "fixed", "citations": [citation]}
            entry = {
                "schema": "dsi.experience.v1", "id": f"exp.trial-{number}", "kind": "review_finding", "task_id": "task.trial", "repo": value["name"],
                "proposed_by": {"id": "actor.writer", "role": "typescript-cloudflare-engineer", "kind": "model"}, "scope": ["src/"], "counterevidence": [], "valid_from": FROM,
                "review_expires_at": UNTIL, "supersedes": None, "parents": [], "body": finding,
            }  # fmt: skip
            unless_refused(lambda e=entry: store.admit(experience=e, decision=approval(experience_subject(e, [])), at=NOW))
        return store.lookup(repo=value["name"], as_of=NOW)


def passages(value):
    """Every passage that the retriever can find in the stored index of DSI_HOME."""
    index = load_index(store_dir("code-index", os.environ), value["name"], value["revision"], clone=value["clone"])["index"]

    def read(paths):
        blobs = read_blobs(value["clone"], [index["files"][p]["blob"] for p in paths])
        return {p: blobs[index["files"][p]["blob"]] for p in paths}

    return [{"id": c["id"], "text": c["text"]} for c in code_pool(index=index, read=read).chunks()]


def pack(value):
    return pack_context(query=value["query"], result=value["result"], budget_tokens=value["budget_tokens"])


COMMANDS = {
    "assistant.evidence": evidence, "knowledge.release": release, "engineering.memory": memory, "retrieval.passages": passages, "retrieval.pack": pack,
}  # fmt: skip


def answer(request):
    if request["command"] not in COMMANDS:
        fail("usage", "unknown_command")
    return COMMANDS[request["command"]](request["input"])


if __name__ == "__main__":
    serve(sys.stdin.buffer, sys.stdout.buffer, answer)
