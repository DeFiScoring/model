import test from "node:test";
import assert from "node:assert/strict";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { documentOf, memoryStore, REVISION } from "../../src/retrieval/bench/corpus.mjs";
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
  assert.deepEqual(withSubject(["Why did the Marlow market stop", "how much was lost?"])[1], "how much was lost? marlow");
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
