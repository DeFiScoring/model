// Child process: joins the queue of one worktree and says so. Its parent kills it.
import { TaskStore } from "../../src/orchestration/store.mjs";
import { leaseWhenFree } from "../../src/orchestration/queue.mjs";
import { writer } from "./kit.mjs";

const [file, anchor, id, holdMs] = process.argv.slice(2);
const store = new TaskStore(file, { anchor });
const enqueue = store.enqueue.bind(store);
store.enqueue = (...a) => { const t = enqueue(...a); console.log("waiting"); return t; };
await leaseWhenFree(store, id, { worktree: "wt.shared", actor: writer, ttlMs: 60000, waitMs: 60000, holdMs: Number(holdMs), clock: () => new Date().toISOString() });
