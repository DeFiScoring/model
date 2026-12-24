// Child process for the concurrency test: tries to lease a task and prints what happened.
import { TaskStore } from "../../src/orchestration/store.mjs";
import { at, writer } from "./kit.mjs";

const [file, anchor, id, worktree, n] = process.argv.slice(2);
const store = new TaskStore(file, { anchor, maxRunning: 64, maxTokens: 1e9 });
try { console.log(`token ${store.lease(id, { worktree, actor: { ...writer, id: `actor.w${n}` }, ttlMs: 60000 }, at(1)).fencing_token}`); } catch (e) { console.log(e.code); }
store.close();
