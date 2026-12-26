import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { acceptedTasks, costReport, percentile } from "../../src/telemetry/economics.mjs";
import { openLedger } from "../../src/telemetry/ledger.mjs";
import { readSwitch, setSwitch } from "../../src/telemetry/kill-switch.mjs";
import { createMeter } from "../../src/telemetry/meter.mjs";
import { tempDir } from "../support/repo.mjs";

const GB = 1e9;
const big = { max_tokens: 1e6, max_wall_ms: 1e9, max_steps: 1000 };
const pools = { inference: { memory_bytes: 10 * GB, machine: "machine.a" }, simulation: { memory_bytes: 2 * GB, machine: "machine.a" } };
const make = (o = {}) => createMeter({ ledger: openLedger(), pools, task_budget: big, run_budget: big, ...o });
const want = (task_id, o = {}) => ({ task_id, attempt: 0, model_id: "m", tokens: 100, wall_ms: 1000, shared_bytes: 6 * GB, own_bytes: 1 * GB, ...o });

test("prompts, paths, secrets and free text have no field to be written to", (t) => {
  const file = path.join(tempDir(t), "l.jsonl");
  const ledger = openLedger({ file });
  const canary = "CANARY sk-secret /home/someone/private";
  const base = { event_id: "halt:1", kind: "halt", reason: "operator" };
  const code = (e) => { try { ledger.append(e); return "ok"; } catch (x) { assert.ok(!String(x.message).includes("CANARY") && !String(x.message).includes("/home")); return x.code; } };
  assert.equal(code({ ...base, prompt: canary }), "field_not_allowed");
  assert.equal(code({ ...base, [canary]: 1 }), "field_not_allowed");
  assert.equal(code({ ...base, reason: canary }), "field_invalid");
  assert.equal(code({ ...base, model_id: "/home/someone/m.gguf" }), "field_invalid");
  assert.equal(code({ ...base, error_code: canary }), "field_invalid");
  assert.equal(code({ event_id: "x", kind: "settle" }), "field_missing");
  assert.equal(code(base), "ok");
  assert.ok(!fs.readFileSync(file, "utf8").includes("CANARY"));
  ledger.close();
});

test("the ledger detects edits, drops a torn tail and treats repeats as one event", (t) => {
  const file = path.join(tempDir(t), "l.jsonl");
  let l = openLedger({ file });
  l.append({ event_id: "halt:1", kind: "halt", reason: "operator" });
  assert.equal(l.append({ event_id: "halt:1", kind: "halt", reason: "operator" }).duplicate, true);
  assert.throws(() => l.append({ event_id: "halt:1", kind: "halt", reason: "other" }), { code: "event_conflict" });
  l.append({ event_id: "resume:1", kind: "resume", actor: "owner", reason: "checked" });
  l.close();
  assert.throws(() => l.append({ event_id: "halt:2", kind: "halt", reason: "operator" }), { code: "ledger_unavailable" });
  fs.appendFileSync(file, '{"seq":2,"pre');
  l = openLedger({ file });
  assert.equal(l.recovered_torn_line, true);
  assert.equal(l.events().length, 2);
  l.close();
  const good = fs.readFileSync(file, "utf8");
  fs.writeFileSync(file, good.replace("operator", "operatoR".toLowerCase() + "x"));
  assert.throws(() => openLedger({ file }), { code: "ledger_corrupt" });
  fs.writeFileSync(file, good.split("\n").slice(1).join("\n"));
  assert.throws(() => openLedger({ file }), { code: "ledger_corrupt" });
});

test("one ledger has one writer, also across processes, and a dead writer frees it", (t) => {
  const file = path.join(tempDir(t), "l.jsonl"), e = (n) => ({ event_id: `halt:${n}`, kind: "halt", reason: "operator" });
  const first = openLedger({ file });
  first.append(e(1));
  assert.throws(() => openLedger({ file }), { code: "ledger_locked" });
  const module = JSON.stringify(new URL("../../src/telemetry/ledger.mjs", import.meta.url).href);
  const other = (body) => spawnSync(process.execPath, ["--no-warnings", "--input-type=module", "-e", `import { openLedger } from ${module}; const file = ${JSON.stringify(file)}; ${body}`], { encoding: "utf8" });
  assert.equal(other('try { openLedger({ file }); console.log("open"); } catch (x) { console.log(x.code); }').stdout, "ledger_locked\n");
  first.append(e(2));
  first.close();
  assert.equal(other(`openLedger({ file }).append(${JSON.stringify(e(3))}); process.kill(process.pid, "SIGKILL");`).signal, "SIGKILL");
  const last = openLedger({ file });
  assert.equal(last.events().length, 3);
  last.close();
});

test("a ledger that lost its last lines, or its record of them, is refused", (t) => {
  const file = path.join(tempDir(t), "l.jsonl"), l = openLedger({ file });
  for (const n of [1, 2, 3]) l.append({ event_id: `halt:${n}`, kind: "halt", reason: "operator" });
  l.close();
  const lines = fs.readFileSync(file, "utf8").split("\n");
  const refused = (text) => { fs.writeFileSync(file, text); assert.throws(() => openLedger({ file }), { code: "ledger_corrupt" }); };
  refused(`${lines[0]}\n`);
  refused(`${lines[0]}\n${lines[1]}\n${lines[2].slice(0, 30)}`);
  refused("");
  fs.writeFileSync(file, lines.join("\n"));
  fs.renameSync(`${file}.head`, `${file}.old`);
  assert.throws(() => openLedger({ file }), { code: "ledger_corrupt" });
  fs.renameSync(`${file}.old`, `${file}.head`);
  const again = openLedger({ file });
  assert.equal(again.events().length, 3);
  again.close();
});

test("disk pressure stops dispatch, leaves the file readable and never reports success", (t) => {
  const file = path.join(tempDir(t), "l.jsonl");
  let full = false;
  const io = { ...fs, writeSync(fd, s) { if (!full) return fs.writeSync(fd, s); fs.writeSync(fd, s.slice(0, 20)); throw Object.assign(new Error("full"), { code: "ENOSPC" }); } };
  const ledger = openLedger({ file, io }), m = make({ ledger });
  const a = m.reserve(want("task.a"));
  full = true;
  assert.equal(m.reserve(want("task.b")).code, "meter_unavailable");
  assert.throws(() => m.settle(a.reservation_id, { outcome: "completed" }), { code: "ledger_unavailable" });
  assert.equal(m.reserve(want("task.c")).code, "meter_unavailable");
  m.halt();
  assert.equal(m.snapshot().halted, "operator");
  ledger.close();
  const again = openLedger({ file });
  assert.equal(again.events().length, 1);
  again.close();
});

test("two requests share weights but each adds its own cache; pools do not mix", () => {
  const m = make();
  assert.equal(m.reserve(want("task.a", { own_bytes: 2 * GB })).ok, true);
  assert.equal(m.reserve(want("task.b", { own_bytes: 2 * GB })).ok, true);
  assert.equal(m.snapshot().pools.inference.used_bytes, 10 * GB);
  assert.equal(m.reserve(want("task.c", { own_bytes: 1 })).reason, "pool_full");
  assert.equal(m.reserve(want("task.d", { pool: "simulation", shared_bytes: 0, own_bytes: 2 * GB })).ok, true);
  assert.equal(m.reserve(want("task.e", { pool: "simulation", shared_bytes: 0, own_bytes: 1 })).reason, "pool_full");
  assert.equal(m.reserve(want("task.f", { pool: "constructor" })).reason, "unknown_pool");
  assert.throws(() => make({ pools: { inference: { memory_bytes: GB } } }), /machine/);
});

test("a second completion changes nothing", () => {
  const m = make();
  const { reservation_id: r } = m.reserve(want("task.a"));
  assert.equal(m.settle(r, { outcome: "completed", tokens_in: 10, tokens_out: 5, wall_ms: 20 }).tokens_charged, 15);
  assert.deepEqual(m.settle(r, { outcome: "failed", tokens_in: 99, tokens_out: 99 }), { ok: true, duplicate: true });
  assert.deepEqual(m.settle("task.x:0", { outcome: "completed" }), { ok: false, duplicate: false });
  assert.equal(m.snapshot().run.tokens, 15);
  assert.equal(m.releaseMemory(r), false);
  assert.equal(m.reserve(want("task.a")).code, "duplicate_attempt");
});

test("a dead worker's reservation is closed at full charge after a restart", (t) => {
  const file = path.join(tempDir(t), "l.jsonl");
  const l1 = openLedger({ file });
  make({ ledger: l1, owner: "run-1" }).reserve(want("task.a"));
  l1.close();
  const l2 = openLedger({ file });
  const m = make({ ledger: l2, owner: "run-2" });
  assert.equal(m.snapshot().pools.inference.used_bytes, 7 * GB);
  assert.deepEqual(m.recover(), ["task.a:0"]);
  assert.deepEqual(m.recover(), []);
  assert.equal(m.snapshot().pools.inference.used_bytes, 0);
  assert.equal(m.snapshot().run.tokens, 100);
  assert.equal(l2.events().find((e) => e.kind === "settle").outcome, "orphaned");
  l2.close();
});

test("a breach is recorded, survives a restart and blocks only its scope", () => {
  const ledger = openLedger();
  const o = { ledger, task_budget: { ...big, max_tokens: 150 }, run_budget: { ...big, max_steps: 3 } };
  const m = make(o);
  m.reserve(want("task.a", { own_bytes: 0 }));
  assert.equal(m.reserve(want("task.a", { attempt: 1 })).reason, "task_tokens_budget");
  assert.equal(make(o).reserve(want("task.a", { attempt: 2, tokens: 1 })).code, "budget_exceeded");
  assert.equal(m.reserve(want("task.b", { own_bytes: 0 })).ok, true);
  const r = m.reserve(want("task.c", { own_bytes: 0 }));
  m.settle(r.reservation_id, { outcome: "completed", tokens_in: 1000, tokens_out: 1000 });
  assert.equal(m.snapshot().breached["task.c"], "task_actual_over_budget");
  assert.equal(m.reserve(want("task.d", { own_bytes: 0 })).reason, "run_steps_budget");
  assert.equal(m.reserve(want("task.e", { own_bytes: 0, tokens: 1 })).reason, "run_steps_budget");
});

test("a halt reaches listeners and needs a named person to resume", () => {
  const m = make(); const heard = [];
  m.onHalt((r) => heard.push(r));
  m.halt("operator");
  assert.equal(m.reserve(want("task.a")).code, "halted");
  assert.throws(() => m.resume({ reason: "checked" }));
  m.resume({ actor: "actor.owner", reason: "checked" });
  assert.equal(m.reserve(want("task.a")).ok, true);
  assert.deepEqual(heard, ["operator"]);
});

test("a short write is finished, and one that cannot finish is a failure", (t) => {
  const file = path.join(tempDir(t), "l.jsonl"), event = (n) => ({ event_id: `halt:${n}`, kind: "halt", reason: "operator" });
  let l = openLedger({ file, io: { ...fs, writeSync: (fd, b) => fs.writeSync(fd, b.subarray ? b.subarray(0, 20) : b.slice(0, 20)) } });
  l.append(event(1)); l.append(event(2)); l.close();
  l = openLedger({ file });
  assert.deepEqual([l.events().length, l.recovered_torn_line], [2, false]);
  l.close();
  let first = true;
  l = openLedger({ file, io: { ...fs, writeSync: (fd, b) => { if (!first) return 0; first = false; return fs.writeSync(fd, b.slice(0, 20)); } } });
  assert.throws(() => l.append(event(3)));
  assert.equal(l.events().length, 2);
  l.close();
  l = openLedger({ file });
  assert.equal(l.events().length, 2);
  l.close();
});

test("a missing or unreadable switch means stopped", (t) => {
  const f = path.join(tempDir(t), "s");
  assert.equal(readSwitch(f), "stopped");
  setSwitch(f, "enabled"); assert.equal(readSwitch(f), "enabled");
  fs.writeFileSync(f, "enabled?"); assert.equal(readSwitch(f), "stopped");
  assert.throws(() => setSwitch(f, "on"));
});

const settle = (task_id, attempt, o = {}) => ({ kind: "settle", task_id, attempt, outcome: "completed", wall_ms: 3_600_000, energy_wh: 100, ...o });
const review = (task_id, actor, decision, review_minutes = 30) => ({ kind: "review", task_id, actor, decision, review_minutes });
const rates = { currency: "USD", amortization_micros_per_hour: 100_000, energy_micros_per_kwh: 200_000, services_micros: 0, review_micros_per_hour: 60_000_000 };

test("cost counts retries and rejected work, and only an independent review accepts", () => {
  const events = [settle("a", 0, { outcome: "failed" }), settle("a", 1), settle("b", 0), settle("c", 0), review("a", "r1", "accepted"), review("b", "r1", "rejected"), review("c", "writer", "accepted")];
  const writers = { a: ["writer"], b: ["writer"], c: ["writer"] };
  assert.deepEqual(acceptedTasks(events, { writers }), ["a"]);
  const r = costReport(events, rates, { writers });
  // 4 h x 0.10 + 0.4 kWh x 0.20 + 1.5 h x 60 = 0.40 + 0.08 + 90
  assert.equal(r.total_micros, 90_480_000);
  assert.equal(r.per_accepted_micros, 90_480_000);
  assert.deepEqual([r.attempts, r.failed_attempts, r.accepted, r.per_accepted_status], [4, 1, 1, "known"]);
  /* Without a list of writers, a self-review looks like an independent one. */
  const unknown = costReport([settle("a", 0), review("a", "r1", "accepted")], rates);
  assert.deepEqual([unknown.accepted, unknown.per_accepted_micros, unknown.per_accepted_status, unknown.missing], [0, null, "unknown", ["writers"]]);
});

test("work that was reserved and never settled makes the cost unknown", () => {
  const events = [{ kind: "reserve", task_id: "a", attempt: 0, reservation_id: "a:0" }, { ...settle("a", 1), reservation_id: "a:1" }, { ...review("a", "r", "accepted"), attempt: 1 }], opts = { writers: { a: ["w"] } };
  const r = costReport(events, rates, opts);
  assert.deepEqual([r.unsettled_attempts, r.total_micros, r.per_accepted_status, r.missing], [1, null, "unknown", ["unsettled_attempts"]]);
  assert.equal(costReport([...events, { ...settle("a", 0, { outcome: "orphaned" }), reservation_id: "a:0" }], rates, opts).per_accepted_status, "known");
});

test("a rejected attempt that is repaired counts as one accepted task with the cost of both", () => {
  const writers = { a: ["w"] }, at = (attempt, decision, actor = "r1") => ({ ...review("a", actor, decision), attempt });
  const events = [settle("a", 0), at(0, "rejected"), settle("a", 1), at(1, "accepted")], r = costReport(events, rates, { writers });
  assert.deepEqual([r.attempts, r.accepted, r.per_accepted_micros === r.total_micros, r.per_accepted_status], [2, 1, true, "known"]);
  assert.deepEqual(acceptedTasks([at(0, "accepted"), at(1, "rejected")], { writers }), []);
  assert.deepEqual(acceptedTasks([at(1, "accepted"), at(1, "rejected", "r2")], { writers }), []);
  assert.deepEqual(acceptedTasks([at(1, "accepted"), review("a", "r2", "rejected")], { writers }), [], "a rejection of the whole task stays");
  assert.deepEqual(acceptedTasks([at(0, "rejected"), at(1, "accepted", "w")], { writers }), []);
  const nobody = costReport(events, rates, { writers: { a: [] } });
  assert.deepEqual([nobody.accepted, nobody.per_accepted_status, nobody.missing], [0, "unknown", ["writers"]]);
});

test("one reviewer can review two attempts, and cannot change a review", () => {
  const ledger = openLedger(), m = make({ ledger });
  m.review({ task_id: "t", attempt: 0, actor: "r", decision: "rejected" });
  m.review({ task_id: "t", attempt: 1, actor: "r", decision: "accepted" });
  assert.deepEqual(acceptedTasks(ledger.events(), { writers: { t: ["w"] } }), [], "no attempt has run");
  for (const attempt of [0, 1]) m.settle(m.reserve(want("t", { attempt })).reservation_id, { outcome: "completed", tokens_in: 1, tokens_out: 1 });
  assert.deepEqual(acceptedTasks(ledger.events(), { writers: { t: ["w"] } }), ["t"]);
  assert.throws(() => m.review({ task_id: "t", attempt: 1, actor: "r", decision: "rejected" }), { code: "event_conflict" });
});

test("a missing input makes cost unknown and zero acceptances make it undefined", () => {
  const events = [settle("a", 0, { energy_wh: undefined }), review("a", "r", "accepted")];
  const r = costReport(events, rates, { writers: { a: ["w"] } });
  assert.deepEqual([r.total_micros, r.per_accepted_status, r.missing], [null, "unknown", ["energy_wh"]]);
  assert.deepEqual(costReport(events, {}).missing.includes("services_micros"), true);
  const none = costReport([settle("a", 0), review("a", "r", "rejected")], rates);
  assert.deepEqual([none.per_accepted_micros, none.per_accepted_status], [null, "undefined"]);
});

test("percentiles use nearest rank and report missing values", () => {
  assert.equal(percentile([], 95), null);
  assert.equal(percentile([5, 1, 3], 50), 3);
  assert.equal(percentile(Array.from({ length: 100 }, (_, i) => i + 1), 95), 95);
  assert.equal(costReport([settle("a", 0, { ttft_ms: null }), settle("b", 0, { ttft_ms: 4 })], rates).latency_ms.ttft.missing, 1);
});

test("an acceptance of work that never ran, or failed, is not counted and makes the cost per task unknown", () => {
  const writers = { a: ["w"], b: ["w"] }, of = (task, attempt) => ({ ...review(task, "r", "accepted"), ...(attempt === undefined ? {} : { attempt }) });
  const get = (...events) => { const r = costReport(events, rates, { writers }); return [r.accepted, r.per_accepted_micros, r.per_accepted_status, r.missing]; };
  assert.deepEqual(get(settle("a", 0), of("a", 0), of("b", 0)), [1, null, "unknown", ["accepted_work"]]);
  assert.deepEqual(get(settle("a", 0), of("a", 7)), [0, null, "unknown", ["accepted_work"]]);
  for (const outcome of ["failed", "orphaned"]) assert.deepEqual(get(settle("a", 0, { outcome }), of("a", 0)), [0, null, "unknown", ["accepted_work"]]);
  assert.deepEqual(get(settle("a", 0), settle("a", 1, { outcome: "failed" }), of("a")), [0, null, "unknown", ["accepted_work"]]);
  assert.equal(get(settle("a", 0, { outcome: "failed" }), settle("a", 1), of("a"))[0], 1);
  assert.equal(get(settle("a", 0), { ...of("a", 0), actor: "W" })[0], 0, "a writer under another spelling is still the writer");
});
