import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createAdmission } from "../../src/authority/adapters.mjs";
import { currentCandidate, importExport, listCandidates, resolveCitation } from "../../src/intake/importer.mjs";
import { parseMember } from "../../src/intake/parsers/index.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { decisionVersion, loggedAdmission, openAdmissionLog } from "../../src/knowledge/release/admissions.mjs";
import * as command from "../../src/knowledge/release/command.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { buildProvenRelease, unprovenAdmissions } from "../../src/knowledge/release/gate.mjs";
import { prepareRelease, releasable, rightsReport } from "../../src/knowledge/release/prepare.mjs";
import { admissionSubject, admit, recordId } from "../../src/knowledge/release/record.mjs";
import { context, world } from "../authority/fixtures/kit.mjs";
import { makeExport } from "../intake/support/export.mjs";
import { channel, decisionFor, framingFor, grantFor, USE, standing } from "./support/release.mjs";

const AT = "2026-02-01T00:00:00Z", NONE = exclusionList({ version: "none" }), parse = (m) => ({ ok: true, result: parseMember(m) });
function desk(t, members = [{ path: "a.md", data: "Bridges can halt." }, { path: "b.md", data: "Prices can be stale." }]) {
  const { intake, base } = channel(t), log = openAdmissionLog({ dir: path.join(base, "admissions"), watermark: path.join(base, "marks", "admissions.json") });
  importExport({ store: intake, parse, ...makeExport(members) });
  const candidates = () => listCandidates(intake), all = { grants: candidates().map((c) => grantFor(c.citation.source_id)), framings: Object.fromEntries(candidates().map((c) => [recordId(c), framingFor()])) };
  const prepare = (o = {}) => prepareRelease({ candidates: candidates(), ...all, exclusion: NONE, log, at: AT, ...o });
  const input = (c, o = {}) => ({ candidate: c, grant: grantFor(c.citation.source_id), framing: framingFor(), exclusion: NONE, resolve: (x) => resolveCitation(intake, x), current: (x) => currentCandidate(intake, x), at: AT, ...o });
  return { intake, base, log, candidates, all, prepare, input };
}
/** The authority with test identities. */
function office(t, log) {
  const w = world(t, { start: Date.parse(AT) }), { authors, ...ctx } = context({ purpose: "delivery" }), gate = createAdmission({ ledger: w.ledger, ...loggedAdmission(log) }), full = (x) => ({ ...x, context: ctx, authors });
  return { ...w, ctx, gate, full, admit: async (x, envelope) => gate.admit(full(x), envelope ?? w.approve(gate.requestFor(full(x), ctx)), ctx), port: () => ({ standing: (r) => standing(w.ledger, r), admissionOf: log.port() }) };
}

test("a file that can be read has no right to any use until someone grants it", (t) => {
  const { candidates } = desk(t, [{ path: "a.md", data: "Text.", attribution: { author: null, publisher: null, published_at: null, licence: "MIT" } }]), cs = candidates(), id = cs[0].citation.source_id, of = (grants, at = AT) => rightsReport({ candidates: cs, grants, ...USE, at }).lines[0];
  assert.deepEqual([of([]).readable, of([]).stated_licence, new Set(Object.values(of([]).uses))], [true, "MIT", new Set(["unknown"])]);
  assert.deepEqual(of([grantFor(id, { rights: { embedding: false } })]).uses, { storage: "granted", indexing: "granted", rag: "granted", embedding: "refused", training: "refused", redistribution: "refused" });
  assert.equal(of([grantFor(id)], "2030-01-01T00:00:00Z").uses.rag, "expired"); const bad = of([{ ...grantFor(id), licence: "unknown" }]); assert.deepEqual([bad.invalid_grants, bad.uses.rag], [1, "unknown"]); assert.equal(of([grantFor(`src_${"0".repeat(32)}`)]).uses.rag, "unknown");
});
test("the worklist says what each passage still needs", (t) => {
  const { prepare, candidates, all } = desk(t), [c] = candidates(), id = recordId(c), of = (o) => prepare(o).lines.find((l) => l.record_id === id);
  assert.equal(of({}).status, "needs_decision"); assert.deepEqual(of({ grants: [], framings: {} }).blockers, ["no_grant", "no_framing"]); assert.deepEqual(of({ grants: [...all.grants, { ...grantFor(c.citation.source_id), grant_id: "grant-2" }] }).blockers, ["several_grants"]);
  assert.deepEqual(of({ grants: [grantFor(c.citation.source_id, { rights: { storage: false, indexing: false, rag: false, embedding: false } })] }).blockers, ["storage_not_granted"]); assert.deepEqual(of({ at: "2030-01-01T00:00:00Z" }).blockers, ["grant_not_in_force", "review_expired"]); assert.deepEqual(of({ framings: { [id]: { ...framingFor(), note: "x" } } }).blockers, ["framing_malformed"]);
  const held = of({ exclusion: exclusionList({ version: "x", ids: [c.candidate_id] }) }); assert.deepEqual(held.blockers, ["evaluation_material"]); assert.ok(!("source_id" in held)); assert.deepEqual(prepare({ exclusion: null }).counts, { blocked: 2 }); assert.ok(!JSON.stringify(prepare()).includes("Bridges"));
});
test("a decision for the old subject admits nothing and is named as such", async (t) => {
  const { prepare, candidates, input, log } = desk(t), [c] = candidates(), x = input(c), o = office(t, log);
  const old = { schema: "dsi.admission-subject.v1", candidate_id: c.candidate_id, citation: c.citation, passage_digest: c.passage_digest, source_state: c.source_state, access_class: c.access_class, lineage: c.lineage, grant: digest(x.grant), framing: x.framing }, v1 = decisionFor(old), v2 = decisionFor(admissionSubject(x));
  assert.deepEqual([decisionVersion(v1, x), decisionVersion(v2, x), decisionVersion(decisionFor({ a: 1 }), x), decisionVersion(null, x)], ["v1", "v2", null, null]);
  assert.throws(() => admit({ ...x, simulated: true, decision: v1, decision_id: 1 }), { code: "not_admitted" }); assert.equal(admit({ ...x, simulated: true, decision: v2, decision_id: 1 }).record_id, recordId(c));
  assert.equal(prepare({ decisions: [v1] }).lines.find((l) => l.record_id === recordId(c)).reason, "decision_for_old_subject");
  const r = o.gate.requestFor(o.full(x), o.ctx), envelope = o.approve({ ...r, input_digest: digest(old), subject: { kind: "evidence", digest: digest(old) } }); assert.equal((await o.admit(x, envelope)).status, "refused"); assert.equal(log.entries().length, 0);
});
test("admissions through the authority are logged, prove the release and end when the source changes", async (t) => {
  const { prepare, candidates, input, log, intake, all } = desk(t), o = office(t, log), cs = candidates();
  for (const c of cs) assert.equal((await o.admit(input(c))).status, "done"); const w = prepare(); assert.deepEqual([w.counts, w.propose_withdrawal], [{ admitted: 2 }, []]); assert.deepEqual(log.entries().map((e) => e.decision_id), [1, 2]);
  const release = { channel: "synthetic", generation: 1, previous: null, created_at: AT, expires_at: "2026-02-05T00:00:00Z", release_id: "rel_synthetic-1" }; assert.equal(buildProvenRelease({ ...release, records: releasable(w, log), ...o.port() }).objects.size, 2);
  const forged = { ...log.records()[0], provenance: { ...log.records()[0].provenance, decision_id: 2 } }; assert.equal(unprovenAdmissions([forged], o.port())[0].reason, "other_decision");
  importExport({ store: intake, parse, ...makeExport([{ path: "a.md", data: "Bridges can halt for hours." }], { id: "syn-2", at: "2026-01-12T00:00:00Z" }) }); const after = prepare(); assert.deepEqual(after.propose_withdrawal.map((x) => x.reason), ["passage_not_current"]); assert.equal(releasable(after, log).length, 1);
  assert.deepEqual(prepare({ grants: all.grants.filter((g) => g.source_id !== cs.find((c) => c.text.startsWith("Prices")).citation.source_id) }).propose_withdrawal.map((x) => x.reason).sort(), ["no_grant", "passage_not_current"].sort());
  const other = prepare({ framings: Object.fromEntries(Object.keys(all.framings).map((k) => [k, framingFor({ title: "New title" })])) }); assert.ok(other.lines.some((l) => l.reason === "changed_since_admission"));
});
test("a crash after the log entry does not lose the admission", async (t) => {
  const { candidates, input, log } = desk(t), w = world(t, { start: Date.parse(AT) }), { authors, ...ctx } = context({ purpose: "delivery" }), parts = loggedAdmission(log);
  const gate = createAdmission({ ledger: w.ledger, ...parts, admit: (x) => { parts.admit(x); throw new Error("killed"); } }), x = { ...input(candidates()[0]), context: ctx, authors }; const r = await gate.admit(x, w.approve(gate.requestFor(x, ctx)), ctx).catch((e) => ({ status: e.message }));
  assert.equal(log.entries().length, 1); assert.deepEqual(unprovenAdmissions(log.records(), { standing: (q) => standing(w.ledger, q), admissionOf: log.port() }), [], r.status); assert.throws(() => log.add({ record: log.records()[0], context: ctx }), { code: "admission_number_taken" });
});
test("the command prints counts, keeps the list private and blocks everything without the exclusion list", async (t) => {
  const { base } = desk(t), file = path.join(base, "in.json"), run = async (input) => { fs.writeFileSync(file, JSON.stringify(input)); const out = []; const code = await command.run(["prepare", file, "--at", AT], { env: { DSI_HOME: base }, out: (s) => out.push(s) }); return { code, report: JSON.parse(out.join("")) }; };
  const r = await run({ ...USE }); assert.equal(r.code, 1); assert.deepEqual(r.report.blockers, { evaluation_material: 2 }); assert.ok(r.report.exclusion.startsWith("missing"));
  assert.deepEqual((await run({ ...USE, exclusion: { version: "x" } })).report.blockers, { no_grant: 2, no_framing: 2 }); assert.deepEqual((await run({ ...USE })).report.rights.training, { unknown: 2 }); assert.ok(fs.existsSync(path.join(base, "research", "release-worklist.json")));
  await assert.rejects(run({ ...USE, key: 1 }), { code: "invalid_arguments" }); await assert.rejects(command.run(["prepare", file], {}), { code: "invalid_arguments" });
});
test("an admission ends with its review date, and one that fits the source again counts again", async (t) => {
  const { prepare, candidates, input, log, all } = desk(t), o = office(t, log), c = candidates()[0], id = recordId(c), of = (w) => w.lines.find((l) => l.record_id === id), other = framingFor({ title: "New title" }), swapped = { framings: { ...all.framings, [id]: other } };
  await o.admit(input(c)); await o.admit(input(c, { framing: other })); assert.equal(log.entries().length, 2);
  for (const [w, title] of [[prepare(), framingFor().title], [prepare(swapped), "New title"]]) { assert.equal(of(w).status, "admitted"); assert.deepEqual(releasable(w, log).map((r) => r.title), [title]); }
  const late = framingFor({ review_expires_at: AT }), w = prepare({ framings: { ...all.framings, [id]: late } }); assert.deepEqual(of(w).blockers, ["review_expired"]); assert.deepEqual(w.propose_withdrawal.map((x) => x.reason), ["review_expired"]);
});
test("a decision that the caller wrote admits nothing, and the exporter cannot be the one who checked the rights", async (t) => {
  const { prepare, candidates, input, log } = desk(t), [c] = candidates(), x = input(c), id = recordId(c), decision = decisionFor(admissionSubject(x)), own = { ...x.grant, reviewer: " Synthetic-Exporter" }, y = { ...x, grant: own };
  assert.throws(() => admit({ ...x, decision, decision_id: 1 }), { code: "authentication_required" }); for (const o of [{}, { simulated: true }]) assert.throws(() => loggedAdmission(log).admit({ ...x, ...o, decision, context: {}, authors: [] }), { code: "authentication_required" }); assert.equal(log.entries().length, 0);
  assert.throws(() => admit({ ...y, simulated: true, decision: decisionFor(admissionSubject(y)), decision_id: 1 }), { code: "self_review" }); assert.deepEqual(prepare({ grants: [own] }).lines.find((l) => l.record_id === id).blockers, ["exporter_reviewed_rights"]);
  const o = office(t, log); assert.equal((await o.admit(x)).status, "done"); assert.equal(log.records()[0].data.decision_checked, true); o.broker().revoke({ kind: "actor", id: "owner-1", reason: "x", by: "op" });
  assert.deepEqual(unprovenAdmissions(log.records(), o.port()).map((r) => r.reason), ["admission_reviewer_withdrawn"]);
});
