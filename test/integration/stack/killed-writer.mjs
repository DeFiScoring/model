// Child process for the crash scenario: takes a lease, finishes one effect, announces a second one and then waits to be killed.
import { digest } from "../../../src/lib/canonical.mjs";
import { TaskStore } from "../../../src/orchestration/store.mjs";
import { lead, task, writer } from "../../orchestration/kit.mjs";

const [file, anchor] = process.argv.slice(2);
const start = Date.parse("2026-01-01T00:00:00Z");
const at = (s) => new Date(start + s * 1000).toISOString();
const store = new TaskStore(file, { anchor });
const t = task("crash");
store.propose({ ...t, budget: { ...t.budget, max_wall_ms: 600_000 } }, lead, at(0));
store.accept(t.id, lead, at(1));
const { fencing_token: token } = store.lease(t.id, { worktree: "wt-1", actor: writer, ttlMs: 60_000 }, at(2));
store.start(t.id, writer, at(3), token);
store.checkpoint(t.id, writer, token, { step: 1, state_digest: digest("one") }, at(4));
store.beginEffect(t.id, writer, token, "write.one", { n: 1 }, at(5));
store.completeEffect(t.id, writer, token, "write.one", { done: 1 }, at(6));
store.beginEffect(t.id, writer, token, "write.two", { n: 2 }, at(7));
process.stdout.write(`${JSON.stringify({ id: t.id, writer, token, start })}\n`);
setInterval(() => {}, 1000);
