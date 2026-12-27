"""One release scenario, run by the JavaScript reference or by the port, on stores in a directory. Test-only.

A scenario is {members, depends, steps}. Both sides sign with one key that is derived from a fixed text, and Ed25519
signatures are deterministic, so both have to write the same bytes. A run returns its state, so that the other side can
continue on the same directory.
"""

from __future__ import annotations

import base64
import random
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from knowledge.knowledge_support import USE, Channel, admit_all, b64, key, make_export, node

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release.corpus import corpus_manifest
from dsi_intelligence.knowledge.release.exclusion import exclusion_list

SEED = bytes.fromhex(sha256("synthetic release key of the parity tests"))
Scenario = dict[str, Any]


def private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(SEED)


_JS = """
const { createPrivateKey, createPublicKey, sign } = await import("node:crypto"), path = await import("node:path"), fs = await import("node:fs");
const { currentCandidate, importExport, listCandidates, resolveCitation } = await load("src/intake/importer"), { parseMember } = await load("src/intake/parsers/index");
const { openStore } = await load("src/intake/store"), { digest } = await load("src/lib/canonical"), { exclusionList } = await load("src/knowledge/release/exclusion");
const { sealEnvelope, TYPES } = await load("src/knowledge/release/envelope"), { admissionSubject, admit } = await load("src/knowledge/release/record");
const { openReleaseStore } = await load("src/knowledge/release/store"), { buildNotice, buildRelease } = await load("src/knowledge/release/wire"), { corpusManifest } = await load("src/knowledge/release/corpus");
const S = await load("test/knowledge/support/release"), H = 3600000, iso = (ms) => new Date(ms).toISOString().replace(".000Z", "Z"), NONE = exclusionList({ version: "none" });
const key = createPrivateKey({ key: Buffer.concat([Buffer.from("302e020100300506032b657004220420", "hex"), Buffer.from(given.seed, "hex")]), format: "der", type: "pkcs8" });
const signer = { key_id: "test-key", sign: (m) => sign(null, m, key) }, x = createPublicKey(key).export({ format: "jwk" }).x;
const keyring = { "test-key": { identity: "release", status: "active", public_key: x, not_before: "2026-01-01T00:00:00Z", not_after: "2027-01-01T00:00:00Z" } };
const answers = [];
for (const job of given.jobs) {
  const { base, scenario, steps } = job, state = job.state, intake = openStore(path.join(base, "research"));
  if (job.export) importExport({ store: intake, parse: (m) => ({ ok: true, result: parseMember(m) }), manifestBytes: Buffer.from(job.export.manifest, "base64"), files: new Map(Object.entries(job.export.files).map(([k, v]) => [k, new Uint8Array(Buffer.from(v, "base64"))])), imported_at: job.export.imported_at });
  const records = listCandidates(intake).map((candidate, i) => { const grant = S.grantFor(candidate.citation.source_id), framing = S.framingFor(); return admit({ simulated: true, candidate, grant, framing, decision: S.decisionFor(admissionSubject({ candidate, grant, framing })), decision_id: i + 1, exclusion: NONE, resolve: (c) => resolveCitation(intake, c), current: (c) => currentCandidate(intake, c), at: "2026-02-01T00:00:00Z" }); });
  for (const [child, parent] of scenario.depends) records[child].depends_on = [...new Set([...records[child].depends_on, records[parent].record_id])].sort();
  const open = (ids = []) => openReleaseStore({ dir: path.join(base, "release"), watermark: path.join(base, "mark", "release.json"), keyring, channel: "synthetic", exclusion: exclusionList({ version: "1", ids }), now: () => state.time });
  let store = open(); const id = (i) => records[i].record_id;
  const run = {
    time: (h) => { state.time += h * H; return null; },
    release: (members) => { const generation = (state.last?.generation ?? 0) + 1, { manifest, objects } = buildRelease({ simulated: true, channel: "synthetic", generation, previous: state.last, records: members.map((i) => records[i]), created_at: iso(state.time), expires_at: iso(state.time + 240 * H), release_id: `rel_synthetic-${generation}` }); const r = store.activate({ envelope: sealEnvelope({ type: TYPES.manifest, payload: manifest, ...signer }), objects }); state.last = { generation, manifest_sha256: digest(manifest) }; return r; },
    notice: (add, back) => { const notice = buildNotice({ previous: state.notice, channel: "synthetic", issued_at: iso(state.time), expires_at: iso(state.time + 47 * H), records, add: { ...(add.records ? { records: add.records.map((i) => ({ record_id: id(i), reason_code: "incorrect" })) } : {}), ...(add.sources ? { sources: add.sources.map((s) => ({ source_id: s, reason_code: "poisoned" })) } : {}), ...(add.generations ? { generations: add.generations.map((g) => ({ generation: g, reason_code: "other" })) } : {}) }, rollback_to: back ?? null }); const r = store.applyNotice(sealEnvelope({ type: TYPES.notice, payload: notice, ...signer })); state.notice = { notice, sha256: digest(notice) }; return r; },
    view: (o) => { const v = store.view({ purpose: "engineering", audience: "programme", ...o }); state.view = v; return [v, corpusManifest({ view: v }).digest]; },
    recheck: () => store.recheck(state.view, state.view.passages.map((p) => p.id)), exclude: (is) => { store = open(is.map(id)); return null; }, revoked: () => store.revoked(), status: () => store.status(),
  };
  const out = steps.map(([name, ...args]) => { try { return run[name](...args); } catch (e) { return { refused: e.code ?? e.name }; } });
  answers.push({ out, state, records });
}
out(answers);
"""


def by_legacy(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return node(_JS, {"seed": SEED.hex(), "jobs": [{**j, "base": str(j["base"])} for j in jobs]})


def job(base: Path, scenario: Scenario, steps: list[Any], state: Any = None) -> dict[str, Any]:
    """state: from an earlier run on the same directory. Without it the members are imported first."""
    base.mkdir(parents=True, exist_ok=True)
    made = {"base": base, "scenario": scenario, "steps": steps, "state": state or {"time": 1_769_904_000_000, "last": None, "notice": None, "view": None}}
    if state is None:
        e = make_export(scenario["members"])
        made["export"] = {"manifest": b64(e["manifest_bytes"]), "files": {k: b64(v) for k, v in e["files"].items()}, "imported_at": e["imported_at"]}
    return made


class _Run:
    """The same steps with the port."""

    def __init__(self, j: dict[str, Any]) -> None:
        self.ch = Channel(Path(j["base"]), private=private_key())
        self.state = j["state"]
        self.records = admit_all(self.ch.intake, j["scenario"]["members"])
        for child, parent in j["scenario"]["depends"]:
            r = self.records[child]
            r["depends_on"] = sorted({*r["depends_on"], self.records[parent]["record_id"]})
        self.ch.time, self.ch.last, self.ch.last_notice = self.state["time"], self.state["last"], self.state["notice"]
        self.exclude([])

    def _id(self, i: int) -> str:
        return self.records[i]["record_id"]

    def exclude(self, indexes: list[int]) -> None:
        self.store = self.ch.open(exclusion=exclusion_list(version="1", ids=[self._id(i) for i in indexes]))

    def time(self, hours: int) -> None:
        self.ch.time += hours * 3_600_000

    def release(self, indexes: list[int]) -> Any:
        before = self.ch.last
        try:
            return self.store.activate(**self.ch.release([self.records[i] for i in indexes]))
        except DsiError:
            self.ch.last = before
            raise

    def notice(self, add: dict[str, Any], back: Any = None) -> Any:
        given = {
            **({"records": [{"record_id": self._id(i), "reason_code": "incorrect"} for i in add["records"]]} if "records" in add else {}),
            **({"sources": [{"source_id": s, "reason_code": "poisoned"} for s in add["sources"]]} if "sources" in add else {}),
            **({"generations": [{"generation": g, "reason_code": "other"} for g in add["generations"]]} if "generations" in add else {}),
        }
        before = self.ch.last_notice
        try:
            return self.store.apply_notice(self.ch.notice(given, records=self.records, rollback_to=back))
        except DsiError:
            self.ch.last_notice = before
            raise

    def view(self, o: dict[str, Any]) -> Any:
        v = self.store.view(**{**USE, **o})
        self.state["view"] = v
        return [v, corpus_manifest(view=v)["digest"]]

    def recheck(self) -> Any:
        v = self.state["view"]
        if v is None:
            return {"refused": "TypeError"}  # no earlier view: the scenario asked for nothing
        return self.store.recheck(v, [p["id"] for p in v["passages"]])

    def revoked(self) -> Any:
        return self.store.revoked()

    def status(self) -> Any:
        return self.store.status()


def by_port(j: dict[str, Any]) -> dict[str, Any]:
    run, out = _Run(j), []
    for name, *args in j["steps"]:
        try:
            out.append(getattr(run, name)(*args))
        except DsiError as e:
            out.append({"refused": e.code})
    state = {"time": run.ch.time, "last": run.ch.last, "notice": run.ch.last_notice, "view": run.state["view"]}
    return {"out": out, "state": state, "records": run.records}


def files_of(base: Path) -> dict[str, bytes]:
    """Every file of the release store and its watermark, except locks and what an activation left in staging."""
    return {
        str(f.relative_to(base)): f.read_bytes() for d in ("release", "mark") for f in sorted((base / d).rglob("*"))
        if f.is_file() and f.suffix != ".lockdb" and "staging" not in f.parts
    }


def random_scenario(r: random.Random) -> Scenario:
    n = r.randint(3, 7)
    names = [f"m{i}.md" for i in range(n)]
    members: list[dict[str, Any]] = []
    for i, name in enumerate(names):
        parent = {"parent_key": key(names[r.randrange(i)])} if i and r.random() < 0.3 else {}
        members.append({"path": name, "data": f"Synthetic {i} \u00e9\U0001f600 text {r.randrange(9)}.", "family": f"f{r.randrange(3)}", **parent})
    depends = [[child, r.randrange(child)] for child in range(1, n) for _ in range(r.randrange(3))]
    # With every dependency inside, or the release would be refused each time.
    above: dict[int, set[int]] = {}
    for i in range(n):
        above[i] = {i}.union(*(above[p] for c, p in depends if c == i))

    def some() -> list[int]:
        return sorted(set().union(*(above[i] for i in r.sample(range(n), r.randint(1, n)))))

    steps: list[Any] = [["notice", {}], ["release", list(range(n))], ["view", {}]]
    for _ in range(r.randint(4, 9)):
        steps.append(["time", r.choice([1, 1, 2, 5])])
        kind = r.random()
        if kind < 0.35:
            steps.append(["notice", {"records": r.sample(range(n), r.randint(1, 2))}])
        elif kind < 0.5:
            steps.append(["notice", {"sources": [key(r.choice(names))]}])
        elif kind < 0.6:
            steps.append(["notice", {"generations": [r.randint(1, 3)]}])
        elif kind < 0.7:
            steps.append(["exclude", r.sample(range(n), 1)])
        else:
            steps.append(["release", some()])
        steps += [["recheck"], ["view", r.choice([{}, {}, {"use": "training"}, {"audience": "public"}])], ["revoked"]]
    return {"members": members, "depends": depends, "steps": [*steps, ["status"]]}


def decode_payload(envelope: dict[str, Any]) -> bytes:
    s = envelope["payload"]
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


__all__ = ["by_legacy", "by_port", "decode_payload", "digest", "files_of", "job", "private_key", "random_scenario"]
