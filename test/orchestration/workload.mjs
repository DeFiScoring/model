// Work of mixed length in several worktrees, with scopes that overlap and workers that are killed:
// node test/orchestration/workload.mjs [WORKERS LIST] [RUNS] [SEED] [calm]
// calm: nobody is killed, so the difference shows what a dead worker costs the others.
// Each worker has the same list length at every size, so more workers mean more work for the same four worktrees.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { availableParallelism } from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { performance } from "node:perf_hooks";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { summary, withFixtures } from "../support/measure.mjs";
import { lead, task } from "./kit.mjs";

const EACH = 6, WORKTREES = 4, TTL = 1500, LIMITS = { ttlMs: TTL, maxRunning: 64, maxTokens: 1e9, backoffMs: 20, maxAttempts: 5 }, CHILD = fileURLToPath(new URL("./worker.mjs", import.meta.url));
const [list = "1,2,4,8,16,32", runs = "1", seed = "1", mode = "killed"] = process.argv.slice(2), sizes = list.split(",").map(Number);
assert.ok(sizes.every((n) => Number.isSafeInteger(n) && n > 0 && n <= 32) && Number(runs) > 0);
const generator = (s) => () => { s = (s * 48271) % 2147483647; return s / 2147483647; }, p95 = (l) => [...l].sort((a, b) => a - b)[Math.ceil(l.length * 0.95) - 1], now = () => performance.timeOrigin + performance.now();

const sample = (workers, s) => withFixtures(async (t) => {
  const r = generator(s * 1000 + workers), file = path.join(tempDir(t), "tasks.sqlite"), anchor = path.join(tempDir(t), "anchor.json"), { ttlMs: _, ...limits } = LIMITS, store = new TaskStore(file, { anchor, ...limits });
  t.after(() => store.close());
  // Seven of ten tasks are short, one of twenty is long. One of four writes to a directory that others write to as well.
  const jobs = Array.from({ length: workers * EACH }, (_, i) => { const x = r(); return { id: `task.j${i}`, n: i, worktree: `wt.${Math.floor(r() * WORKTREES)}`, hold: x < 0.7 ? 10 : x < 0.95 ? 50 : 200, shared: r() < 0.25 }; });
  const at = new Date().toISOString();
  for (const j of jobs) { store.propose(task(`j${j.n}`, { scope: { read: ["src/"], write: [j.shared ? "src/shared/" : `src/j${j.n}/`], exclude: [] }, created_at: at, updated_at: at }), lead, at); store.accept(j.id, lead, at); }
  const byId = new Map(jobs.map((j) => [j.id, j])), spans = [], ends = [], kills = [];
  // One of four workers dies in the middle of its second task. A new worker takes the rest of its list.
  const launch = (name, mine, dies) => {
    const p = spawn(process.execPath, ["--no-warnings", CHILD, file, anchor, JSON.stringify(LIMITS), name, JSON.stringify(mine)], { stdio: ["pipe", "pipe", "inherit"] }), lines = createInterface({ input: p.stdout })[Symbol.asyncIterator](), read = async () => { const l = await lines.next(); return l.done ? null : JSON.parse(l.value); }, exit = new Promise((ok) => p.once("exit", (code, signal) => ok(signal ?? code)));
    return { ready: read(), go: () => p.stdin.write("go\n"), run: async () => {
      let got = 0;
      for (let x = await read(); x; x = await read()) {
        if (x.done) { ends.push(x); break; }
        if (x.left) { spans.find((y) => y.id === x.id && y.left === null).left = x.left; continue; }
        const span = { ...x, left: null, killed: false }; spans.push(span);
        if (dies && ++got === 2) {
          p.kill("SIGKILL"); assert.equal(await exit, "SIGKILL");
          // It can have finished just before the signal.
          span.left = now(); span.killed = store.get(x.id).state !== "expired"; if (span.killed) kills.push(x.id);
          const rest = mine.slice(mine.findIndex((j) => j.id === x.id) + (span.killed ? 0 : 1)), next = launch(`${name}b`, rest, false); await next.ready; next.go(); return next.run();
        }
      }
      assert.equal(await exit, 0);
    } };
  };
  const all = Array.from({ length: workers }, (_, i) => launch(`w${i}`, jobs.slice(i * EACH, (i + 1) * EACH).map(({ id, worktree, hold }) => ({ id, worktree, hold })), mode !== "calm" && i % 4 === 0));
  await Promise.all(all.map((w) => w.ready)); const start = now(); for (const w of all) w.go(); await Promise.all(all.map((w) => w.run()));
  const end = Math.max(...spans.map((x) => x.left));

  // Correctness: every task ended once, no worktree and no scope had two writers, and tokens only rise.
  assert.equal(spans.filter((x) => !x.killed).length, jobs.length); assert.deepEqual([...new Set(spans.map((x) => x.id))].length, jobs.length); for (const j of jobs) assert.equal(store.get(j.id).state, "expired");
  const alone = (group) => { const l = [...group].sort((a, b) => a.got - b.got); for (let i = 1; i < l.length; i++) assert.ok(l[i].got >= l[i - 1].left, "two writers at once"); return l; };
  for (const g of Object.values(Object.groupBy(spans, (x) => x.worktree))) { const l = alone(g); for (let i = 1; i < l.length; i++) assert.ok(l[i].token > l[i - 1].token, "token did not rise"); }
  alone(spans.filter((x) => byId.get(x.id).shared));
  // A wait that a dead worker's lease caused is part of the result. Its own second wait is not counted as starvation.
  const first = spans.filter((x) => !kills.includes(x.id)), waits = first.map((x) => x.got - x.asked), passed = first.map((x) => first.filter((o) => o.worktree === x.worktree && o.asked > x.asked + 5 && o.got < x.got).length);
  const busy = spans.reduce((n, x) => n + (x.left - x.got), 0), seconds = (end - start) / 1000;
  return { "tasks per second": jobs.length / seconds, "wait, median, ms": summary(waits).median, "wait, p95, ms": p95(waits), "wait, longest, ms": Math.max(...waits), "most later tasks served first": Math.max(...passed), "killed workers": kills.length, "worktree use, %": (100 * busy) / (1000 * seconds * Math.min(WORKTREES, workers)), "CPU per task, ms": ends.reduce((n, x) => n + x.cpu_ms, 0) / jobs.length, "peak MiB of one process": Math.max(...ends.map((x) => x.mib)) };
});
const out = {};
for (const n of sizes) { const seen = {}; for (let i = 0; i < Number(runs); i++) for (const [k, v] of Object.entries(await sample(n, Number(seed) + i))) (seen[k] ??= []).push(v); out[n] = Object.fromEntries(Object.entries(seen).map(([k, v]) => [k, summary(v)])); }
console.log(JSON.stringify({ tasks_for_each_worker: EACH, worktrees: WORKTREES, lease_ms: TTL, mode, runs: Number(runs), node: process.versions.node, processors: availableParallelism(), workers: out }, null, 1));
