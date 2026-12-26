// Many processes that want one worktree: node test/orchestration/measure.mjs [WORKERS|LIST] [RUNS] [retry|queue] [OTHER_CHECKOUT]
// Each worker leases the worktree four times and keeps it for 10 ms. OTHER_CHECKOUT is measured with "retry", which every revision has.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { availableParallelism } from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { summary, withFixtures } from "../support/measure.mjs";
import { at, lead, task } from "./kit.mjs";

const HOLD_MS = 10, EACH = 4, here = fileURLToPath(new URL("../../", import.meta.url)), CHILD = fileURLToPath(new URL("./contend.mjs", import.meta.url));
const p95 = (l) => [...l].sort((a, b) => a - b)[Math.ceil(l.length * 0.95) - 1];
const sample = (workers, mode, root) => withFixtures(async (t) => {
  const file = path.join(tempDir(t), "tasks.sqlite"), anchor = path.join(tempDir(t), "anchor.json"), store = new TaskStore(file, { anchor });
  t.after(() => store.close());
  const ids = Array.from({ length: workers * EACH }, (_, i) => `q${i}`);
  for (const id of ids) { const x = task(id); store.propose(x, lead, at()); store.accept(x.id, lead, at()); }
  const children = Array.from({ length: workers }, (_, i) => {
    const p = spawn(process.execPath, ["--no-warnings", CHILD, root, mode, file, anchor, String(i), String(HOLD_MS), ...ids.slice(i * EACH, (i + 1) * EACH).map((x) => `task.${x}`)], { stdio: ["pipe", "pipe", "inherit"] });
    const lines = createInterface({ input: p.stdout })[Symbol.asyncIterator]();
    return { p, next: async () => (await lines.next()).value, end: new Promise((ok) => p.once("exit", ok)) };
  });
  for (const c of children) assert.equal(await c.next(), "ready");
  for (const c of children) c.p.stdin.write("go\n");
  const got = await Promise.all(children.map(async (c) => { const out = []; for (let i = 0; i <= EACH; i++) out.push(JSON.parse(await c.next())); return out; }));
  assert.deepEqual(await Promise.all(children.map((c) => c.end)), children.map(() => 0));
  const grants = got.flatMap((g) => g.slice(0, EACH)).sort((a, b) => a.token - b.token), waits = grants.map((g) => g.got - g.asked);
  // One writer at a time, and each grant exactly once with the next token.
  assert.deepEqual(grants.map((g) => g.token), ids.map((_, i) => i + 1));
  for (let i = 1; i < grants.length; i++) assert.ok(grants[i].got >= grants[i - 1].left, "two writers at once");
  // How many tasks that asked at least 5 ms later were served first.
  const passed = grants.map((g, i) => grants.slice(0, i).filter((o) => o.asked > g.asked + 5).length);
  return { "wait, median": summary(waits).median, "wait, p95": p95(waits), "wait, longest": Math.max(...waits), "grants per second": (grants.length / (Math.max(...grants.map((g) => g.left)) - Math.min(...grants.map((g) => g.asked)))) * 1000, "overtaken by, most": Math.max(...passed), "peak MiB of one worker": Math.max(...got.map((g) => g[EACH].mib)) };
});
const [list = "1,2,4,8,16,32", runs = "3", mode = "queue", other] = process.argv.slice(2);
// One number stands for that size and twice that size, as in the other measurements.
const sizes = list.includes(",") ? list.split(",").map(Number) : [Number(list), Number(list) * 2], milliseconds = {}, rest = {};
assert.ok(sizes.every((n) => Number.isSafeInteger(n) && n > 0 && n <= 64) && Number(runs) > 0 && ["retry", "queue"].includes(mode));
for (const n of sizes) {
  const seen = {};
  for (let i = 0; i < Number(runs); i++) for (const [k, v] of Object.entries(await sample(n, other ? "retry" : mode, other ? path.resolve(other) : here))) (seen[k] ??= []).push(v);
  for (const [k, v] of Object.entries(seen)) ((k.startsWith("wait") ? milliseconds : rest)[k] ??= {})[n] = summary(v);
}
console.log(JSON.stringify({ mode: other ? "retry" : mode, sizes, runs: Number(runs), grants_for_each_worker: EACH, hold_ms: HOLD_MS, node: process.versions.node, processors: availableParallelism(), milliseconds, other: rest }, null, 2));
