// Gaps that a later review found: who may decide, who may cancel, whose receipt counts and what a crash leaves behind.
import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { runTask } from "../../src/orchestration/run.mjs";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { at, decision, human, lead, secure, security, task, verify, writer, writer2 } from "./kit.mjs";

const code = (c) => ({ code: c });
const open = (t, authenticate = (e) => e) => { const s = new TaskStore(path.join(tempDir(t), "t.sqlite"), { anchor: path.join(tempDir(t), "a.json"), authenticate }); t.after(() => s.close()); return s; };
const seal = (s, x) => { s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: `wt.${x.id}`, actor: writer, ttlMs: 60000 }, at(1)); s.start(x.id, writer, at(1), k); return s.submit(x.id, writer, k, { files: [] }, at(2)); };

test("reviews that nobody authenticated say so in the reason, not only in a side table", (t) => {
  for (const [authenticate, reason] of [[null, "unsigned_reviews_passed"], [(e) => e, "reviews_passed"]]) {
    const s = open(t, authenticate), x = task("a"), c = seal(s, x);
    s.review(x.id, "verification", verify(x, c), at(3)); assert.equal(s.review(x.id, "security", secure(c), at(3)).terminal_reason, reason);
  }
});

test("a reviewer or an author cannot settle the disagreement as the person", (t) => {
  const s = open(t), x = task("a"), c = seal(s, x);
  s.review(x.id, "verification", verify(x, c), at(3)); assert.equal(s.review(x.id, "security", secure(c, "deny"), at(3)).state, "awaiting_human");
  for (const id of [security.id, writer.id]) for (const outcome of ["allow", "deny"]) assert.throws(() => s.resolve(x.id, { ...human(c, outcome), decided_by: { id, role: "human-owner", kind: "human" } }, at(4)), code("not_independent"));
  assert.equal(s.resolve(x.id, human(c), at(4)).terminal_reason, "human_approved");
});

test("only the orchestrator or a person cancels, and never a model", (t) => {
  const s = open(t), x = task("a"), c = seal(s, x);
  for (const actor of [writer, writer2, security, { ...lead, kind: "model" }]) assert.throws(() => s.cancel(x.id, actor, at(3)), code("not_allowed_to_cancel"));
  assert.equal(s.candidate(x.id).digest, c); assert.equal(s.cancel(x.id, { id: "actor.owner", role: "human-owner", kind: "human" }, at(3)).terminal_reason, "cancelled");
});

test("a period is a whole number of milliseconds above zero", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at());
  for (const n of [0, -1, 1.5, Number.NaN, Infinity, "60000", undefined]) {
    assert.throws(() => s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: n }, at(1)), code("invalid_period"), String(n));
    assert.throws(() => s.enqueue(x.id, { worktree: "wt.1", actor: writer, holdMs: n }, at(1)), code("invalid_period"), String(n));
  }
  const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 1000 }, at(1)); s.start(x.id, writer, at(1), k);
  assert.throws(() => s.renew(x.id, writer, k, 0, at(1)), code("invalid_period")); assert.equal(s.renew(x.id, writer, k, 5000, at(1)).expires_at, at(6));
});

test("a receipt must name somebody who wrote this candidate", (t) => {
  const s = open(t), x = task("a"), c = seal(s, x), given = verify(x, c);
  assert.throws(() => s.review(x.id, "verification", { ...given, receipt: { ...given.receipt, author: writer2 } }, at(3)), code("receipt_names_another_author"));
  assert.equal(s.review(x.id, "verification", given, at(3)).state, "running");
});

test("a run takes over what a dead worker left, but only after its lease", async (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at());
  const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 10_000 }, at(1)); s.start(x.id, writer, at(1), k);
  const go = (now) => runTask({ store: s, id: x.id, writer: writer2, worktree: "wt.1", clock: () => now, steps: { write: async () => ({ files: ["new"] }), verify: async ({ digest }) => { const v = verify(x, digest); return { ...v, receipt: { ...v.receipt, author: writer2 } }; }, security: async ({ digest }) => ({ decision: decision(security, { kind: "patch", digest }) }) } });
  await assert.rejects(go(at(5)), code("wrong_state")); assert.equal(s.get(x.id).lease.holder, writer.id, "the worker may still be alive");
  assert.equal((await go(at(45))).task.terminal_reason, "reviews_passed");
  assert.throws(() => s.submit(x.id, writer, k, { files: ["late"] }, at(46)), code("wrong_state"));
});
