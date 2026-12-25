// Child process: waits for the common start, then waits its turn for one worktree. Prints the wait in milliseconds.
import { setTimeout as sleep } from "node:timers/promises";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { at, lead, writer } from "./kit.mjs";

const [file, anchor, id, n, holdMs] = process.argv.slice(2);
const store = new TaskStore(file, { anchor, maxRunning: 64, maxTokens: 1e9 });
const actor = { ...writer, id: `actor.w${n}` };
console.log("ready");
await new Promise((ok) => process.stdin.once("data", ok));
const from = performance.now();
for (;;) {
  try { store.lease(id, { worktree: "wt.shared", actor, ttlMs: 60000 }, at(1)); break; } catch (e) { if (e.code !== "worktree_is_leased") throw e; }
  await sleep(2);
}
const waited = performance.now() - from;
await sleep(Number(holdMs));
store.cancel(id, lead, at(1));
store.close();
console.log(waited);
process.exit(0);
