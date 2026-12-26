import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { climb } from "../../src/routing/ladder.mjs";
import { createRouter } from "../../src/routing/router.mjs";

const AT = "2026-06-01T00:00:00.000Z", GB = 1e9;
const policy = JSON.parse(readFileSync(new URL("../../src/routing/policy.v1.json", import.meta.url), "utf8"));
const model = (candidate, n, kinds, o = {}) => ({ candidate, model_id: candidate, digest: String(n).repeat(64), qualification_version: 1, revoked: false, qualified: Object.fromEntries(kinds.map((k) => [k, { evidence_ref: "receipt.synthetic", expires_at: "2026-12-31T00:00:00.000Z" }])), max_context_tokens: 32768, required_bytes: 5 * GB, cost_per_accepted_micros: n, ...o });
const small = model("qwen3.8-27b-q4", 1, ["code", "reasoning"]), large = model("qwen3.6-35b-a3b-q4km", 2, ["code", "reasoning"]), other = model("devstral-small-2-24b-q4km", 3, ["independent_review", "code"]);
const task = (o = {}) => ({ kind: "code", risk: "low", classification: "public", context_tokens: 4000, ...o });
function setup(registry, outcomes = {}, tools = []) {
  const calls = [], say = (kind, d) => { calls.push(`${kind}:${d.model_id ?? d.route}`); return outcomes[d.model_id ?? d.route] ?? { status: "answered", output: "x", tokens: 100, wall_ms: 10 }; };
  const run = { tool: async (d) => say("tool", d), model: async (d) => say("model", d), review: async (d) => { say("review", d); return { tokens: 50, wall_ms: 5, ...(outcomes.review ?? { status: "agreed" }) }; } };
  return { calls, go: (t, o = {}) => climb({ router: createRouter({ policy, registry, tools }), run, task: t, at: AT, budget_bytes: 64 * GB, budget: { tokens: 1000, wall_ms: 1000 }, step_tokens: 400, ...o }) };
}

test("an installed tool answers before any model, and its clear no is final", async () => {
  const a = setup([small], { "tool.repository": { status: "answered", output: "facts", wall_ms: 1 } }, ["repository-index"]);
  const r = await a.go(task({ kind: "lookup" }));
  assert.deepEqual([r.outcome, r.reason, a.calls, r.used.tokens], ["answered", "deterministic_tool", ["tool:tool.repository"], 0]);
  const b = setup([small], { "tool.repository": { status: "abstained", final: true, reason: "index_found_nothing" } }, ["repository-index"]);
  assert.deepEqual([(await b.go(task({ kind: "lookup" }))).reason, b.calls.length], ["index_found_nothing", 1]);
});

test("a second model is asked only after the first gives up, inside one budget", async () => {
  const s = setup([small, large], { [small.model_id]: { status: "abstained", tokens: 300, wall_ms: 10 } });
  const r = await s.go(task());
  assert.deepEqual([r.outcome, s.calls, r.used.tokens], ["answered", [`model:${small.model_id}`, `model:${large.model_id}`], 400]);
  const tight = setup([small, large], { [small.model_id]: { status: "abstained", tokens: 300, wall_ms: 10 } });
  const t = await tight.go(task(), { budget: { tokens: 600, wall_ms: 1000 } });
  assert.deepEqual([t.outcome, t.reason, tight.calls.length], ["abstained", "budget_exhausted", 1]);
  const silent = setup([small], { [small.model_id]: { status: "answered", output: "x", wall_ms: 1 } });
  assert.equal((await silent.go(task())).used.tokens, 400, "a missing count is charged in full");
  const greedy = setup([small], { [small.model_id]: { status: "answered", output: "x", tokens: 5000, wall_ms: 1 } });
  assert.deepEqual([(await greedy.go(task())).reason], ["budget_exceeded"]);
});

test("a required review needs another family, and agreement still leaves the answer to a person", async () => {
  const s = setup([small, other]), o = { needs_review: true, review_tokens: 100 };
  const r = await s.go(task(), o);
  assert.deepEqual([r.outcome, r.reason, r.review, s.calls], ["answered", "model_needs_person", "no_objection", [`model:${small.model_id}`, `review:${other.model_id}`]]);
  const alone = setup([small]);
  assert.deepEqual([(await alone.go(task(), o)).reason, alone.calls], ["no_independent_reviewer", []]);
  assert.equal((await setup([small, other], { review: { status: "objected" } }).go(task(), o)).reason, "reviewer_objected");
  assert.equal((await setup([small, other], { review: { status: "unsure" } }).go(task(), o)).reason, "review_failed");
});

test("nothing qualified means abstain, and a step that throws is not an answer", async () => {
  assert.deepEqual([(await setup([]).go(task())).reason, (await setup([]).go(task({ kind: "poetry" }))).reason], ["no_qualified_route", "unknown_task_kind"]);
  const s = setup([small]);
  const r = await climb({ router: createRouter({ policy, registry: [small] }), run: { model: async () => { throw new Error("x"); } }, task: task(), at: AT, budget_bytes: 64 * GB, budget: { tokens: 1000, wall_ms: 1000 }, step_tokens: 400 });
  assert.deepEqual([r.outcome, r.reason, r.used.tokens, s.calls], ["abstained", "model_failed", 400, []]);
  await assert.rejects(s.go(task(), { budget: { tokens: 0, wall_ms: 1 } }), { code: "ladder_budget" });
});

test("latency, features and the class of the data are checked, and an unmeasured value refuses", () => {
  const gate = (m, t) => createRouter({ policy, registry: [m] }).choose(task(t), { at: AT, budget_bytes: 64 * GB }).considered.find((c) => c.route === "local.code").gate;
  assert.equal(gate(small, { max_latency_ms: 500 }), "latency_unknown");
  assert.equal(gate({ ...small, latency_ms_p95: { code: 900 } }, { max_latency_ms: 500 }), "latency");
  assert.equal(gate({ ...small, latency_ms_p95: { code: 400 } }, { max_latency_ms: 500 }), null);
  assert.equal(gate(small, { needs: ["json-output"] }), "capability");
  assert.equal(gate({ ...small, features: ["json-output"] }, { needs: ["json-output"] }), null);
  assert.equal(gate(small, { classification: "confidential" }), "rights");
  assert.equal(gate(small, { classification: "secret" }), "rights");
});
