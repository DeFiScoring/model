// Child process of workload.mjs: does its jobs in turn, each under a lease of the real clock, and prints one line for each step.
import { performance } from "node:perf_hooks";
import { setTimeout as sleep } from "node:timers/promises";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { leaseWhenFree } from "../../src/orchestration/queue.mjs";
import { lead, writer } from "./kit.mjs";

const [file, anchor, limits, name, jobs] = process.argv.slice(2), { ttlMs, ...rest } = JSON.parse(limits);
const store = new TaskStore(file, { anchor, ...rest }), actor = { ...writer, id: `actor.${name}` };
const now = () => performance.timeOrigin + performance.now(), clock = () => new Date().toISOString(), say = (x) => console.log(JSON.stringify(x));
say({ ready: true });
await new Promise((ok) => process.stdin.once("data", ok));
for (const { id, worktree, hold } of JSON.parse(jobs)) {
  const asked = now();
  // A task whose holder died comes back when its lease ends and its pause is over.
  let lease = null;
  while (!lease) try { store.sweep(clock()); lease = await leaseWhenFree(store, id, { worktree, actor, ttlMs, waitMs: 120000, clock }); } catch (e) { if (!["wrong_state", "retry_too_soon"].includes(e.code)) throw e; await sleep(10); }
  say({ id, worktree, asked, got: now(), token: lease.fencing_token });
  await sleep(hold);
  const left = now();
  store.cancel(id, lead, clock());
  say({ id, left });
}
store.close();
const u = process.resourceUsage();
say({ done: true, mib: u.maxRSS / 1024, cpu_ms: (u.userCPUTime + u.systemCPUTime) / 1000, writes: u.fsWrite });
process.exit(0);
