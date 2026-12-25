// Queue delay when many processes want one worktree: node test/orchestration/measure.mjs [PROCESSES] [RUNS]
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { print, withFixtures } from "../support/measure.mjs";
import { at, lead, task } from "./kit.mjs";

const HOLD_MS = 10; // Each holder keeps the worktree this long.
const CHILD = fileURLToPath(new URL("./contend.mjs", import.meta.url));
const sample = (n) => withFixtures(async (t) => {
  const file = path.join(tempDir(t), "tasks.sqlite");
  const anchor = path.join(tempDir(t), "anchor.json");
  const store = new TaskStore(file, { anchor });
  t.after(() => store.close());
  for (let i = 0; i < n; i++) { const x = task(`q${i}`); store.propose(x, lead, at()); store.accept(x.id, lead, at()); }
  const children = Array.from({ length: n }, (_, i) => {
    const p = spawn(process.execPath, ["--no-warnings", CHILD, file, anchor, `task.q${i}`, String(i), String(HOLD_MS)], { stdio: ["pipe", "pipe", "inherit"] });
    const lines = createInterface({ input: p.stdout })[Symbol.asyncIterator]();
    return { p, next: async () => (await lines.next()).value, end: new Promise((ok) => p.once("exit", ok)) };
  });
  for (const c of children) assert.equal(await c.next(), "ready");
  for (const c of children) c.p.stdin.write("go\n");
  const waits = await Promise.all(children.map(async (c) => Number(await c.next())));
  assert.deepEqual(await Promise.all(children.map((c) => c.end)), children.map(() => 0));
  assert.ok(waits.every(Number.isFinite));
  // Each task got the worktree exactly once.
  for (let i = 0; i < n; i++) assert.equal(store.events(`task.q${i}`).filter((e) => /lease/.test(e.type)).length, 1);
  return { "delay for one process": waits, "delay for the last process": Math.max(...waits) };
});
await print({ name: "queue delay", unit: "processes", size: 8, runs: 5, sample });
