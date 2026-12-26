import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { createGateway } from "../../src/inference/gateway.mjs";
import { PORTS } from "../../src/inference/ports.mjs";
import { InferenceError } from "../../src/inference/errors.mjs";
import { createScriptedProvider } from "../../src/inference/providers/scripted.mjs";
import { note } from "../../src/inference/scope.mjs";
import { setSwitch } from "../../src/telemetry/kill-switch.mjs";
import { tempDir } from "../support/repo.mjs";
import { allowBroker, ask, entry, meterWith, rig, task } from "./support.mjs";

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const kinds = (ledger) => ledger.events().map((e) => e.kind);

test("a completed run returns text, counts and an unqualified run record", async () => {
  const { gateway, ledger } = rig({ respond: () => "a synthetic answer" });
  const r = await gateway.submit(task(), ask());
  assert.equal(r.ok, true, JSON.stringify(r.error));
  assert.equal(r.text, "a synthetic answer");
  assert.equal(r.tokens_out, 5);
  assert.equal(r.run.qualification, "unqualified");
  assert.equal(r.run.synthetic, true);
  assert.equal(r.run.upstream_commit, null);
  assert.deepEqual(kinds(ledger), ["reserve", "settle", "memory_released"]);
  assert.equal(ledger.events()[1].tokens_charged, r.tokens_in + r.tokens_out);
  assert.equal(gateway.snapshot().meter.pools.inference.used_bytes, 0);
});

test("request shape and roles are checked before anything is reserved", async () => {
  const { gateway, ledger, provider } = rig();
  const code = async (request, t = task()) => (await gateway.submit(t, request)).error?.code;
  assert.equal(await code(null), "invalid_request");
  assert.equal(await code({ ...ask(), messages: [{ role: "tool", content: "x" }] }), "unsupported_role");
  assert.equal(await code({ ...ask(), messages: [{ role: "user", content: "x" }, { role: "system", content: "x" }] }), "unsupported_role");
  assert.equal(await code({ ...ask(), tools: [] }), "invalid_request");
  assert.equal(await code({ ...ask(), max_output_tokens: 0 }), "invalid_request");
  assert.equal(await code({ ...ask(), timeout_ms: 0 }), "invalid_request");
  assert.equal(await code({ ...ask(), schema: { type: "object", $ref: "x" } }), "invalid_request");
  assert.equal(await code(ask(), task({ task_id: "Bad id" })), "invalid_request");
  assert.equal(await code(ask(), task({ actor: { id: "actor.x" } })), "invalid_request");
  assert.equal(await code(ask("x".repeat(20_000))), "context_exceeded");
  assert.equal(ledger.events().length, 0);
  assert.equal(provider.calls.length, 0);
});

test("without a broker decision for the exact request nothing runs", async () => {
  const none = rig({ gateway: { broker: undefined } });
  assert.equal((await none.gateway.submit(task(), ask())).error.code, "policy_denied");
  const other = rig({ gateway: { broker: { authorize: (p) => allowBroker.authorize({ ...p, max_bytes: p.max_bytes + 1 }) } } });
  assert.deepEqual((await other.gateway.submit(task(), ask())).error, { code: "policy_denied", class: "policy", retryable: false, detail: "subject_changed" });
  const broken = rig({ gateway: { broker: { authorize() { throw new Error("down"); } } } });
  assert.equal((await broken.gateway.submit(task(), ask())).error.detail, "broker_error");
  for (const r of [none, other, broken]) assert.equal(r.provider.calls.length + r.ledger.events().length, 0);
});

test("a permission withdrawn while the job was queued stops the dispatch", async () => {
  let n = 0;
  const { gateway, provider } = rig({ gateway: { broker: { authorize: (p) => (++n === 1 ? allowBroker.authorize(p) : null) } } });
  assert.equal((await gateway.submit(task(), ask())).error.code, "policy_denied");
  assert.equal(n, 2);
  assert.equal(provider.calls.length, 0);
});

test("unqualified, revoked, unapproved and oversized models are refused with no substitute", async () => {
  const cases = [
    [{ registry: [entry("tiny", { licence_qualified: false })] }, "no_qualified_route"],
    [{ registry: [entry("tiny", { revoked: true })] }, "no_qualified_route"],
    [{ registry: [entry("tiny", { memory_mb: 1000 })] }, "insufficient_memory"],
    [{ hardware: { memory_mb_available: null } }, "insufficient_memory"],
    [{ authorizeModel: () => false }, "model_not_approved"],
  ];
  for (const [gateway, code] of cases) {
    const r = rig({ gateway });
    assert.equal((await r.gateway.submit(task(), ask())).error.code, code);
    assert.equal(r.provider.calls.length, 0);
  }
  const r = rig();
  assert.equal((await r.gateway.submit(task({ kind: "finance" }), ask())).error.code, "no_qualified_route");
  assert.equal((await r.gateway.submit(task({ risk: "high" }), ask())).error.code, "no_qualified_route");
});

test("a remote provider cannot be constructed", () => {
  assert.throws(() => createGateway({ upstream: PORTS, providers: [{ id: "x", locality: "remote" }], models: [], registry: [], hardware: {}, limits: { max_concurrent: 1, max_queued: 0 }, meter: meterWith() }), { code: "remote_denied" });
  assert.throws(() => createGateway({ upstream: PORTS, providers: [], models: [] }), /meter/);
});

test("structured output is parsed and checked; bad output is a typed failure", async () => {
  const schema = { type: "object", required: ["n"], additionalProperties: false, properties: { n: { type: "integer" } } };
  const run = async (text, o = {}) => rig({ respond: () => text }).gateway.submit(task(), ask("x", { schema, ...o }));
  assert.deepEqual((await run('{"n":3}')).json, { n: 3 });
  assert.equal((await run("not json")).error.code, "malformed_output");
  assert.equal((await run('{"n":"3"}')).error.code, "schema_mismatch");
  assert.equal((await run('{"n":3,"m":1}')).error.code, "schema_mismatch");
  assert.equal((await run(`{"n":${"1".repeat(100)}}`, { max_output_tokens: 5 })).error.code, "truncated");
  assert.equal((await run("   ", { schema: undefined })).error.code, "empty_output");
});

test("truncated text is a failure unless the caller accepts it", async () => {
  const long = { respond: () => "x".repeat(400) };
  assert.equal((await rig(long).gateway.submit(task(), ask("x", { max_output_tokens: 10 }))).error.code, "truncated");
  const r = await rig(long).gateway.submit(task(), ask("x", { max_output_tokens: 10, allow_truncated: true }));
  assert.equal(r.truncated, true);
  assert.equal(r.tokens_out, 10);
});

test("absent token counts are never treated as metered success", async () => {
  const provider = { ...createScriptedProvider({ model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 } }), generate: async () => { throw new InferenceError("usage_missing"); } };
  const r = rig({ provider });
  assert.equal((await r.gateway.submit(task(), ask())).error.code, "usage_missing");
  const s = r.ledger.events().find((e) => e.kind === "settle");
  assert.equal(s.tokens_basis, "reserved");
  assert.ok(s.tokens_charged > 0);
});

test("cancellation returns at once and releases memory once, only after the backend stops", async () => {
  let finish;
  const base = createScriptedProvider({ model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 } });
  const provider = { ...base, generate: () => new Promise((r) => { finish = () => r({ text: "late", finish_reason: "stop", usage: { prompt_tokens: 1, output_tokens: 1 } }); }) };
  const { gateway, ledger, meter } = rig({ provider });
  const c = new AbortController();
  const p = gateway.submit(task(), ask(), { signal: c.signal });
  await wait(20);
  c.abort();
  assert.equal((await p).error.code, "cancelled");
  assert.ok(meter.snapshot().pools.inference.used_bytes > 0, "memory stays counted while the backend runs");
  assert.equal(gateway.snapshot().scheduler.running, 1);
  finish();
  await gateway.idle();
  assert.equal(meter.snapshot().pools.inference.used_bytes, 0);
  for (const k of ["reserve", "settle", "memory_released"]) assert.equal(kinds(ledger).filter((x) => x === k).length, 1, k);
  assert.equal(ledger.events().find((e) => e.kind === "settle").outcome, "cancelled");
});

test("a timeout, a queued cancellation and an early abort leave nothing reserved", async () => {
  const { gateway, meter, provider } = rig({ latency_ms: 300 });
  assert.equal((await gateway.submit(task(), ask("x", { timeout_ms: 30 }))).error.code, "timeout");
  await gateway.idle();
  const first = gateway.submit(task({ task_id: "task.two" }), ask());
  const c = new AbortController();
  const second = gateway.submit(task({ task_id: "task.three" }), ask(), { signal: c.signal });
  await wait(20); c.abort();
  assert.equal((await second).error.code, "cancelled");
  assert.equal((await first).ok, true);
  assert.equal((await gateway.submit(task({ task_id: "task.four" }), ask(), { signal: AbortSignal.abort() })).error.code, "cancelled");
  await gateway.idle();
  assert.equal(provider.calls.length, 2);
  assert.equal(meter.snapshot().open, 0);
  assert.equal(meter.snapshot().pools.inference.used_bytes, 0);
});

test("a full queue and a repeated attempt are refused", async () => {
  const { gateway } = rig({ latency_ms: 50, gateway: { limits: { max_concurrent: 1, max_queued: 0 } } });
  const a = gateway.submit(task(), ask());
  await wait(10);
  assert.equal((await gateway.submit(task({ task_id: "task.b" }), ask())).error.code, "overloaded");
  assert.equal((await a).ok, true);
  assert.equal((await gateway.submit(task(), ask())).error.code, "duplicate_attempt");
  assert.equal((await gateway.submit(task({ attempt: 1 }), ask())).ok, true);
});

test("the emergency stop cancels running and queued work and refuses new work", async (t) => {
  const switch_file = path.join(tempDir(t), "switch");
  const stoppedFirst = rig({ gateway: { switch_file } });
  assert.equal((await stoppedFirst.gateway.submit(task(), ask())).error.code, "halted");
  stoppedFirst.gateway.close();
  setSwitch(switch_file, "enabled");
  const { gateway, provider } = rig({ latency_ms: 5000, gateway: { switch_file } });
  const running = gateway.submit(task(), ask()), queued = gateway.submit(task({ task_id: "task.b" }), ask());
  await wait(30);
  setSwitch(switch_file, "stopped");
  assert.equal((await running).error.code, "halted");
  assert.equal((await queued).error.code, "halted");
  assert.equal((await gateway.submit(task({ task_id: "task.c" }), ask())).error.code, "halted");
  assert.equal(provider.calls.length, 1);
  await gateway.idle();
  gateway.close();
});

test("a breached budget stops later work for that task only", async () => {
  const meter = meterWith({ task_budget: { max_tokens: 90, max_wall_ms: 1e7, max_steps: 10 } });
  const { gateway } = rig({ meter });
  assert.equal((await gateway.submit(task(), ask("x", { max_output_tokens: 200 }))).error.code, "budget_exceeded");
  assert.equal((await gateway.submit(task({ attempt: 1 }), ask())).error.code, "budget_exceeded");
  assert.equal((await gateway.submit(task({ task_id: "task.other" }), ask())).ok, true);
});

test("token counts that are too low for the text fail the run and are charged in full", async () => {
  const lie = (output_tokens, prompt_tokens, size) => {
    const p = createScriptedProvider({ model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 } });
    return { ...p, async generate(call, o) { await p.generate(call, o); note({ tokens_in: prompt_tokens, tokens_out: output_tokens, finish_reason: "stop" }); return { text: "x".repeat(size), finish_reason: "stop", usage: { prompt_tokens, output_tokens } }; } };
  };
  for (const [out, prompt, size, content] of [[1, 1, 200_000, "hello"], [5, 1, 20, "word ".repeat(200)]]) {
    const { gateway, ledger } = rig({ provider: lie(out, prompt, size) }), r = await gateway.submit(task(), ask(content));
    assert.deepEqual([r.ok, r.error.code, r.error.detail], [false, "backend_error", "token_counts_too_low"]);
    const [reserve, settle] = ledger.events();
    assert.deepEqual([settle.tokens_basis, settle.tokens_charged], ["reserved", reserve.tokens_reserved]);
  }
  const fine = rig({ provider: lie(2, 2, 400) });
  assert.equal((await fine.gateway.submit(task(), ask())).ok, true);
});
