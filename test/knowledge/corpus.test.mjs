import test from "node:test";
import assert from "node:assert/strict";
import { PARAMETERS, scan } from "../../evaluation/protocol/contamination.mjs";
import { createAdmission } from "../../src/authority/adapters.mjs";
import { currentCandidate, importExport, listCandidates, resolveCitation } from "../../src/intake/importer.mjs";
import { parseMember } from "../../src/intake/parsers/index.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { corpusManifest, corpusReport as reportFor, exclusionFrom, scanInput } from "../../src/knowledge/release/corpus.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { sealEnvelope, TYPES } from "../../src/knowledge/release/envelope.mjs";
import { assembleRelease, buildNotice, buildRelease } from "../../src/knowledge/release/wire.mjs";
import { buildProvenRelease, unprovenAdmissions } from "../../src/knowledge/release/gate.mjs";
import { admissionSubject, admit, subjectOfRecord } from "../../src/knowledge/release/record.mjs";
import { seal } from "../../src/validation/kernel/canonical.mjs";
import { chunkOf } from "../../src/retrieval/bench/corpus.mjs";
import { createRetriever } from "../../src/retrieval/retriever.mjs";
import { context, world } from "../authority/fixtures/kit.mjs";
import { makeExport } from "../intake/support/export.mjs";
import { channel, framingFor, grantFor, iso, USE, standing } from "./support/release.mjs";

const corpusReport = (s, m, o = {}) => reportFor(s, m, { parameters: PARAMETERS, case_ids: ["case.one"], ...o });
const NONE = exclusionList({ version: "none" }), SECRET = "SYNTHETIC-CANARY-1234";
const cases = [{ id: "case.one", split: "heldout", family: "fam", root_cause: "rc", lineage: "ln", as_of: "2026-01-01T00:00:00Z", text: "A task about something that no document mentions at all in this corpus." }];
const answers = [{ id: "case.one", type: "json", expected: { value: "The reserve factor of the hidden case" }, canary: SECRET }], code = [chunkOf({ id: "code.a", title: "a.mjs", path: "src/a.mjs", text: "export const a = 1;", start_line: 1 })];
const members = [{ path: "a.md", data: "Bridges can halt when validators stop signing.", family: "f1" }, { path: "b.md", data: `Leaked. ${SECRET}.`, family: "f2" }, { path: "c.md", data: "Another passage of the leaked task family.", family: "f2" }];

test("a manifest lists every entry with its permitted uses and holds no text", (t) => {
  const { store } = channel(t).ready(members), view = store.view(USE), m = corpusManifest({ view, chunks: code });
  assert.deepEqual(m.counts.pools, { code: 1, documents: 3 }); assert.deepEqual(m.entries.find((e) => e.pool === "documents").permitted_uses, ["storage", "indexing", "rag", "embedding"]);
  assert.ok(!/Bridges|Leaked|reserve/.test(JSON.stringify(m))); assert.equal(corpusManifest({ view, chunks: code }).digest, m.digest);
  assert.throws(() => corpusManifest({ view: { ...view, passages: [...view.passages, view.passages[0]] } }), { code: "duplicate_passage_id" });
});
test("a leaked answer leaves retrieval with its whole family, and the report names no case", async (t) => {
  const ch = channel(t), { store } = ch.ready(members), view = store.view(USE), m = corpusManifest({ view, chunks: code }), s = scan({ cases, answers, corpora: scanInput({ view, chunks: code }) }), report = corpusReport(s, m);
  assert.equal(report.contaminated.length, 1); assert.ok(!/case\.one|CANARY-1234|reserve/.test(JSON.stringify(report)));
  const { list, port } = exclusionFrom(report, m, { version: "after-scan", previous: { version: "before", ids: ["old"], digests: [], families: [] } }); assert.deepEqual(list.families, ["f2"]); assert.ok(list.ids.includes("old"));
  const after = ch.open({ exclusion: port }).view(USE); assert.equal(after.passages.length, 1); assert.deepEqual(after.hidden, []);
  const ask = (exclusion) => createRetriever({ documents: { store, ...USE }, exclusion }).search({ query: "leaked task family passage", as_of: iso(ch.time) });
  assert.equal((await ask(NONE)).status, "ok"); const r = await ask(port); assert.equal(r.status, "refused"); assert.ok(!JSON.stringify(r).includes("CANARY-1234"));
});
test("a scan that is incomplete, for another corpus or altered supports nothing", (t) => {
  const { store } = channel(t).ready(members), view = store.view(USE), m = corpusManifest({ view }), all = scanInput({ view }), s = scan({ cases, answers, corpora: all }), report = corpusReport(s, m);
  assert.throws(() => corpusReport(scan({ cases, answers, corpora: all.slice(1) }), m), { code: "scan_incomplete" }); assert.throws(() => corpusReport(scan({ cases, corpora: all }), m), { code: "scan_incomplete" });
  assert.throws(() => corpusReport(scan({ cases, answers: [{ id: "x" }], corpora: all }), m), { code: "scan_incomplete" }); assert.throws(() => corpusReport(s, { ...m, entries: m.entries.slice(1) }), { code: "corpus_manifest_changed" });
  assert.throws(() => exclusionFrom({ ...report, contaminated: [] }, m, { version: "x" }), { code: "corpus_report_changed" }); assert.throws(() => exclusionFrom(report, corpusManifest({ view, chunks: code }), { version: "x" }), { code: "corpus_report_for_other_corpus" });
});
test("a scan without the answer of one protected case, with other settings or without its seal clears nothing", (t) => {
  const { store } = channel(t).ready(members), view = store.view(USE), m = corpusManifest({ view }), corpora = scanInput({ view }), two = [...cases, { ...cases[0], id: "case.two", family: "fam2", root_cause: "rc2", lineage: "ln2", text: "Another task that no document mentions." }], s = scan({ cases: two, answers, corpora });
  assert.throws(() => corpusReport(s, m, { case_ids: ["case.one", "case.two"] }), { code: "scan_incomplete" }); assert.throws(() => corpusReport(s, m, { case_ids: [] }), { code: "scan_incomplete" }); assert.throws(() => corpusReport({ ...s, findings: [] }, m), { code: "scan_malformed" }); assert.throws(() => corpusReport(s, m, { parameters: { ...PARAMETERS, containment: 0.99 } }), { code: "scan_malformed" });
  const report = corpusReport(s, m), first = exclusionFrom(report, m, { version: "a" }); assert.throws(() => exclusionFrom(report, m, { version: "b", previous: first }), { code: "exclusion_malformed" }); assert.deepEqual(exclusionFrom(report, m, { version: "b", previous: first.list }).list.ids, first.list.ids);
});
test("only records that the authority admitted reach a release", async (t) => {
  const w = world(t, { start: Date.parse("2026-02-01T00:00:00Z") }), { intake } = channel(t), ctx = context({ purpose: "delivery" });
  importExport({ store: intake, parse: (m) => ({ ok: true, result: parseMember(m) }), ...makeExport(members.slice(0, 2)) });
  const inputs = listCandidates(intake).map((candidate, i) => ({ candidate, grant: grantFor(candidate.citation.source_id), framing: framingFor(i ? { depends_on: ["doc.z", "doc.b"] } : { claim: "claim.halt", stance: "supports" }), decision_id: i + 1, exclusion: NONE, resolve: (x) => resolveCitation(intake, x), current: (x) => currentCandidate(intake, x), at: "2026-02-01T00:00:00Z" }));
  const gate = createAdmission({ ledger: w.ledger, operation: "knowledge_admit", admit, subjectOf: admissionSubject, authorsOf: () => ["owner-2"], probe: () => "not_done" }), records = [], { authors: _a, ...c } = ctx;
  for (const x of inputs) records.push((await gate.admit(x, w.approve(gate.requestFor(x, c)), c)).result);
  assert.ok(records.every(Boolean)); assert.equal(digest(subjectOfRecord(records[1])), digest(admissionSubject(inputs[1])));
  const logged = new Map(records.map((r) => [r.record_id, { decision_digest: r.data.decision_digest, decision_id: r.provenance.decision_id }]));
  const port = { standing: (r) => standing(w.ledger, r), admissionOf: (r) => ({ context: ctx, decision_digest: logged.get(r.record_id)?.decision_digest, decision_id: logged.get(r.record_id)?.decision_id }) }; assert.deepEqual(unprovenAdmissions(records, port), []);
  const release = { channel: "synthetic", generation: 1, previous: null, records: [records[0]], created_at: "2026-02-01T00:00:00Z", expires_at: "2026-02-05T00:00:00Z", release_id: "rel_synthetic-1" };
  assert.equal(buildProvenRelease({ ...release, ...port }).objects.size, 1);
  const forged = structuredClone(records[0]); forged.title = "Changed after the approval"; assert.throws(() => buildProvenRelease({ ...release, records: [forged], ...port }), { code: "admission_not_proven" });
  assert.deepEqual(unprovenAdmissions([forged], port).map((x) => x.reason), ["admission_not_recorded"]); assert.equal(unprovenAdmissions([records[0]], { ...port, admissionOf: () => null })[0].reason, "no_admission_context");
  assert.throws(() => buildProvenRelease(release), { code: "authority_missing" });
  const edits = { family: (r) => { r.data.family = "x"; }, suspect: (r) => { r.data.injection_suspect = !r.data.injection_suspect; }, ids: (r) => { r.data.original_ids = '["SYN-9"]'; }, evidence: (r) => { r.evidence[0].quote = "other"; }, decision: (r) => { r.data.decision_digest = "0".repeat(64); }, number: (r) => { r.provenance.decision_id = 99; }, id: (r) => { r.record_id = "doc.other"; }, confidence: (r) => { r.data.confidence = "low"; } };
  for (const [what, edit] of Object.entries(edits)) { const r = structuredClone(records[0]); edit(r); assert.equal(unprovenAdmissions([r], port).length, 1, what); }
});
test("a framing field that no record holds is refused, and the order of dependencies changes nothing", () => {
  const candidate = { candidate_id: "cnd_x", citation: {}, passage_digest: "", source_state: "", access_class: "", lineage: [] }, of = (framing) => digest(admissionSubject({ candidate, grant: {}, framing })); assert.equal(of(framingFor({ depends_on: ["doc.b", "doc.a"] })), of(framingFor({ depends_on: ["doc.a", "doc.b"] })));
  assert.throws(() => of(framingFor({ approved: true })), { code: "framing_malformed" });
});
test("a decision that was withdrawn later, or an answer that is no answer, proves no admission", (t) => {
  const { records } = channel(t).ready(members.slice(0, 2)), r = records[0], ctx = context({ purpose: "delivery" }), port = { admissionOf: () => ({ context: ctx, decision_digest: r.data.decision_digest, decision_id: r.provenance.decision_id }) }, why = (standing) => unprovenAdmissions([r], { ...port, standing }).map((x) => x.reason);
  assert.deepEqual(why(() => null), []); assert.deepEqual(why(() => "reviewer_withdrawn"), ["admission_reviewer_withdrawn"]); for (const x of [undefined, true, { status: "done" }]) assert.deepEqual(why(() => x), ["admission_unknown"]);
  assert.throws(() => unprovenAdmissions([r], { ...port, outcome: () => ({ status: "done" }) }), { code: "authority_missing" });
});
test("a record from an unsigned decision says so, and is released only in the synthetic channel", (t) => {
  const { store, records } = channel(t).ready(members.slice(0, 1)), release = { generation: 1, records, created_at: "2026-02-01T00:00:00Z", expires_at: "2026-02-05T00:00:00Z", release_id: "rel_test-1" }; assert.deepEqual(store.view(USE).passages.map((p) => p.decision_checked), [false]);
  for (const o of [{ channel: "synthetic" }, { channel: "production", simulated: true }]) assert.throws(() => buildRelease({ ...release, ...o }), { code: "admission_not_proven" });
});
test("a store of a real channel refuses an unchecked record, also from a valid signature", (t) => {
  const x = channel(t), { records } = x.ready(members.slice(0, 1)), y = channel(t), store = y.open({ channel: "production" }), seal = (type, payload) => sealEnvelope({ type, payload, ...y.signer }), go = (rs, generation) => { const { manifest, objects } = assembleRelease({ channel: "production", generation, records: rs, created_at: iso(y.time), expires_at: iso(y.time + 3_600_000), release_id: `rel_real-${generation}` }); return store.activate({ envelope: seal(TYPES.manifest, manifest), objects }); };
  store.applyNotice(seal(TYPES.notice, buildNotice({ previous: null, channel: "production", issued_at: iso(y.time), expires_at: iso(y.time + 3_600_000), add: {} })));
  assert.throws(() => go(records, 1), { code: "admission_not_proven" }); assert.throws(() => store.view(USE), { code: "no_release" });
  assert.equal(go(records.map((r) => ({ ...r, data: { ...r.data, decision_checked: true } })), 2).records, 1);
});
test("both known scan formats give the same exclusion, and the newer one says how many cases have no canary", (t) => {
  const { store } = channel(t).ready(members), view = store.view(USE), m = corpusManifest({ view }), { digest: _d, ...s } = scan({ cases, answers, corpora: scanInput({ view }) }), as = (n, without_canary) => { const { without_canary: _w, ...checked } = s.checked; return corpusReport(seal({ ...s, schema: `dsi.contamination-scan/${n}`, checked: without_canary === undefined ? checked : { ...checked, without_canary } }), m); };
  const [three, four] = [as(3), as(4, ["case.one"])]; assert.deepEqual([three.cases_without_canary, four.cases_without_canary, as(4, []).cases_without_canary], [null, 1, 0]); assert.equal(three.contaminated.length, 1); assert.deepEqual(four.contaminated, three.contaminated); assert.ok(!JSON.stringify(four).includes("case.one"));
  assert.throws(() => as(4), { code: "scan_malformed" }); for (const n of [2, 5]) assert.throws(() => as(n, []), { code: "scan_malformed" }, String(n));
});
