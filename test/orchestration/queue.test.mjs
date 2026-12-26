import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { copyFileSync, readFileSync } from "node:fs";
import path from "node:path";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { PAUSE, leaseWhenFree, pause } from "../../src/orchestration/queue.mjs";
import { runTask } from "../../src/orchestration/run.mjs";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { at, human, lead, readTask, secure, task, verify, writer, writer2 } from "./kit.mjs";

const code = (c) => ({ code: c }), WT = "wt.shared", tick = () => new Date().toISOString();
function open(t, limits = {}) {
  const file = path.join(tempDir(t), "tasks.sqlite"), anchor = path.join(tempDir(t), "anchor.json"), s = new TaskStore(file, { anchor, authenticate: (e) => e, ...limits });
  t.after(() => s.close());
  return { file, anchor, s, add: (...ids) => ids.forEach((id) => { const x = task(id); s.propose(x, lead, at()); s.accept(x.id, lead, at()); }) };
}
const hold = (s, id, o = {}) => s.lease(`task.${id}`, { worktree: WT, actor: writer, ttlMs: 3600_000, ...o }, o.now ?? tick());
const wait = (s, id, o = {}) => leaseWhenFree(s, `task.${id}`, { worktree: WT, actor: writer, ttlMs: 60000, waitMs: 20000, clock: tick, ...o });
const sleep = (n) => new Promise((ok) => setTimeout(ok, n));
/** Waits until n tasks stand in the queue, seen from the place that a new one would get. */
const queued = async (s, n, clock = tick) => { for (let i = 0; i < 2000; i++) { if (s.turn("task.a", { worktree: WT, actor: writer, ticket: Number.MAX_SAFE_INTEGER }, clock()).ahead >= n) return; await sleep(2); } assert.fail("nobody waits"); };

test("waiting tasks get the worktree in the order in which they asked", async (t) => {
  const { s, add } = open(t), order = []; add("a", "b", "c", "d"); hold(s, "a");
  const go = (id) => wait(s, id).then((l) => { order.push([id, l.fencing_token]); s.cancel(`task.${id}`, lead, tick()); });
  const all = []; for (const [i, id] of ["d", "b", "c"].entries()) { all.push(go(id)); await queued(s, i + 1); }
  // Someone who does not queue cannot go first, also when the worktree is free.
  add("e"); s.cancel("task.a", lead, tick());
  assert.throws(() => hold(s, "e"), code("worktree_is_awaited"));
  await Promise.all(all);
  assert.deepEqual(order, [["d", 2], ["b", 3], ["c", 4]]);
  assert.equal(hold(s, "e").fencing_token, 5);
});
test("a wait is bounded and leaves no place behind", async (t) => {
  const { s, add } = open(t); add("a", "b"); hold(s, "a");
  const from = performance.now();
  await assert.rejects(wait(s, "b", { waitMs: 60 }), { kind: "unavailable", code: "wait_timed_out" });
  assert.ok(performance.now() - from < 5000);
  assert.equal(s.turn("task.b", { worktree: WT, actor: writer, ticket: 99 }, tick()).ahead, 0);
  assert.equal(s.get("task.b").state, "scoped");
  for (const o of [{ waitMs: -1 }, { waitMs: NaN }, { holdMs: 1 }]) await assert.rejects(wait(s, "b", o), code("bad_wait"));
});
test("cancel, abort and an emergency halt each end the wait without a lease", async (t) => {
  const { s, add } = open(t); add("a", "b", "c", "d"); hold(s, "a");
  let halted = null; const stop = new AbortController();
  const b = wait(s, "b"), c = wait(s, "c", { signal: stop.signal }), d = wait(s, "d", { stopped: () => halted });
  const ends = [assert.rejects(b, code("wrong_state")), assert.rejects(c, code("wait_canceled")), assert.rejects(d, code("halted"))];
  await queued(s, 3);
  s.cancel("task.b", lead, tick()); stop.abort(); halted = "halted";
  await Promise.all(ends);
  s.cancel("task.a", lead, tick());
  await assert.rejects(wait(s, "d", { stopped: () => halted }), code("halted"));
  assert.deepEqual(["c", "d"].map((id) => s.events(`task.${id}`).filter((e) => e.type === "leased").length), [0, 0]);
});
test("the halt is asked again directly before the grant", async (t) => {
  const { s, add } = open(t); add("a"); let asked = 0;
  await assert.rejects(wait(s, "a", { stopped: () => (++asked >= 2 ? "halted" : null) }), code("halted"));
  assert.equal(s.get("task.a").state, "scoped");
});
test("the lease of a crashed holder expires, and the next task gets a higher token", async (t) => {
  const { s, add } = open(t); add("a", "b");
  const old = hold(s, "a", { ttlMs: 150 }); s.start("task.a", writer, tick(), old.fencing_token);
  const next = await wait(s, "b", { actor: writer2 });
  assert.equal(next.fencing_token, old.fencing_token + 1);
  assert.throws(() => s.submit("task.a", writer, old.fencing_token, { patch: 1 }, tick()), code("wrong_state"));
  assert.equal(s.get("task.a").state, "scoped");
});
test("a killed waiter does not block the queue for longer than its place is valid", async (t) => {
  const { s, add, file, anchor } = open(t); add("a", "b", "c"); hold(s, "a");
  const p = spawn(process.execPath, ["--no-warnings", fileURLToPath(new URL("./wait.mjs", import.meta.url)), file, anchor, "task.b", "400"], { stdio: ["ignore", "pipe", "inherit"] });
  t.after(() => p.kill("SIGKILL"));
  for await (const line of createInterface({ input: p.stdout })) { assert.equal(line, "waiting"); break; }
  const gone = new Promise((ok) => p.once("exit", ok)); p.kill("SIGKILL"); await gone;
  const c = wait(s, "c"); s.cancel("task.a", lead, tick());
  assert.equal((await c).fencing_token, 2);
  assert.equal(s.get("task.b").state, "scoped");
});
test("a long wait keeps its place", async (t) => {
  // This clock stands still while the machine does. Otherwise a pause of 150 ms ends the place, which is right but not the question here.
  let passed = 0, last = performance.now(); const start = Date.now(), clock = () => { const n = performance.now(); passed += Math.min(n - last, 10); last = n; return new Date(start + Math.floor(passed)).toISOString(); };
  const { s, add } = open(t); add("a", "b", "c"); hold(s, "a", { now: clock() });
  const order = [], go = (id, o) => wait(s, id, { clock, ...o }).then(() => { order.push(id); s.cancel(`task.${id}`, lead, clock()); });
  const b = go("b", { holdMs: 150 }); await queued(s, 1, clock);
  for (const from = passed; passed < from + 400; clock()) await sleep(5);
  const c = go("c"); await queued(s, 2, clock);
  s.cancel("task.a", lead, clock()); await Promise.all([b, c]);
  assert.deepEqual(order, ["b", "c"]);
});
test("a refusal that waiting cannot change is given at once", async (t) => {
  const { s, add } = open(t, { maxWaiting: 1 }); add("a", "b", "c"); hold(s, "a");
  const r = readTask("r"); s.propose(r, lead, at()); s.accept(r.id, lead, at());
  await assert.rejects(wait(s, "r"), code("read_only_task_has_no_lease"));
  await assert.rejects(wait(s, "b", { actor: { ...writer, role: "security-reviewer" } }), code("wrong_profile"));
  await assert.rejects(wait(s, "a"), code("wrong_state"));
  await assert.rejects(wait(s, "none"), code("unknown_task"));
  const b = wait(s, "b"); await queued(s, 1);
  await assert.rejects(wait(s, "b"), code("task_is_waiting"));
  await assert.rejects(wait(s, "c"), { kind: "unavailable", code: "queue_is_full" });
  s.cancel("task.b", lead, tick()); await assert.rejects(b, code("wrong_state"));
});
test("another worktree with overlapping files waits too, and a separate one does not", async (t) => {
  const { s } = open(t);
  for (const [id, scope] of [["a", "src/x/"], ["b", "src/x/inner/"], ["c", "src/y/"]]) { const x = task(id, { scope: { read: ["src/"], write: [scope], exclude: [] } }); s.propose(x, lead, at()); s.accept(x.id, lead, at()); }
  hold(s, "a", { worktree: "wt.1" });
  const b = wait(s, "b", { worktree: "wt.2" });
  assert.equal((await wait(s, "c", { worktree: "wt.3" })).worktree, "wt.3");
  await sleep(30); assert.equal(s.get("task.b").state, "scoped");
  s.cancel("task.a", lead, tick()); assert.equal((await b).worktree, "wt.2");
});
test("asking and looking change nothing that is protected, and a restore empties the queue", async (t) => {
  const { s, add, file, anchor } = open(t); add("a", "b"); hold(s, "a", { now: at(1) });
  const before = readFileSync(anchor, "utf8"), ticket = s.enqueue("task.b", { worktree: WT, actor: writer, holdMs: 1e6 }, at(1));
  assert.deepEqual(s.sweep(at(2)), []);
  assert.throws(() => hold(s, "b", { now: at(2) }), code("worktree_is_leased"));
  assert.equal(s.turn("task.b", { worktree: WT, actor: writer, ticket }, at(2)).refusal.code, "worktree_is_leased");
  assert.equal(readFileSync(anchor, "utf8"), before);
  copyFileSync(file, `${file}.bak`); s.cancel("task.a", lead, at(3));
  const old = new TaskStore((copyFileSync(`${file}.bak`, `${file}.old`), `${file}.old`), { anchor, authenticate: (e) => e }); t.after(() => old.close());
  for (const f of [() => old.sweep(at(4)), () => old.enqueue("task.b", { worktree: "wt.9", actor: writer, holdMs: 100 }, at(4)), () => hold(old, "b", { now: at(4) })]) assert.throws(f, code("store_rolled_back"));
  old.adoptRestored(human(old.rollback(), "allow", "evidence"), at(5));
  assert.equal(old.stay(ticket, 100, at(5)), false);
});
test("a run can wait for its worktree, and a halt stops it before the lease", async (t) => {
  const { s, add } = open(t); add("a", "b"); hold(s, "a");
  const steps = { tools: [{ id: "tool", run: () => ({ resolved: { patch: 1 }, facts: {} }) }], verify: (c) => verify(c.task, c.digest), security: (c) => secure(c.digest) }, o = { store: s, id: "task.b", writer, worktree: WT, steps, clock: () => at(5) };
  await assert.rejects(runTask({ ...o, clock: tick }), code("worktree_is_leased"));
  await assert.rejects(runTask({ ...o, stopped: () => "halted" }), code("halted"));
  const run = runTask({ ...o, waitMs: 20000 }); await sleep(20); s.cancel("task.a", lead, tick());
  assert.equal((await run).task.state, "verified");
});
test("the pause grows with the queue and has a limit", () => {
  assert.ok(pause(0, 0) < pause(1, 0) && pause(1, 0) < pause(1, 3));
  assert.equal(pause(500, 500), PAUSE.last);
});
