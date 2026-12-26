import test from "node:test";
import assert from "node:assert/strict";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { chunkOf, documentOf, memoryStore, REVISION } from "../../src/retrieval/bench/corpus.mjs";
import { evaluate } from "../../src/retrieval/bench/evaluate.mjs";
import { INDEPENDENT, independentPools } from "../../src/retrieval/bench/independent.mjs";
import { packContext } from "../../src/retrieval/pack.mjs";
import { resultProblems } from "../../src/retrieval/interface.mjs";
import { answerForm, namesIn, partsOfQuestion, withSubject } from "../../src/retrieval/question.mjs";
import { createRetriever } from "../../src/retrieval/retriever.mjs";

const at = "2026-03-01T00:00:00Z", names = (q) => namesIn(q).map((n) => n.join(" "));
const over = (texts, config = {}) => createRetriever({ documents: { store: memoryStore(Object.entries(texts).map(([id, text]) => documentOf({ id, title: id, topic: "protocol-architecture", text, valid_from: "2026-01-02T00:00:00Z" }))), purpose: "engineering", audience: "programme" }, exclusion: exclusionList({ version: "q" }), config: { cache_size: 0, ...config } });
const POOL = { "doc.one": "Audit 1 of Marlow Pay covered the vault code. It found no high issue.", "doc.fee": "Marlow Pay charges a fee of 3 percent for each transfer.", "doc.key": "The Marlow Pay council holds the upgrade key.", "doc.queue": "Marlow Pay requests wait in a queue before they are paid.", "doc.other": "Seagrass is a storage network with rented disks." };

test("a question is cut only where a second question starts", () => {
  assert.deepEqual(partsOfQuestion("What does X charge, and who can change Y soon?"), ["What does X charge", "who can change Y soon?"]);
  for (const one of ["How do bridges and oracles fail?", "What is the fee and why?"]) assert.equal(partsOfQuestion(one).length, 1, one);
  assert.equal(partsOfQuestion(Array(6).fill("what is the fee").join(" and ")).length, 1, "too many parts are no parts");
  assert.deepEqual(withSubject(["Why did the Marlow market stop", "how much was lost?"])[1], { text: "how much was lost?", names: [["marlow"]], search: "how much was lost? marlow" });
});
test("names are capitals inside a sentence, versions and numbered things", () => {
  assert.deepEqual(names("What did audit 2 of Marlow V3 find in March?"), ["audit 2", "marlow", "v3"]); assert.deepEqual(names("How long is it on 5 February"), []); assert.deepEqual(names("Which team is it? What happens then"), []);
});
test("the form of an answer: a number, a date, an actor, the asked role and the same ordinal", () => {
  const ok = (q, t) => answerForm(q)(t); assert.equal(answerForm("Explain the queue"), null);
  assert.ok(ok("How many validators sign?", "Of the thirteen validators, nine sign.")); assert.ok(!ok("How many validators sign?", "In 2026 the vault moved. The validators sign."));
  assert.ok(ok("When was the fee cut?", "It was cut on 3 March.")); assert.ok(!ok("When was the fee cut?", "It was cut.")); assert.ok(ok("Who can pause it?", "The council can pause it.")); assert.ok(!ok("Who can pause it?", "It can be paused."));
  assert.ok(!ok("Which firm did the audit?", "The audit found one issue.")); assert.ok(!ok("What did the fourth audit find?", "The second audit found one issue.")); assert.ok(!ok("Which exchange lists the token?", "The token is a claim on collateral."));
});
test("a passage about another number, or without the kind of answer, does not support one", async () => {
  const r = over(POOL), ask = (query) => r.search({ query, as_of: at });
  assert.equal((await ask("What did audit 1 of Marlow Pay find?")).status, "ok"); assert.equal((await ask("What did audit 2 of Marlow Pay find?")).status, "refused");
  assert.equal((await ask("Who holds the Marlow Pay upgrade key?")).status, "ok"); assert.equal((await ask("How long do Marlow Pay requests wait in the queue?")).status, "refused");
});
test("a compound question says which part has no evidence, and one part never carries the other", async () => {
  const x = await over(POOL).search({ query: "What fee does Marlow Pay charge for a transfer, and how long do Marlow Pay requests wait in the queue?", as_of: at });
  assert.equal(x.status, "ok"); assert.deepEqual(x.parts.map((p) => p.status), ["supported", "insufficient_evidence"]); assert.deepEqual(x.parts[0].passages, ["doc.fee"]); assert.deepEqual(resultProblems(x), []);
  assert.deepEqual(x.passages.filter((p) => p.supported).map((p) => p.id), ["doc.fee"]); assert.equal((await over(POOL).search({ query: "What fee does Marlow Pay charge?", as_of: at })).parts, undefined);
});
test("a revision filter gives that revision or nothing", async () => {
  const r = over(POOL), q = { query: "What fee does Marlow Pay charge for a transfer?", as_of: at }, rev = (await r.search(q)).passages[0].source.revision;
  assert.equal((await r.search({ ...q, filters: { revisions: [rev] } })).status, "ok"); assert.equal((await r.search({ ...q, filters: { revisions: ["no-such-revision"] } })).status, "refused"); assert.equal((await r.search({ ...q, filters: { revisions: [] } })).code, "invalid_filter");
});
test("the independent set: results on both halves do not fall, and every citation resolves", async () => {
  for (const [half, answered, abstained] of [["tuned_on", 0.75, 9], ["scored_once", 0.7, 7]]) {
    const r = createRetriever(independentPools()), x = await evaluate(r, { queries: INDEPENDENT[half], revision: REVISION });
    assert.equal(x.invalid_citations, 0); assert.ok(x.answered_recall >= answered, `${half} ${x.answered_recall}`); assert.ok(x.correct_abstentions >= abstained, `${half} ${x.correct_abstentions}`);
    for (const q of INDEPENDENT[half].filter((y) => y.kind === "compound")) { const y = await r.search({ query: q.query, revision: REVISION, as_of: q.as_of }); if (y.status === "ok") assert.ok(packContext({ query: q.query, result: y, budget_tokens: 2000 }).ok); }
  }
});
const pool = (docs, code = [], config = {}) => createRetriever({ documents: { store: memoryStore(docs.map((d) => documentOf({ title: d.id, topic: "t", valid_from: "2026-01-02T00:00:00Z", ...d }))), purpose: "engineering", audience: "programme" }, code: { revision: REVISION, chunks: () => code.map((c) => chunkOf({ start_line: 1, ...c })) }, exclusion: exclusionList({ version: "q" }), config: { cache_size: 0, ...config } });
const CODE = [{ id: "code.rate", path: "src/rate.mjs", text: "export function supplyRate(a) { return a * 2; }" }], states = (x) => x.parts?.map((p) => p.status);
test("a pair of code and explanation supports its own part only", async () => {
  const q = (query) => ({ query, revision: REVISION, as_of: at }), a = await pool([{ id: "doc.rate", text: "The supply rate is the interest that lenders earn on deposits after the reserve share." }], CODE).search(q("What interest do lenders earn from supplyRate on deposits, and who audited the liquidation engine?"));
  assert.deepEqual(states(a), ["supported", "insufficient_evidence"]); assert.deepEqual(a.parts[0].passages.sort(), ["code.rate", "doc.rate"]);
  const b = await pool([{ id: "doc.cap", text: "The borrow cap is the ceiling on total loans, set by the risk council after each review." }], CODE).search(q("What penalty does supplyRate apply to late lenders, and what ceiling on total loans does borrowCap set?")); assert.equal(b.status, "refused");
});
test("the first part takes the name of the next one", async () => {
  const x = await pool([{ id: "doc.sea", text: "Seagrass has a fee of 5 percent for each transfer." }, { id: "doc.key", text: "The Marlow Pay council controls the upgrade key." }]).search({ query: "What is the fee for each transfer, and who controls the upgrade key of Marlow Pay?", revision: REVISION, as_of: at }); assert.deepEqual(states(x), ["insufficient_evidence", "supported"]);
});
test("in a compound result both sides of a dispute, copies, the cap for a source and a small k are visible", async () => {
  const fee = "What fee does Marlow Pay charge for a transfer, and who holds the Marlow Pay upgrade key?", ask = (r, o = {}) => r.search({ query: fee, revision: REVISION, as_of: at, ...o }), key = { id: "doc.key", text: "The Marlow Pay council holds the upgrade key." };
  const side = (id, n, stance) => ({ id, text: `Marlow Pay does charge a fee of ${n} percent for a transfer.`, claim: "claim.fee", stance }), d = await ask(pool([side("doc.yes", 3, "supports"), side("doc.no", 4, "disputes"), key])); assert.deepEqual(d.parts[0].passages.sort(), ["doc.no", "doc.yes"]); assert.deepEqual(d.parts[1].passages, ["doc.key"]);
  const small = await ask(pool([{ id: "doc.fee", text: POOL["doc.fee"] }, key]), { k: 1 }); assert.deepEqual(states(small).sort(), ["not_shown", "supported"]);
  const text = "It is 3 percent for each transfer and the council holds it.", twins = await ask(pool([{ id: "doc.a", title: "Marlow Pay transfer fee charge", text }, { id: "doc.b", title: "Marlow Pay upgrade key holds", text }])); assert.equal(twins.passages.length, 1); assert.equal(twins.evidence.passages, 1); assert.equal(twins.passages[0].copies.length, 1);
  const many = Array.from({ length: 8 }, (_, i) => ({ ...documentOf({ id: `doc.m${i}`, title: "m", topic: "t", valid_from: "2026-01-02T00:00:00Z", text: i % 2 ? `Marlow Pay does charge a transfer fee of ${i} percent.` : `The Marlow Pay council ${i} holds the upgrade key.` }) })), one = many[0].citation.source_id; for (const m of many) m.citation = { ...m.citation, source_id: one };
  const capped = await ask(createRetriever({ documents: { store: memoryStore(many), purpose: "engineering", audience: "programme" }, code: { revision: REVISION, chunks: () => [] }, exclusion: exclusionList({ version: "q" }), config: { cache_size: 0 } })); assert.ok(capped.passages.length <= 3, String(capped.passages.length));
});
