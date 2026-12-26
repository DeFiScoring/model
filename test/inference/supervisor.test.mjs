import test from "node:test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { createSupervisor } from "../../src/inference/supervisor.mjs";
import { sha256 } from "../../src/lib/canonical.mjs";
import { tempDir } from "../support/repo.mjs";
import { ask, rig, task } from "./support.mjs";

const codeOf = (p) => p.then(() => "ok", (e) => e.code);
function setup(t, sizes, o = {}) {
  const root = tempDir(t), log = [], servers = new Map();
  const models = Object.entries(sizes).map(([id, required_bytes]) => { writeFileSync(path.join(root, id), id); return { model_id: id, required_bytes, weights_sha256: sha256(id), max_output_tokens: 10, target: { dialect: "llama.cpp", model_root: root, model_file: id, alias: id, context_tokens: 100 } }; });
  const start = async (target) => {
    log.push(`start ${target.alias}`);
    if (o.fail?.(target.alias)) { const { InferenceError } = await import("../../src/inference/errors.mjs"); throw new InferenceError("backend_unavailable"); }
    await new Promise(setImmediate);
    let end; const exit = new Promise((r) => { end = r; });
    const s = { endpoint: `unix:/${target.alias}.sock`, cold_load_ms: 1, exit, crash: () => end(), stop: async () => { log.push(`stop ${target.alias}`); end(); } };
    servers.set(target.alias, s);
    return s;
  };
  const clock = { ms: 0 };
  const sup = createSupervisor({ models, budget_bytes: 100, start, now: () => ++clock.ms, ...o });
  t.after(() => sup.close());
  return { sup, log, servers, root, clock };
}

test("a model loads once, and the idle one used longest ago makes room", async (t) => {
  const f = setup(t, { a: 40, b: 40, c: 40 });
  const [x, y] = await Promise.all([f.sup.acquire("a"), f.sup.acquire("a")]);
  assert.deepEqual(f.log, ["start a"]);
  x.release(); y.release(); y.release();
  (await f.sup.acquire("b")).release();
  (await f.sup.acquire("a")).release();
  (await f.sup.acquire("c")).release();
  assert.deepEqual(f.log, ["start a", "start b", "stop b", "start c"]);
  assert.deepEqual([f.sup.snapshot().held_bytes, f.sup.snapshot().counts.evictions], [80, 1]);
});

test("a model in use is never evicted, and a refusal evicts nobody", async (t) => {
  const f = setup(t, { a: 60, b: 30, c: 60, huge: 101 });
  const a = await f.sup.acquire("a");
  (await f.sup.acquire("b")).release();
  assert.equal(await codeOf(f.sup.acquire("c")), "insufficient_memory");
  assert.deepEqual(f.log, ["start a", "start b"], "stopping b would not have made enough room");
  assert.equal(await codeOf(f.sup.acquire("huge")), "insufficient_memory");
  assert.equal(await codeOf(f.sup.acquire("nobody")), "model_not_approved");
  a.release();
  (await f.sup.acquire("c")).release();
  assert.ok(f.sup.snapshot().held_bytes <= 100);
});

test("two requests at once cannot both take the last memory", async (t) => {
  const f = setup(t, { a: 60, b: 60 });
  const r = await Promise.allSettled([f.sup.acquire("a"), f.sup.acquire("b")]);
  assert.deepEqual(r.map((x) => x.status), ["fulfilled", "rejected"]);
  assert.equal(f.sup.snapshot().held_bytes, 60);
  assert.deepEqual(f.sup.snapshot().models.map((m) => m.users), [1, 0]);
});

test("a crashed server is started again, but not for ever", async (t) => {
  const f = setup(t, { a: 10 }, { max_restarts: 2, restart_window_ms: 1000 });
  for (let i = 0; i < 3; i++) { (await f.sup.acquire("a")).release(); f.servers.get("a").crash(); await new Promise(setImmediate); }
  assert.equal(await codeOf(f.sup.acquire("a")), "backend_unavailable");
  assert.equal(f.log.length, 3);
  assert.equal(f.sup.snapshot().held_bytes, 0, "a dead server holds no memory");
  f.clock.ms += 2000;
  assert.equal(await codeOf(f.sup.acquire("a")), "ok");
  const g = setup(t, { a: 10 }, { max_restarts: 1, fail: () => true });
  assert.deepEqual([await codeOf(g.sup.acquire("a")), await codeOf(g.sup.acquire("a")), await codeOf(g.sup.acquire("a")), g.log.length], [...Array(3).fill("backend_unavailable"), 2]);
  g.sup.reset("a"); await codeOf(g.sup.acquire("a"));
  assert.equal(g.log.length, 3);
});

test("changed weights are refused at every start", async (t) => {
  const f = setup(t, { a: 10 });
  (await f.sup.acquire("a")).release();
  writeFileSync(path.join(f.root, "a"), "other");
  f.servers.get("a").crash(); await new Promise(setImmediate);
  assert.equal(await codeOf(f.sup.acquire("a")), "backend_identity_mismatch");
  assert.equal(f.log.length, 1);
});

test("jobs are grouped by model, so mixed work loads each model once", async (t) => {
  const jobs = ["a", "b", "a", "b", "a"].map((model_id, n) => ({ model_id, n }));
  const f = setup(t, { a: 60, b: 60 });
  const r = await f.sup.runGrouped(jobs, async (j) => { if (j.n === 3) throw new Error("x"); return j.n; });
  assert.deepEqual(r.map((x) => (x.ok ? x.value : x.code)), [0, 1, 2, "backend_error", 4]);
  assert.equal(f.log.filter((x) => x.startsWith("start")).length, 2);
  const g = setup(t, { a: 60, b: 60 });
  for (const j of jobs) (await g.sup.acquire(j.model_id)).release();
  assert.equal(g.log.filter((x) => x.startsWith("start")).length, 5, "in the order given, every job loads again");
});

test("close stops every server and refuses later work", async (t) => {
  const f = setup(t, { a: 10, b: 10 });
  await f.sup.acquire("a"); await f.sup.acquire("b");
  await f.sup.close();
  assert.deepEqual([f.log.filter((x) => x.startsWith("stop")).length, await codeOf(f.sup.acquire("a"))], [2, "halted"]);
});

test("a preview arrives in pieces, never with a schema and never after a stop", async () => {
  const got = [], a = rig({ respond: () => "hello there" });
  const r = await a.gateway.submit(task(), ask(), { on_text: (x) => got.push(x) });
  assert.deepEqual([r.ok, got.join("")], [true, "hello there"]);
  const s = await a.gateway.submit(task({ attempt: 1 }), ask("x", { schema: { type: "object" } }), { on_text: () => {} });
  assert.deepEqual([s.error.code, a.provider.calls.length], ["invalid_request", 1]);
  const broken = await a.gateway.submit(task({ attempt: 2 }), ask(), { on_text: () => { throw new Error("display"); } });
  assert.equal(broken.ok, true);
  const late = [], c = new AbortController(), slow = rig({ latency_ms: 0, respond: async () => { c.abort(); await new Promise((x) => setTimeout(x, 10)); return "late"; } });
  const l = await slow.gateway.submit(task(), ask(), { signal: c.signal, on_text: (x) => late.push(x) });
  await new Promise((x) => setTimeout(x, 30));
  assert.deepEqual([l.error.code, late], ["cancelled", []]);
});

test("a server that uses more than it reserved is stopped and stays refused until somebody corrects it", async (t) => {
  const used = { a: 30, b: 10 }, f = setup(t, { a: 40, b: 40 }, { memory_of: (s) => used[/\/(\w)\.sock/.exec(s.endpoint)[1]] });
  const a = await f.sup.acquire("a"), again = await f.sup.acquire("a");
  used.a = 41;
  await a.release();
  assert.deepEqual(f.log, ["start a"], "a request that is still running keeps its server");
  assert.equal(await codeOf(f.sup.acquire("a")), "insufficient_memory");
  await again.release();
  assert.deepEqual([f.log, f.sup.snapshot().held_bytes], [["start a", "stop a"], 0]);
  used.b = 41;
  assert.equal(await codeOf(f.sup.acquire("b")), "insufficient_memory");
  assert.equal(f.sup.snapshot().counts.over_reservation, 2);
  used.a = 20; f.sup.reset("a");
  assert.equal(await codeOf(f.sup.acquire("a")), "ok");
  // Memory that cannot be read is not called a fault.
  used.b = null; f.sup.reset("b");
  assert.equal(await codeOf(f.sup.acquire("b")), "ok");
});

test("forget stops the server after its last user, and the next request gets a new process", async (t) => {
  const f = setup(t, { a: 10 }), [x, y] = [await f.sup.acquire("a"), await f.sup.acquire("a")];
  await x.release({ forget: true });
  assert.deepEqual(f.log, ["start a"]);
  await y.release();
  assert.deepEqual(f.log, ["start a", "stop a"]);
  await (await f.sup.acquire("a")).release();
  assert.deepEqual([f.log, f.sup.snapshot().counts.crashes, f.sup.snapshot().counts.forgotten], [["start a", "stop a", "start a"], 0, 1]);
  // A request that arrives while the old process is being stopped waits for the new one.
  const z = await f.sup.acquire("a"), gone = z.release({ forget: true }), next = await f.sup.acquire("a");
  await gone;
  assert.equal(next.model_id, "a");
  assert.ok(f.sup.snapshot().models[0].state === "ready");
});
