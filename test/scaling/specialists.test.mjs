import test from "node:test";
import assert from "node:assert/strict";
import { BUDGET, compare, simulated, workspace } from "../../benchmarks/scaling/specialists.mjs";

test("one model and routed specialists get the same budget and the same questions, and the run repeats exactly", async (t) => {
  const w = workspace(); t.after(() => w.close());
  const go = async () => { const r = await compare(w, simulated({ author_error: 0.5, challenger_misses: 0.3, challenger_false_alarm: 0.05 })); for (const x of Object.values(r)) { delete x.ms_p50; delete x.ms_p95; } return r; };
  const a = await go();
  assert.deepEqual(await go(), a);
  for (const x of Object.values(a)) assert.ok(x.questions === 11 && x.tokens > 0 && x.tokens <= BUDGET.tokens * x.questions);
});

test("models without mistakes give no wrong claim, and an answer from a model still needs a reader", async (t) => {
  const w = workspace(); t.after(() => w.close());
  const r = (await compare(w, simulated({ author_error: 0, challenger_misses: 0, challenger_false_alarm: 0 }))).routed_specialists;
  assert.deepEqual([r.answered_right, r.with_a_wrong_claim, r.claims_for_a_reader > 0], [11, 0, true]);
});

test("a server that is not there leaves an abstention for each text question, and the index still answers", async (t) => {
  const w = workspace(); t.after(() => w.close());
  const gone = async () => ({ ok: false, error: { code: "backend_unavailable", class: "backend", retryable: true } });
  const r = await compare(w, { author: gone, challenger: gone });
  assert.deepEqual([r.single_model.answered_right, r.routed_specialists.answered_right, r.routed_specialists.with_a_wrong_claim], [1, 3, 0]);
});
