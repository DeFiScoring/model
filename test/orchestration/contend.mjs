// Child process: waits for the common start, then leases one worktree for each of its tasks in turn. Prints one line for each task.
import { performance } from "node:perf_hooks";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import path from "node:path";
import { at, lead, writer } from "./kit.mjs";

// mode: "queue" waits in order, "retry" asks again every 2 ms. root: the checkout whose store is used.
const [root, mode, file, anchor, n, holdMs, ...ids] = process.argv.slice(2);
const load = (name) => import(pathToFileURL(path.join(root, "src/orchestration", name)));
const { TaskStore } = await load("store.mjs"), leaseWhenFree = mode === "queue" ? (await load("queue.mjs")).leaseWhenFree : null;
const store = new TaskStore(file, { anchor, maxRunning: 64, maxTokens: 1e9 }), actor = { ...writer, id: `actor.w${n}` }, want = { worktree: "wt.shared", actor, ttlMs: 600000 };
const now = () => performance.timeOrigin + performance.now();
async function retry(id) { for (;;) { try { return store.lease(id, want, at(1)); } catch (e) { if (e.code !== "worktree_is_leased") throw e; } await sleep(2); } }
console.log("ready");
await new Promise((ok) => process.stdin.once("data", ok));
for (const id of ids) {
  const asked = now(), { fencing_token: token } = await (leaseWhenFree ? leaseWhenFree(store, id, { ...want, waitMs: 120000, clock: () => at(1) }) : retry(id)), got = now();
  await sleep(Number(holdMs));
  const left = now();
  store.cancel(id, lead, at(1));
  console.log(JSON.stringify({ asked, got, left, token }));
}
store.close();
console.log(JSON.stringify({ mib: process.resourceUsage().maxRSS / 1024 }));
process.exit(0);
