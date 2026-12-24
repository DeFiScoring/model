// A request must end at its deadline, on cancellation and on a halt, and must leave no reservation behind.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { createLoopbackProvider } from "../../src/inference/providers/loopback.mjs";
import { schemaProblems } from "../../src/inference/structured.mjs";
import { setSwitch } from "../../src/telemetry/kill-switch.mjs";
import { tempDir } from "../support/repo.mjs";
import { allowBroker, ask, entry, fakeServer, rig, say, sse, task } from "./support.mjs";

const provider = (endpoint, o = {}) => createLoopbackProvider({ id: "lb", dialect: "llama.cpp", endpoint, model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024, ...o } });
const SCHEMA = { type: "object", properties: { a: { type: "integer" } } };
const never = () => new Promise(() => {});
const within = (p, ms = 2000) => Promise.race([p, new Promise((r) => { setTimeout(() => r({ error: { code: "STILL_PENDING" } }), ms); })]);
const clean = (meter) => { const s = meter.snapshot(); assert.deepEqual([s.open, s.pools.inference.used_bytes], [0, 0]); };

test("a server that never answers cannot hold a request past its deadline, a cancellation or a halt", async (t) => {
  const s = await fakeServer(t, () => {}, { health: () => {} });
  for (const [code, act, timeout_ms] of [["timeout", () => {}, 80], ["cancelled", (g, ac) => ac.abort(), 5000], ["halted", (g) => g.halt(), 5000]]) {
    const { gateway, meter } = rig({ provider: provider(s.endpoint) }), ac = new AbortController();
    const p = gateway.submit(task(), ask("x", { schema: SCHEMA, timeout_ms }), { signal: ac.signal });
    await new Promise((r) => { setTimeout(r, 30); });
    act(gateway, ac);
    assert.equal((await within(p)).error.code, code);
    await gateway.idle(); clean(meter);
  }
});

test("a broker that never answers cannot hold a request or an embedding", async (t) => {
  const s = await fakeServer(t, () => {});
  const { gateway, meter } = rig({ provider: provider(s.endpoint, { embeddings: true }), gateway: { broker: { authorize: never } } });
  assert.equal((await within(gateway.submit(task(), ask("x", { timeout_ms: 50 })))).error.code, "timeout");
  assert.equal((await within(gateway.embed(task(), { model_id: "tiny", texts: ["a"], timeout_ms: 50 }))).error.code, "timeout");
  clean(meter);
});

test("a caller that leaves during either permission check leaves no reservation", async () => {
  for (const at of [0, 1]) {
    const ac = new AbortController(); let n = 0;
    const broker = { authorize: async (p) => { if (n++ === at) ac.abort(); return allowBroker.authorize(p); } };
    const { gateway, meter, provider: p } = rig({ gateway: { broker } });
    assert.equal((await gateway.submit(task(), ask(), { signal: ac.signal })).error.code, "cancelled");
    await gateway.idle(); clean(meter);
    assert.equal(p.calls.length, 0);
  }
});

test("impossible numbers from a backend are unknown, and the reservation is still settled", async (t) => {
  let chunks;
  const s = await fakeServer(t, (r, res) => sse(res, chunks));
  const go = async () => { const g = rig({ provider: provider(s.endpoint) }), r = await g.gateway.submit(task(), ask()); await g.gateway.idle(); clean(g.meter); return r; };
  chunks = say("hi", { usage: { prompt_tokens: -1, completion_tokens: 3 } });
  assert.equal((await go()).error.code, "usage_missing");
  chunks = say("hi"); chunks[2].timings = { predicted_ms: -1, prompt_ms: 1 };
  assert.equal((await go()).ok, true);
});

test("a malformed schema is refused before a run, and an undefined field is the same as an absent one", async () => {
  for (const bad of [{ required: 5 }, { required: [1] }, { enum: "ab" }, { enum: [] }, { maxLength: -1 }, { minimum: "0" }, { items: 3 }]) assert.ok(schemaProblems(bad).length, JSON.stringify(bad));
  const g = rig();
  assert.equal((await g.gateway.submit(task(), ask("x", { schema: { type: "object", required: 5 } }))).error.code, "invalid_request");
  assert.equal(g.provider.calls.length, 0);
  assert.equal((await g.gateway.submit(task(), ask("x", { schema: undefined, stop: undefined }))).ok, true);
  await g.gateway.idle(); clean(g.meter);
});

test("a halt or a cancellation stops an embedding, and embeddings count against the concurrency limit", { timeout: 20_000 }, async (t) => {
  let open = 0;
  const s = await fakeServer(t, (r, res) => { open++; res.on("close", () => { open--; }); });
  const file = path.join(tempDir(t), "switch"); setSwitch(file, "enabled");
  const { gateway, meter } = rig({ provider: provider(s.endpoint, { embeddings: true }), gateway: { switch_file: file } });
  const embed = (attempt, o) => gateway.embed(task({ attempt }), { model_id: "tiny", texts: ["a"] }, o);
  const until = async (n) => { while (open !== n) await new Promise((r) => { setTimeout(r, 5); }); };
  const ac = new AbortController(), one = embed(0, { signal: ac.signal });
  await until(1);
  assert.equal((await embed(1)).error.code, "overloaded");
  const waiting = gateway.submit(task({ task_id: "task.two" }), ask("x", { timeout_ms: 60 }));
  assert.equal((await within(waiting)).error.code, "timeout", "a generation waits for the slot");
  ac.abort();
  assert.equal((await within(one)).error.code, "cancelled");
  await until(0);
  const two = embed(2);
  await until(1);
  setSwitch(file, "stopped");
  assert.equal((await within(two)).error.code, "halted");
  await until(0); clean(meter);
});

test("the qualified model bytes must be the ones that are served", async () => {
  const g = rig();
  assert.equal((await g.gateway.submit(task({ model_id: "tiny", model_digest: "2".repeat(64) }), ask())).error.code, "backend_identity_mismatch");
  assert.equal(g.provider.calls.length, 0);
  assert.equal((await g.gateway.submit(task({ model_id: "tiny", model_digest: "1".repeat(64) }), ask())).ok, true);
  assert.throws(() => rig({ gateway: { registry: [entry("tiny", { digest: "2".repeat(64) })] } }), { code: "backend_identity_mismatch" });
});
