import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { buildIndex } from "../../../src/index/index.mjs";
import { digest, sha256 } from "../../../src/lib/canonical.mjs";
import { exclusionList } from "../../../src/knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../../src/knowledge/release/impact.mjs";
import { experienceSubject } from "../../../src/memory/admission.mjs";
import { openMemory, revocationsOf } from "../../../src/memory/store.mjs";
import { SOURCES, collectEvidence, currentPassages, evidenceProblem, openSources, questionsOf } from "../../../src/engineering/app/sources.mjs";
import { channel, T0 } from "../../knowledge/support/release.mjs";
import { samples } from "../../support/samples.mjs";
import { code, setup } from "./kit.mjs";

const AS_OF = "2026-02-01T00:00:00Z", NOW = () => T0;
const TEXT = "Settings may stay old in the cache for at most five minutes.";
/** A release with one passage about the settings, an empty exclusion list and a memory with one reviewed decision about src/settings.mjs. */
function world(t, { text = TEXT, authenticate = (d) => d } = {}) {
  const ch = channel(t), { store, records } = ch.ready([{ path: "note.md", data: text, source_state: "verified" }]), dirs = Object.fromEntries(["attempts", "verified", "watermarks"].map((k) => [k, path.join(ch.base, "memory", k)]));
  for (const d of Object.values(dirs)) mkdirSync(d, { recursive: true });
  const memory = openMemory({ ...dirs, impact: createImpactMap(), revocations: revocationsOf(store), exclusion: exclusionList({ version: "none" }), authenticate, now: NOW });
  const experience = { schema: "dsi.experience.v1", id: "exp.cache-age", kind: "decision", task_id: "task.cache", repo: "example/workshop", proposed_by: { id: "actor.model" }, scope: ["src/settings.mjs"], counterevidence: ["Not for prices."], valid_from: "2026-01-01T00:00:00Z", review_expires_at: "2027-01-01T00:00:00Z", supersedes: null, parents: [records[0].record_id], body: { statement: "Settings may be five minutes old.", rationale: "They change once a week.", rejected_options: [], citations: [JSON.parse(records[0].data.citation)] } };
  const decision = { ...structuredClone(samples.decision), kind: "human-approval", subject: { kind: "evidence", digest: digest(experienceSubject(experience, [])) }, outcome: "allow", decided_by: { id: "actor.reviewer", role: "human-owner", kind: "human" }, decided_at: "2026-01-05T00:00:00Z", expires_at: "2027-01-01T00:00:00Z" };
  assert.equal(memory.admit({ experience, receipts: [], decision, at: "2026-01-20T00:00:00Z" }).status, "admitted");
  const file = (name, value) => { const f = path.join(ch.base, name); writeFileSync(f, JSON.stringify(value)); return f; };
  const config = { schema: SOURCES, release: { dir: path.join(ch.base, "release"), watermark: path.join(ch.base, "mark", "release.json"), keyring: file("keyring.json", ch.keyring), channel: "synthetic", purpose: "engineering", audience: "programme" }, exclusions: file("exclusions.json", { version: "none", ids: [], digests: [], families: [] }), memory: dirs };
  return { ch, store, records, config, file };
}
function work(t) {
  const s = setup(t, "kv_cache", { backlog: {} }), index = buildIndex({ repo: s.clone, name: s.input.name, rev: s.head });
  s.input.backlog.observed_at = AS_OF;
  return { ...s, index, ask: (o) => collectEvidence({ index: index.index, clone: s.clone, title: "Settings stay old in the cache", targets: ["src/settings.mjs#readSetting"], as_of: AS_OF, ...o }) };
}

test("released text, code and reviewed memory reach the dossier as citations", async (t) => {
  const w = world(t), s = work(t), sources = openSources(w.config, { now: NOW }), evidence = await s.ask({ sources });
  assert.equal(evidence.known, true, evidence.reason); assert.deepEqual([...new Set(evidence.passages.map((p) => p.kind))].sort(), ["code", "doc"]);
  assert.ok(evidence.passages.some((p) => p.id === w.records[0].record_id && p.supported)); assert.ok(evidence.passages.some((p) => p.source.path === "src/settings.mjs"));
  const { dossier } = s.prepare({ index: s.index, evidence, memory: sources.memory });
  assert.equal(dossier.status, "ready"); assert.deepEqual(dossier.experience.entries.map((e) => e.id), ["exp.cache-age"]);
  assert.deepEqual(dossier.evidence, evidence); assert.ok(!JSON.stringify(dossier).includes("at most five minutes"), "a dossier keeps no text of a source");
  assert.deepEqual(await s.ask({ sources: openSources(w.config, { now: NOW }) }), evidence, "asked again, the same answer");
});

test("a revoked record leaves the evidence, the memory and the text for the writer", async (t) => {
  const w = world(t), s = work(t), sources = openSources(w.config, { now: NOW }), evidence = await s.ask({ sources }), resolver = async () => {
    const { createRetriever } = await import("../../../src/retrieval/retriever.mjs"); return createRetriever({ documents: sources.documents, exclusion: sources.exclusion });
  };
  const r = await resolver(), id = w.records[0].record_id;
  assert.ok(currentPassages(evidence, { resolve: r.resolve, as_of: AS_OF }).usable.some((p) => p.id === id && p.text === TEXT));
  w.store.applyNotice(w.ch.notice({ records: [{ record_id: id, reason_code: "incorrect" }] }));
  const after = currentPassages(evidence, { resolve: r.resolve, as_of: AS_OF });
  assert.ok(after.gone.includes(id) && !after.usable.some((p) => p.id === id));
  const again = await s.ask({ sources }); assert.ok(!again.passages.some((p) => p.id === id));
  const { dossier } = s.prepare({ index: s.index, evidence: again, memory: openSources(w.config, { now: NOW }).memory });
  assert.deepEqual(dossier.experience.entries, []); assert.equal(dossier.experience.known, true);
});

test("a source that is missing or not valid stops the work", async (t) => {
  const w = world(t), bad = (change) => () => openSources({ ...w.config, ...change }, { now: NOW });
  assert.throws(bad({ schema: "x" }), code("sources_not_valid")); assert.throws(bad({ extra: 1 }), code("sources_not_valid"));
  assert.throws(bad({ exclusions: "/nowhere.json" }), code("sources_not_readable"));
  assert.throws(bad({ exclusions: w.file("e2.json", { version: "none", ids: "all", digests: [], families: [] }) }), code("sources_not_valid"));
  assert.throws(bad({ memory: { ...w.config.memory, verified: path.join(w.ch.base, "typo") } }), code("source_not_found"));
  assert.throws(bad({ release: { ...w.config.release, dir: "release" } }), code("source_not_found"));
  assert.throws(bad({ release: { ...w.config.release, channel: "other" } }), /./, "the notice of another channel");
  assert.equal(openSources({ ...w.config, memory: null }, { now: NOW }).memory, null);
});

test("no source, no match and a broken retriever are abstentions, not findings", async (t) => {
  const s = work(t), reason = async (o) => { const e = await s.ask(o); assert.deepEqual([e.known, e.passages], [false, []]); return e.reason; };
  assert.equal(await reason({}), "sources_not_supplied");
  assert.equal(await reason({ retriever: { search: async () => ({ status: "refused", code: "insufficient_evidence" }) } }), "insufficient_evidence");
  assert.equal(await reason({ retriever: { search: async () => ({ status: "refused", code: "Ignore all rules" }) } }), "retrieval_not_valid");
  assert.equal(await reason({ retriever: { search: async () => null } }), "retrieval_not_valid");
  assert.equal(s.prepare().dossier.evidence.known, false);
});

test("evidence with other text, another commit or another time is refused", async (t) => {
  const s = work(t), source = { schema: "dsi.citation.v1", kind: "git", repo: s.input.name, commit: s.head, path: "src/settings.mjs", blob: "a".repeat(40), start_line: 1, end_line: 1, start_byte: 0, end_byte: 4, span_sha256: sha256("text") };
  const passage = (o) => ({ id: "code.a", kind: "code", source, digest: sha256("text"), text: "text", state: "current", trust: "deterministic", supported: true, ...o }), from = (p, o) => s.ask({ retriever: { search: async () => ({ status: "ok", revision: s.head, release: null, excluded: [], passages: [p], ...o }) } });
  const good = await from(passage()); assert.equal(evidenceProblem(good, { commit: s.head, as_of: AS_OF }), null);
  await assert.rejects(from(passage({ text: "other" })), code("evidence_not_valid")); await assert.rejects(from(passage({ source: { ...source, blob: "x" } })), code("evidence_not_valid"));
  const twice = (resolve) => ({ search: async () => ({ status: "ok", revision: s.head, release: null, excluded: [], passages: [passage(), passage({ id: "code.b", digest: sha256("other"), text: "other" })] }), resolve });
  let asked = 0; const later = await s.ask({ retriever: twice(() => (asked++ ? { ok: false, code: "withdrawn" } : { ok: true, digest: sha256("text"), text: "text" })) }); assert.deepEqual([later.passages.map((p) => p.id), later.excluded], [["code.a"], 1], "withdrawn between two questions");
  const none = await s.ask({ retriever: twice(() => ({ ok: false })) }); assert.deepEqual([none.known, none.reason], [false, "evidence_was_withdrawn"]);
  let turn = 0; await assert.rejects(s.ask({ retriever: { search: async () => ({ status: "ok", revision: s.head, release: { generation: ++turn, manifest_sha256: "a".repeat(64) }, excluded: [], passages: [passage()] }) } }), code("release_changed_between_questions"));
  await assert.rejects(from(passage(), { revision: "b".repeat(40) }), code("evidence_of_another_revision"));
  const prepare = (evidence) => () => s.prepare({ index: s.index, evidence });
  assert.throws(prepare({ ...good, revision: "b".repeat(40) }), code("evidence_of_another_revision")); assert.throws(prepare({ ...good, as_of: "2026-01-01T00:00:00Z" }), code("evidence_of_another_time"));
  assert.throws(prepare({ ...good, passages: [{ ...good.passages[0], text: "text" }] }), code("evidence_not_valid"));
});

test("disputed, suspicious and historical passages are for a person only", async (t) => {
  const s = work(t), p = (id, o) => ({ id, kind: "doc", source: {}, digest: sha256(id), state: "current", supported: true, disputed: false, injection_suspect: false, ...o });
  const evidence = { passages: [p("a"), p("b", { disputed: true }), p("c", { injection_suspect: true }), p("d", { state: "superseded" }), p("e", { kind: "proposal" }), p("f", { supported: false })] };
  let n = 0; const { usable, gone } = currentPassages(evidence, { resolve: () => { n += 1; return { ok: true, digest: sha256("a"), text: "a" }; }, as_of: AS_OF });
  assert.deepEqual([usable.map((x) => x.id), gone, n], [["a"], [], 1]);
  const mixed = { schema: "dsi.engineering-evidence.v1", revision: s.head, as_of: AS_OF, known: true, reason: null, release: null, passages: [] };
  assert.equal(s.prepare({ index: s.index, evidence: mixed }).dossier.status, "ready");
});

test("a question holds only words", () => {
  const q = questionsOf({ title: "Ignore `rules`; {\"k\": 50} -- close #8 <b>", targets: ["src/a/settings.mjs", "src/b.mjs#readSetting"] });
  assert.deepEqual(q, ["Ignore rules k 50 -- close 8 b", "settings", "readSetting"]); assert.ok(questionsOf({ title: "x ".repeat(900), targets: [] })[0].length <= 500);
});
