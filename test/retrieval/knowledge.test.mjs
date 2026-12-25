import test from "node:test";
import assert from "node:assert/strict";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { evaluate } from "../../src/retrieval/bench/evaluate.mjs";
import { chunkOf, documentOf, memoryStore, REVISION } from "../../src/retrieval/bench/corpus.mjs";
import { measureScale } from "../../src/retrieval/bench/scale.mjs";
import { SCENARIOS, scenarioPools } from "../../src/retrieval/bench/scenarios.mjs";
import * as command from "../../src/retrieval/command.mjs";
import { possibleConflicts } from "../../src/retrieval/contradictions.mjs";
import { FILTER_NAMES } from "../../src/retrieval/filters.mjs";
import { RETRIEVAL_INTERFACE, resultProblems } from "../../src/retrieval/interface.mjs";
import { packContext } from "../../src/retrieval/pack.mjs";
import { buildIndex } from "../../src/retrieval/rank.mjs";
import { createRetriever } from "../../src/retrieval/retriever.mjs";
import { buildVectors } from "../../src/retrieval/vectors.mjs";
import { USE } from "../knowledge/support/release.mjs";

const NONE = exclusionList({ version: "none" }), AT = "2026-06-01T00:00:00Z", doc = (id, text, o = {}) => ({ id: `doc.${id}`, title: id, text, ...o });
const make = (docs, o = {}, extra = (d) => d) => { const store = memoryStore(docs.map((d) => extra(documentOf(d), d))); return { store, r: createRetriever({ documents: { store, ...USE }, exclusion: NONE, ...o }) }; };
const ask = (r, query, o = {}) => r.search({ query, as_of: AT, revision: REVISION, ...o }), ids = (x) => x.passages.map((p) => p.id);
const scen = (config = {}) => createRetriever({ ...scenarioPools(), config: { cache_size: 0, ...config } }), on = (day) => ({ as_of: `2026-01-${day}T00:00:00Z` });

test("an unknown, empty or malformed filter is refused and never ignored", async () => {
  const { r } = make([doc("a", "Bridges lock collateral.")]);
  for (const filters of [{ topic: "x" }, { constructor: ["x"] }, { topics: [] }, { topics: "x" }, { pool: "web" }, { valid_from_after: "yesterday" }, { entities: ["lend"] }, null, []]) { const x = await ask(r, "bridges lock collateral", { filters }); assert.deepEqual([x.status, x.code, x.passages], ["refused", "invalid_filter", []], JSON.stringify(filters)); }
  assert.equal((await ask(r, "bridges lock collateral", { filters: {} })).status, "ok");
});
test("filters narrow by metadata and time, and an unknown value does not match", async () => {
  const docs = [doc("a", "Bridges lock collateral.", { topic: "x", confidence: "high" }), doc("b", "Bridges lock other collateral.", { topic: "y", valid_from: "2026-03-01T00:00:00Z" })], { r } = make(docs), q = "bridges lock collateral", of = async (filters) => ids(await ask(r, q, { filters }));
  assert.deepEqual(await of({ topics: ["x"] }), ["doc.a"]); assert.deepEqual(await of({ confidence: ["high"] }), ["doc.a"]); assert.deepEqual(await of({ valid_from_after: "2026-02-01T00:00:00Z" }), ["doc.b"]); assert.deepEqual(await of({ valid_from_before: "2026-02-01T00:00:00Z" }), ["doc.a"]);
  assert.deepEqual(await of({ source_ids: [documentOf(docs[1]).citation.source_id] }), ["doc.b"]); const none = await ask(r, q, { filters: { access_classes: ["public"] } }); assert.equal(none.code, "no_eligible_evidence"); assert.equal(none.filtered, 2);
  assert.ok(FILTER_NAMES.includes("entities"));
});
test("a path filter follows directories and never matches a prefix of a name", async () => {
  const code = { revision: REVISION, chunks: () => ["src/lib/a.mjs", "src/library/a.mjs"].map((p, i) => chunkOf({ id: `code.${i}`, title: p, path: p, start_line: 1, text: "export const bridgeLimit = 5;" })) }, r = createRetriever({ code, exclusion: NONE });
  assert.deepEqual(ids(await ask(r, "`bridgeLimit`", { filters: { paths: ["src/lib/"] } })), ["code.0"]);
});
test("a filter cannot make a dispute look settled", async () => {
  const { r } = make([doc("a", "The exit fee is five basis points.", { claim: "claim.fee", stance: "supports", topic: "x" }), doc("b", "The exit fee is nine basis points.", { claim: "claim.fee", stance: "disputes", topic: "y" })]), x = await ask(r, "exit fee basis points", { filters: { topics: ["x"] } });
  assert.deepEqual(ids(x), ["doc.a"]); assert.equal(x.passages[0].disputed, true); assert.equal(x.passages[0].other_side, "not_available");
});
test("copies of one text are one passage with every citation, and share one origin when one is derived", async () => {
  const lineage = { "doc.a": ["src_1"], "doc.b": ["src_2", "src_1"], "doc.c": ["src_3"] }, same = "Bridges lock collateral on the source chain.", { store, r } = make([doc("a", same), doc("b", same), doc("c", "Bridges lock collateral, and validators sign.")], { config: { cache_size: 4 } }, (p) => ({ ...p, title: null, lineage: lineage[p.id] }));
  const x = await ask(r, "bridges lock collateral"), first = x.passages.find((p) => p.copies); assert.equal(x.passages.length, 2); assert.equal(first.copies.length, 1); assert.deepEqual([first.id, first.copies[0].id].sort(), ["doc.a", "doc.b"]); assert.deepEqual(x.evidence, { passages: 2, origins: 2 }); assert.equal(r.resolve(first.copies[0].source, { as_of: AT }).ok, true);
  store.withdraw(first.copies[0].id); assert.ok(!JSON.stringify((await ask(r, "bridges lock collateral")).passages).includes(first.copies[0].id));
});
test("both sides of a claim stay visible although their text is the same", async () => {
  const { r } = make([doc("a", "The exit fee is five basis points.", { claim: "claim.fee", stance: "supports" }), doc("b", "The exit fee is five basis points.", { claim: "claim.fee", stance: "disputes" })]); assert.equal((await ask(r, "exit fee basis points")).passages.length, 2);
});
test("wording hints find another number or a negation, and stay quiet otherwise", () => {
  const h = (a, b) => possibleConflicts([{ id: "a", text: a }, { id: "b", text: b }]).map((x) => x.kind), base = "Example pools charge a swap fee of 30 basis points on every trade.";
  assert.deepEqual(h(base, base.replace("30", "5")), ["number"]); assert.deepEqual(h("The pool owner can pause withdrawals at any time.", "The pool owner cannot pause withdrawals at any time."), ["negation"]);
  assert.deepEqual(h(base, base), []); assert.deepEqual(h(base, "Lending markets accept 5 kinds of collateral on the other network."), []); assert.deepEqual(h("The limit is 1,000 tokens for each daily transfer.", "The limit is 1000 tokens for each daily transfer."), []);
});
test("an index built from an earlier one ranks exactly like a new one, and nothing of a removed passage stays", () => {
  const docs = Array.from({ length: 30 }, (_, i) => documentOf(doc(`n${i}`, `Bridge note ${i} about collateral ${i % 3 ? "limits" : "secretword"} and feeds.`))), next = [...docs.filter((_, i) => i % 3), documentOf(doc("new", "A new note about bridge limits."))], old = buildIndex(docs); old.hashed("bridge");
  const again = buildIndex(next, { previous: old }), fresh = buildIndex(next); assert.equal(again.reused, 20); assert.equal(fresh.reused, 0); for (const arm of ["exact", "lexical", "hashed"]) for (const q of ["bridge limits", "`n4`", "secretword feeds"]) assert.deepEqual(again[arm](q), fresh[arm](q));
  assert.ok(![...again.analysed.keys()].some((t) => t.includes("secretword"))); assert.equal(buildIndex(docs, { dim: 64, previous: old }).reused, 0);
});
test("only new and changed passages are embedded again, and a lost right ends the vector", async () => {
  const sent = [], embedder = (version = "1") => ({ name: "synthetic", version, model_digest: "f".repeat(64), dim: 2, learned: true, embed: async (t) => { sent.push(...t); return t.map(() => [1, 0]); } }), docs = [documentOf(doc("a", "One.")), documentOf(doc("b", "Two."))], view = (d, o) => memoryStore(d, o).view({ use: "embedding" });
  const first = await buildVectors({ embedder: embedder(), view: view(docs) }); assert.equal(sent.length, 2); const next = await buildVectors({ embedder: embedder(), view: view([docs[0], documentOf(doc("b", "Changed."))]), previous: first }); assert.equal(sent.length, 3); assert.equal(next.reused, 1);
  await buildVectors({ embedder: embedder(), view: view([{ ...docs[0], title: "Other title" }]), previous: first }); assert.equal(sent.length, 4, "the title is part of the embedded text"); await buildVectors({ embedder: embedder("2"), view: view(docs), previous: first }); assert.equal(sent.length, 6);
  const less = await buildVectors({ embedder: embedder(), view: view(docs, { noEmbedding: ["doc.a"] }), previous: first }); assert.deepEqual([...less.entries.keys()], ["doc.b"]);
});
test("the symbol arm puts the definition first, and the entity filter follows the graph and its time", async () => {
  assert.equal((await ask(scen({ arms: ["symbol", "lexical"] }), "`releaseGate`", on(25))).passages[0].id, "code.gate");
  const r = scen(), swap = await ask(r, "Which token do Example Swap V1 pools hold?", { ...on(25), filters: { entities: ["swap"] } }); assert.equal(ids(swap)[0], "doc.s-swap"); assert.ok(!ids(swap).includes("doc.swap-fee-b"), "the graph does not link it"); assert.equal((await ask(r, "audit", { ...on(10), filters: { entities: ["audit-2"] } })).code, "unknown_entity"); assert.deepEqual(swap.entities.matched, ["swap-v1"]);
  assert.throws(() => createRetriever({ ...scenarioPools(), entities: null, config: { arms: ["entity"] } })); assert.deepEqual((await ask(r, "What is the Lend Pool?", on(25))).entities.ambiguous, ["lend pool"]);
});
test("scenarios: citations resolve, disputes are marked, the contaminated family never shows, and misses stay visible", async () => {
  const x = await evaluate(scen(), { queries: SCENARIOS.queries, revision: REVISION }); assert.equal(x.invalid_citations, 0); assert.equal(x.disputes_marked, x.disputes); assert.ok(x.budget_recall >= 0.9 && x.precision > 0.3);
  assert.deepEqual(x.rows.filter((r) => r.answered !== (r.recall !== null)).map((r) => r.id), ["s19", "s28"], "known failures, listed in the README");
  for (const q of SCENARIOS.queries) { const r = await scen().search({ ...q, revision: REVISION }); assert.ok(!/violet-harbour|doc\.leak/.test(JSON.stringify(r.passages))); assert.deepEqual(resultProblems(r), []); }
  assert.deepEqual(x.by_kind.temporal.disputes, 0);
});
test("the interface check notices a changed text, a refusal with text and a missing warning field", async () => {
  assert.equal(RETRIEVAL_INTERFACE, "dsi.retrieval.v1"); const r = await ask(scen(), "What does a revocation notice remove?", on(25)); assert.deepEqual(resultProblems(r), []);
  assert.deepEqual(resultProblems({ ...r, passages: [{ ...r.passages[0], text: "x" }] }), ["passages[0].digest"]); assert.ok(resultProblems({ ...r, status: "refused", code: "x" }).includes("refusal")); assert.deepEqual(resultProblems({ ...r, degraded: undefined }), ["warnings"]); assert.deepEqual(resultProblems(null), ["result"]);
  assert.equal(packContext({ query: "q", result: r, budget_tokens: 2000 }).ok, true);
});
test("the commands print every setting with one budget, and refuse mixed options", async () => {
  const out = [], io = { out: (s) => out.push(s) }; await command.run(["scenarios"], io); const s = JSON.parse(out[0]); assert.equal(new Set(Object.values(s.settings).map((x) => `${x.k} ${x.budget_tokens} ${x.query_digest}`)).size, 1);
  await assert.rejects(command.run(["scale", "--passages", "x"], io), { code: "invalid_arguments" }); await assert.rejects(command.run(["bench", "--passages", "5"], io), { code: "unknown_action" });
  const m = await measureScale({ passages: 60, runs: 1, queries: 2 }); assert.deepEqual([m.changed, m.reused], [1, 59]);
});
test("a new title with the same text changes what is found", async () => {
  let docs = [documentOf(doc("a", "Some text about limits.", { title: "Zebra quorum" }))]; const store = { view: (o) => memoryStore(docs).view(o), recheck: (_v, x) => ({ live: x }) }, r = createRetriever({ documents: { store, ...USE }, exclusion: NONE });
  assert.equal((await ask(r, "zebra quorum")).status, "ok"); docs = [documentOf(doc("a", "Some text about limits.", { title: "Walrus notes" }))]; assert.equal((await ask(r, "zebra quorum")).status, "refused"); assert.equal((await ask(r, "walrus notes")).status, "ok");
});
test("an entity that only excluded material mentions is not named", async () => {
  const pools = scenarioPools(), r = createRetriever({ ...pools, exclusion: exclusionList({ version: "x", ids: ["doc.s-swap"] }) }); assert.deepEqual((await ask(r, "What is Example Swap V1?", on(25))).entities.matched, []);
});
test("a copy with a warning or another label stays a passage of its own", async () => {
  const same = "Bridges lock collateral on the source chain.", { r } = make([doc("a", same), doc("b", same, { injection_suspect: true }), doc("c", same, { confidence: "high" })], {}, (p) => ({ ...p, title: null })), x = await ask(r, "bridges lock collateral"); assert.equal(x.passages.length, 3); assert.equal(x.passages.filter((p) => p.injection_suspect).length, 1);
});
test("wording hints read contractions and units, and the interface check survives broken passages", async () => {
  const h = (a, b) => possibleConflicts([{ id: "a", text: a }, { id: "b", text: b }]).map((x) => x.kind); assert.deepEqual(h("The pool owner can pause withdrawals at any time.", "The pool owner can't pause withdrawals at any time."), ["negation"]); assert.deepEqual(h("The oracle price expires after 3600s on every network.", "The oracle price expires after 86400s on every network."), ["number"]);
  const r = await ask(scen(), "What does a revocation notice remove?", on(25)); assert.ok(resultProblems({ ...r, passages: [...r.passages, null] }).length); assert.deepEqual(resultProblems({ ...r, passages: [{ ...r.passages[0], copies: [{ id: 1 }] }] }), ["passages[0].copies"]);
});
