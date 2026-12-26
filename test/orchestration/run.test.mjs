import test from "node:test";
import assert from "node:assert/strict";
import { cpSync, rmSync } from "node:fs";
import path from "node:path";
import { tempDir } from "../support/repo.mjs";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { runTask } from "../../src/orchestration/run.mjs";
import { anchorFile } from "../../src/orchestration/anchor.mjs";
import { main } from "../../src/cli/dsi.mjs";
import { at, lead, secure, task, verify, writer } from "./kit.mjs";

function setup(t, x = task("a")) {
  const store = new TaskStore(path.join(tempDir(t), "t.sqlite"), { anchor: path.join(tempDir(t), "anchor.json") });
  t.after(() => store.close());
  store.propose(x, lead, at());
  store.accept(x.id, lead, at());
  let n = 1;
  return { store, id: x.id, x, writer, worktree: "wt.1", clock: () => at(n++) };
}
const reviewers = (x) => ({ verify: async ({ digest }) => verify(x, digest), security: async ({ digest }) => secure(digest) });

test("a deterministic tool that resolves the task avoids the specialist but not the review", async (t) => {
  const o = setup(t);
  let called = 0;
  const seen = [];
  const r = await runTask({ ...o, steps: { tools: [{ id: "scan", run: () => ({ facts: { hits: 1 } }) }, { id: "codemod", run: ({ facts }) => ({ resolved: { patch: `from ${facts[0].hits}` } }) }], write: async () => { called++; }, verify: async (c) => { seen.push("v"); return verify(o.x, c.digest); }, security: async (c) => { seen.push("s"); return secure(c.digest); } } });
  assert.deepEqual([r.task.state, r.specialist_called, called, seen], ["verified", false, 0, ["v", "s"]]);
});

test("a reviewer cannot change the candidate", async (t) => {
  const o = setup(t);
  const ok = reviewers(o.x);
  let digest;
  const r = await runTask({ ...o, steps: { write: async () => ({ files: ["src/a/x.mjs"] }), verify: async (c) => { assert.throws(() => c.candidate.files.push("b"), TypeError); assert.throws(() => { c.task.scope.write = ["/"]; }, TypeError); digest = c.digest; return ok.verify(c); }, security: async (c) => { assert.deepEqual(c.candidate, { files: ["src/a/x.mjs"] }); assert.equal(c.digest, digest); assert.ok(!JSON.stringify(c).includes("decision")); return ok.security(c); } } });
  assert.equal(r.task.state, "verified");
  assert.deepEqual(o.store.candidate(o.id).body, { files: ["src/a/x.mjs"] });
});

test("a crash during review resumes the missing review only", async (t) => {
  const o = setup(t);
  const count = { write: 0, verify: 0, security: 0 };
  let fail = true;
  const steps = { write: async () => { count.write++; return { p: 1 }; }, verify: async (c) => { count.verify++; return verify(o.x, c.digest); }, security: async (c) => { count.security++; if (fail) throw new Error("synthetic crash"); return secure(c.digest); } };
  await assert.rejects(runTask({ ...o, steps }), /synthetic crash/);
  assert.equal(o.store.get(o.id).state, "running");
  fail = false;
  assert.equal((await runTask({ ...o, steps })).task.state, "verified");
  assert.deepEqual(count, { write: 1, verify: 1, security: 2 });
});

test("a failed writer gives back the lease, and a repeated effect runs once", async (t) => {
  const o = setup(t);
  let writes = 0;
  let first = true;
  const steps = { ...reviewers(o.x), write: async ({ effect }) => { const r = await effect("file", { a: 1 }, async () => ({ n: ++writes })); if (first) { first = false; throw new Error("synthetic failure"); } return r; } };
  await assert.rejects(runTask({ ...o, steps }), /synthetic failure/);
  assert.equal(o.store.get(o.id).state, "scoped");
  assert.equal((await runTask({ ...o, steps })).task.state, "verified");
  assert.equal(writes, 1);
});

test("missing reviewers, one function in two roles and an empty candidate are refused", async (t) => {
  const o = setup(t);
  const same = async () => ({});
  await assert.rejects(runTask({ ...o, steps: { write: same, verify: same, security: async () => {} } }), { code: "reviewers_must_be_separate" });
  await assert.rejects(runTask({ ...o, steps: { write: async () => {}, verify: same, security: same } }), { code: "reviewers_must_be_separate" });
  await assert.rejects(runTask({ ...o, steps: { write: same, verify: async () => {} } }), { code: "reviewer_missing" });
  assert.equal(o.store.get(o.id).state, "scoped");
  await assert.rejects(runTask({ ...o, steps: { ...reviewers(o.x), write: async () => null } }), { kind: "abstained", code: "no_candidate" });
});

test("the CLI lists and cancels tasks and abstains on unknown work", async (t) => {
  const home = process.env.DSI_HOME;
  process.env.DSI_HOME = path.join(tempDir(t), "home");
  t.after(() => { if (home === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = home; });
  const cli = async (...a) => { let out = ""; return { code: await main(["tasks", ...a], { out: (s) => { out += s; }, err: () => {} }), out: () => JSON.parse(out) }; };
  assert.deepEqual((await cli("list")).out(), { rolled_back: null, tasks: [] });
  const s = new TaskStore(path.join(process.env.DSI_HOME, "tasks", "tasks.sqlite"), { anchor: anchorFile("tasks") });
  s.propose(task("a"), lead, at());
  s.close();
  assert.equal((await cli("cancel", "task.a")).code, 2);
  assert.equal((await cli("cancel", "task.a", "--actor", "actor.owner")).out().terminal_reason, "cancelled");
  assert.equal((await cli("show", "task.a")).out().events.length, 2);
  assert.equal((await cli("show", "task.a")).out().rolled_back, null);
  assert.equal((await cli("profile", "code-analysis")).code, 0);
  assert.equal((await cli("profile", "astrology")).code, 5);
});

test("a backup of every store does not hold the anchor, and the CLI shows the rollback", async (t) => {
  const dir = tempDir(t);
  const env = { DSI_HOME: path.join(dir, "home") };
  for (const bad of [env.DSI_HOME, path.join(env.DSI_HOME, "receipts"), dir]) assert.throws(() => anchorFile("tasks", { ...env, DSI_ANCHOR_DIR: bad }), { code: "anchor_inside_private_state" });
  const old = process.env.DSI_HOME;
  process.env.DSI_HOME = env.DSI_HOME;
  t.after(() => { if (old === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = old; });
  const cli = async (...a) => { let out = ""; await main(["tasks", ...a], { out: (s) => { out += s; }, err: () => {} }); return out && JSON.parse(out); };
  await cli("list");
  const s = new TaskStore(path.join(env.DSI_HOME, "tasks", "tasks.sqlite"), { anchor: anchorFile("tasks") });
  s.propose(task("a"), lead, at());
  s.close();
  cpSync(env.DSI_HOME, path.join(dir, "backup"), { recursive: true });
  await cli("cancel", "task.a", "--actor", "actor.owner");
  rmSync(env.DSI_HOME, { recursive: true });
  cpSync(path.join(dir, "backup"), env.DSI_HOME, { recursive: true });
  const list = await cli("list");
  assert.equal(list.tasks[0].state, "proposed");
  assert.ok(list.rolled_back.anchor.generation > list.rolled_back.restored.generation);
  assert.equal(await cli("cancel", "task.a", "--actor", "actor.owner"), "");
});
