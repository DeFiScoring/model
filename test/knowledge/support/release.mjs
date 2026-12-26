// A synthetic release channel: throw-away key, candidates through the real intake, admissions, releases and notices.
import { generateKeyPairSync, sign } from "node:crypto";
import path from "node:path";
import { currentCandidate, importExport, listCandidates, resolveCitation } from "../../../src/intake/importer.mjs";
import { parseMember } from "../../../src/intake/parsers/index.mjs";
import { openStore } from "../../../src/intake/store.mjs";
import { digest } from "../../../src/lib/canonical.mjs";
import { exclusionList } from "../../../src/knowledge/release/exclusion.mjs";
import { sealEnvelope, TYPES } from "../../../src/knowledge/release/envelope.mjs";
import { admissionSubject, admit } from "../../../src/knowledge/release/record.mjs";
import { openReleaseStore } from "../../../src/knowledge/release/store.mjs";
import { buildNotice, buildRelease } from "../../../src/knowledge/release/wire.mjs";
import { sha256 } from "../../../src/lib/canonical.mjs";
import { makeExport, tmpStore } from "../../intake/support/export.mjs";

export const T0 = Date.parse("2026-02-01T00:00:00Z");
export const iso = (ms) => new Date(ms).toISOString().replace(".000Z", "Z");
const HOUR = 3_600_000;
const FULL = { storage: true, indexing: true, rag: true, embedding: true, training: false, redistribution: false };

export const grantFor = (source_id, over = {}) => ({ schema: "dsi.grant.v1", grant_id: "grant-1", source_id, licence: "Synthetic-1.0", rights: { ...FULL, ...over.rights }, purposes: ["engineering"], audience: ["programme"], granted_by: "rights-owner", reviewer: "rights-reviewer", issued_at: "2026-01-01T00:00:00Z", expires_at: "2027-01-01T00:00:00Z", ...Object.fromEntries(Object.entries(over).filter(([k]) => k !== "rights")) });
export const framingFor = (over = {}) => ({ kind: "note", title: "Synthetic passage", depends_on: [], confidence: "medium", valid_from: "2026-01-01T00:00:00Z", review_expires_at: "2026-12-01T00:00:00Z", supersedes: [], ...over });
export const decisionFor = (subject, over = {}) => ({ schema: "dsi.decision.v1", id: "decision.one", kind: "human-approval", subject: { kind: "evidence", digest: digest(subject) }, outcome: "allow", reason: "reviewed", decided_by: { id: "actor.reviewer", role: "human-owner", kind: "human" }, policy_digest: null, evidence_ids: [], decided_at: "2026-01-20T00:00:00Z", expires_at: "2026-06-01T00:00:00Z", ...over });

export function admitAll(store, members, { exclusion = exclusionList({ version: "none" }), exportId = "syn-1" } = {}) {
  const parse = (m) => ({ ok: true, result: parseMember(m) });
  importExport({ store, parse, ...makeExport(members.map(({ grant: _g, framing: _f, ...m }) => m), { id: exportId }) });
  const out = [];
  for (const [i, c] of listCandidates(store).entries()) {
    const m = members.find((x) => c.citation.source_id === `src_${sha256(x.source ?? x.path).slice(0, 32)}`) ?? {};
    const grant = grantFor(c.citation.source_id, m.grant), framing = framingFor(typeof m.framing === "function" ? m.framing(out) : m.framing);
    out.push(admit({ candidate: c, grant, framing, decision: decisionFor(admissionSubject({ candidate: c, grant, framing })), decision_id: i + 1, exclusion, resolve: (x) => resolveCitation(store, x), current: (x) => currentCandidate(store, x), at: "2026-02-01T00:00:00Z" }));
  }
  return out;
}

export function channel(t, { exclusion = exclusionList({ version: "none" }), faults } = {}) {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519"), base = tmpStore(t);
  const signer = { key_id: "test-key", sign: (m) => sign(null, m, privateKey) };
  const keyring = { "test-key": { identity: "release", status: "active", public_key: publicKey.export({ format: "jwk" }).x, not_before: "2026-01-01T00:00:00Z", not_after: "2027-01-01T00:00:00Z" } };
  const x = {
    time: T0, base, keyring, signer, last: null, lastNotice: null, intake: openStore(path.join(base, "research")),
    open: (o = {}) => openReleaseStore({ dir: path.join(base, "release"), watermark: path.join(base, "mark", "release.json"), keyring, channel: "synthetic", exclusion, now: () => x.time, faults, ...o }),
    release(records, { generation = (x.last?.generation ?? 0) + 1, previous = x.last, seal = signer, keep = true } = {}) {
      const { manifest, objects } = buildRelease({ simulated: true, channel: "synthetic", generation, previous, records, created_at: iso(x.time), expires_at: iso(x.time + 240 * HOUR), release_id: `rel_synthetic-${generation}` });
      if (keep) x.last = { generation, manifest_sha256: digest(manifest) };
      return { manifest, objects, envelope: sealEnvelope({ type: TYPES.manifest, payload: manifest, ...seal }) };
    },
    notice(add = {}, over = {}) {
      const notice = buildNotice({ previous: x.lastNotice, channel: "synthetic", issued_at: iso(x.time), expires_at: iso(x.time + 47 * HOUR), add, ...over });
      x.lastNotice = { notice, sha256: digest(notice) };
      return sealEnvelope({ type: TYPES.notice, payload: notice, ...signer });
    },
    /** A ready store with one release of these members. */
    ready(members, o) {
      const records = admitAll(x.intake, members, { exclusion, ...o }), store = x.open();
      store.applyNotice(x.notice());
      store.activate(x.release(records));
      return { store, records };
    },
  };
  return x;
}
export const USE = Object.freeze({ purpose: "engineering", audience: "programme" });
/** ledger.standing() comes with #62. Before that, the ledger can only say what was recorded, and not what was withdrawn later. */
export const standing = (ledger, request) => (typeof ledger.standing === "function" ? ledger.standing(request) : ledger.outcome(request)?.status === "done" ? null : "not_recorded");
