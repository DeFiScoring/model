// Gaps that a later review found: who may decide, who may cancel, whose receipt counts and what a crash leaves behind.
import assert from "node:assert/strict";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { runTask } from "../../src/orchestration/run.mjs";
import { TaskStore, returnSubject } from "../../src/orchestration/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { analyst, at, decision, human, lead, readTask, receipt, secure, security, task, verify, writer, writer2 } from "./kit.mjs";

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
  const go = (now) => runTask({ store: s, id: x.id, writer: writer2, worktree: "wt.1", clock: () => now, steps: { write: async () => ({ files: ["src/a/new.mjs"] }), verify: async ({ digest }) => { const v = verify(x, digest); return { ...v, receipt: { ...v.receipt, author: writer2 } }; }, security: async ({ digest }) => ({ decision: decision(security, { kind: "patch", digest }) }) } });
  await assert.rejects(go(at(5)), code("wrong_state")); assert.equal(s.get(x.id).lease.holder, writer.id, "the worker may still be alive");
  assert.equal((await go(at(45))).task.terminal_reason, "reviews_passed");
  assert.throws(() => s.submit(x.id, writer, k, { files: ["late"] }, at(46)), code("wrong_state"));
});

const kid = (id, over = {}) => readTask(id, { parent: "task.root", ...over });
const answer = (s, id, n, value, now = 1) => { const x = s.get(`task.${id}`), who = analyst(n); s.accept(x.id, lead, at(now)); s.start(x.id, who, at(now), null); const c = s.submit(x.id, who, null, { answer: value }, at(now)); return s.review(x.id, "verification", { ...verify(x, c), receipt: receipt(x, c, { subject: { kind: "task", digest: c }, author: who }) }, at(now)); };

test("a task with conflicting or missing research goes to a person, also when nobody compares it", (t) => {
  for (const [second, reason] of [["b", "conflicting_research"], [undefined, "incomplete_research"], ["a", null]]) {
    const s = open(t), x = task("root"); s.propose(x, lead, at()); s.fanOut([kid("h1"), kid("h2")], "Which?", lead, at()); answer(s, "h1", 1, "a"); if (second) answer(s, "h2", 2, second);
    s.accept(x.id, lead, at(1)); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(2)); s.start(x.id, writer, at(2), k); const c = s.submit(x.id, writer, k, { patch: 1 }, at(3));
    s.review(x.id, "verification", verify(x, c), at(3)); const done = s.review(x.id, "security", secure(c), at(3));
    assert.deepEqual([done.state, s.events(x.id).at(-1).type], reason ? ["awaiting_human", reason] : ["verified", "reviews_passed"]);
    if (reason) assert.equal(s.resolve(x.id, human(c), at(4)).terminal_reason, "human_approved", "a person may settle it");
  }
});

test("fan-out adds all hypotheses or none, keeps questions apart and needs an actor for each", (t) => {
  const s = open(t); s.propose(task("root"), lead, at());
  assert.throws(() => s.fanOut([1, 2, 3, 4, 5].map((n) => kid(`f${n}`)), "Which?", lead, at()), code("too_many_subtasks")); assert.equal(s.list().length, 1);
  s.fanOut([kid("a1"), kid("a2")], "Yes or no?", lead, at()); s.fanOut([kid("b1"), kid("b2")], "Which colour?", lead, at());
  answer(s, "a1", 1, "yes"); s.accept("task.a2", lead, at(1)); assert.throws(() => s.start("task.a2", analyst(1), at(1), null), code("hypotheses_need_separate_actors")); assert.equal(s.get("task.a2").state, "scoped");
  s.start("task.a2", analyst(2), at(1), null); const x = s.get("task.a2"), c = s.submit(x.id, analyst(2), null, { answer: "yes" }, at(1)); s.review(x.id, "verification", { ...verify(x, c), receipt: receipt(x, c, { subject: { kind: "task", digest: c }, author: analyst(2) }) }, at(1));
  assert.throws(() => s.reconcile("task.root", at(2)), code("subtasks_not_finished"));
  answer(s, "b1", 1, "blue"); answer(s, "b2", 2, "blue");
  const r = s.reconcile("task.root", at(2)); assert.deepEqual([r.agreed, r.answer], [true, { "Yes or no?": "yes", "Which colour?": "blue" }]);
});

test("a task that a person returns has its whole wall time again", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 5000 }, at(1)); s.start(x.id, writer, at(1), k);
  s.beginEffect(x.id, writer, k, "w", {}, at(2)); assert.throws(() => s.beginEffect(x.id, writer, k, "w", {}, at(3)), code("effect_uncertain"));
  const effects = { w: { done: false } }; s.resolve(x.id, human(returnSubject(s.get(x.id), effects), "allow", "task"), at(3600), { effects });
  const { fencing_token: n } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 5000 }, at(3601)); s.start(x.id, writer, at(3601), n); assert.equal(s.checkpoint(x.id, writer, n, { step: 1, state_digest: "d".repeat(64) }, at(3602)).state, "running");
});

test("a sealed candidate that nobody reviews gives its worktree back after a day", (t) => {
  const s = open(t), x = task("a"); seal(s, x); assert.deepEqual(s.sweep(at(86400)), []); assert.deepEqual(s.sweep(at(86403)), [x.id]);
  assert.deepEqual([s.get(x.id).state, s.get(x.id).terminal_reason], ["expired", "review_overdue"]);
});

test("a stop during the write ends the run before the candidate is sealed", async (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); let halt = null; const never = async () => assert.fail("no review during a stop");
  await assert.rejects(runTask({ store: s, id: x.id, writer, worktree: "wt.1", clock: () => at(1), stopped: () => halt, steps: { write: async () => { halt = "halted"; return { files: [] }; }, verify: never, security: async () => never() } }), code("halted"));
  assert.deepEqual([s.get(x.id).state, s.candidate(x.id)], ["scoped", null]);
});

test("a candidate that lists files stays in the scope and the budget of its task", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)); s.start(x.id, writer, at(1), k);
  for (const files of [[{ path: "src/a/x.mjs" }, { file: "src/b/x.mjs" }], [{ path: ["src/b/x.mjs"] }], [{ path: "../etc/x" }], [{ path: "/etc/x" }], [{ path: "src/a/../../src/b/x.mjs" }], [{ path: "src/a/x\\y.mjs" }], { a: 1 }, [null]]) assert.throws(() => s.submit(x.id, writer, k, { files }, at(2)), code("candidate_path_unclear"), JSON.stringify(files));
  for (const p of ["src/b/x.mjs"]) assert.throws(() => s.submit(x.id, writer, k, { files: [{ path: "src/a/x.mjs" }, { path: p }] }, at(2)), code("candidate_outside_scope"), p);
  assert.throws(() => s.submit(x.id, writer, k, { files: Array.from({ length: x.budget.max_files + 1 }, (_, i) => ({ path: `src/a/${i}.mjs` })) }, at(2)), code("candidate_too_large"));
  s.submit(x.id, writer, k, { files: [{ path: "src/a/x.mjs" }] }, at(2)); assert.ok(s.candidate(x.id));
});

test("a secret in the key of a write is refused before it reaches the history", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)); s.start(x.id, writer, at(1), k); const key = `s${"k-"}SYNTHETICSECRET000000`;
  for (const bad of [key, "", null, "a\nb", "x".repeat(201)]) assert.throws(() => s.beginEffect(x.id, writer, k, bad, {}, at(1)), (e) => e.code === "invalid_effect_key" && !e.message.includes("SYNTHETIC"));
  assert.ok(!JSON.stringify(s.events(x.id)).includes("SYNTHETIC")); assert.equal(s.beginEffect(x.id, writer, k, "push:main/a.b", {}, at(1)).run, true);
});

test("only the orchestrator or a person accepts a task, and one path is one path in any spelling", (t) => {
  const s = open(t); s.propose(task("a", { scope: { read: ["src/"], write: ["src/a/"], exclude: [] } }), lead, at()); s.propose(task("b", { scope: { read: ["src/"], write: ["src/a"], exclude: [] } }), lead, at());
  for (const who of [writer, security, { ...lead, kind: "model" }]) assert.throws(() => s.accept("task.a", who, at()), code("only_the_orchestrator_accepts_tasks"));
  for (const id of ["task.a", "task.b"]) s.accept(id, lead, at()); s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 1000 }, at(1)); assert.throws(() => s.lease("task.b", { worktree: "wt.2", actor: writer, ttlMs: 1000 }, at(1)), code("scope_has_a_writer"));
  assert.throws(() => s.lease("task.b", { worktree: "wt.2", actor: writer, ttlMs: 10 * 365 * 86400_000 }, at(1)), code("invalid_period"));
});

test("four guards that no test covered: retry limit, read-only writes, another runner, another profile", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); let state;
  for (let i = 0, now = 1; i < 3; i++, now += 10) { const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(now)); s.start(x.id, writer, at(now), k); ({ state } = s.release(x.id, writer, k, at(now))); assert.equal(state, i < 2 ? "scoped" : "awaiting_human"); }
  const r = readTask("r"); s.propose(r, lead, at()); s.accept(r.id, lead, at()); assert.throws(() => s.start(r.id, { ...analyst(1), role: "security-reviewer" }, at(1), null), code("wrong_profile")); s.start(r.id, analyst(1), at(1), null);
  assert.throws(() => s.beginEffect(r.id, analyst(1), null, "w", {}, at(1)), code("read_only_task_cannot_write")); assert.throws(() => s.submit(r.id, analyst(2), null, { answer: 1 }, at(1)), code("lease_lost"));
});

test("a decision for one task never counts for another with the same patch", (t) => {
  const s = open(t), a = task("a", { scope: { read: ["src/"], write: ["src/a/"], exclude: [] } }), b = task("b", { scope: { read: ["src/"], write: ["src/a/"], exclude: [] }, target: { ...a.target, base_sha: "d".repeat(40) } }), c = seal(s, a), given = secure(c);
  s.review(a.id, "security", given, at(3)); s.review(a.id, "verification", verify(a, c), at(3)); assert.equal(seal(s, b), c, "both tasks have the same candidate");
  assert.throws(() => s.review(b.id, "security", structuredClone(given), at(3)), code("decision_of_another_task")); assert.throws(() => s.review(b.id, "verification", verify(a, c), at(3)), code("receipt_for_another_candidate"));
});

test("a clock that went back writes and seals nothing", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(10)); s.start(x.id, writer, at(10), k);
  assert.throws(() => s.beginEffect(x.id, writer, k, "w", {}, at(5)), code("clock_moved_back")); assert.throws(() => s.submit(x.id, writer, k, { files: [] }, at(5)), code("clock_moved_back"));
  assert.equal(s.beginEffect(x.id, writer, k, "w", {}, at(10)).run, true);
});

test("a review after the time limit ends the task, also when nobody swept", (t) => {
  const s = open(t), x = task("a"), c = seal(s, x), late = at(90000), renew = (d) => ({ ...d, decided_at: late, expires_at: at(180000) }); // 25 hours
  const v = verify(x, c); assert.throws(() => s.review(x.id, "verification", { ...v, decision: renew(v.decision) }, late), code("review_overdue"));
  assert.deepEqual([s.get(x.id).state, s.get(x.id).terminal_reason], ["expired", "review_overdue"]);
});

test("an approval of a person and a rewritten envelope do not reach another task either", (t) => {
  const s = open(t, (e) => e.decision ?? e), a = task("a"), b = task("b", { scope: a.scope, target: { ...a.target, base_sha: "d".repeat(40) } }), c = seal(s, a);
  const stop = (x) => { s.review(x.id, "verification", { ...verify(x, c), decision: { ...verify(x, c).decision, id: `decision.v.${x.id}` } }, at(3)); s.review(x.id, "security", { ...secure(c, "deny"), decision: { ...secure(c, "deny").decision, id: `decision.s.${x.id}` } }, at(3)); };
  stop(a); const yes = human(c); assert.equal(s.resolve(a.id, { decision: yes, signature: "x" }, at(4)).state, "verified"); assert.equal(seal(s, b), c); stop(b); assert.throws(() => s.resolve(b.id, { decision: yes, signature: "x\n" }, at(4)), code("decision_of_another_task"));
});

test("the check of a signature is told which task it is for", (t) => {
  const seen = [], s = open(t, (e, x) => { seen.push([x.purpose, x.task]); return e; }), x = task("a"), c = seal(s, x); s.review(x.id, "verification", verify(x, c), at(3));
  assert.deepEqual(seen, ["review", "receipt"].map((p) => [p, { id: x.id, repo: x.target.repo, base_sha: x.target.base_sha }]));
});

test("the time of an announced write and of the seal cannot be passed backwards", (t) => {
  const s = open(t), x = task("a"); s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)); s.start(x.id, writer, at(1), k);
  s.beginEffect(x.id, writer, k, "w", {}, at(20)); assert.throws(() => s.completeEffect(x.id, writer, k, "w", {}, at(10)), code("clock_moved_back")); s.completeEffect(x.id, writer, k, "w", {}, at(20));
  const c = s.submit(x.id, writer, k, { files: ["src/a/x.mjs"] }, at(30)); assert.throws(() => s.review(x.id, "verification", verify(x, c), at(5)), code("clock_moved_back"));
});

test("an excluded name covers what is below it, a list in another form is refused, and a cancel cannot be backdated", (t) => {
  const s = open(t), x = task("a", { scope: { read: ["src/"], write: ["src/a/"], exclude: ["src/a/keys"] } }); s.propose(x, lead, at()); s.accept(x.id, lead, at()); const { fencing_token: k } = s.lease(x.id, { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)); s.start(x.id, writer, at(1), k);
  assert.throws(() => s.submit(x.id, writer, k, { files: ["src/a/keys/x.mjs"] }, at(2)), code("candidate_outside_scope")); assert.throws(() => s.submit(x.id, writer, k, { changes: [{ path: "src/b/x.mjs" }] }, at(2)), code("candidate_path_unclear"));
  s.beginEffect(x.id, writer, k, "w", {}, at(30)); assert.throws(() => s.cancel(x.id, lead, at(10)), code("clock_moved_back")); assert.equal(s.cancel(x.id, lead, at(31)).state, "expired");
});

test("a review that an older database already holds is known, although the table of used decisions is new", (t) => {
  const file = path.join(tempDir(t), "t.sqlite"), at2 = { anchor: path.join(tempDir(t), "a.json"), authenticate: (e) => e }, old = new TaskStore(file, at2);
  const a = task("a"), b = task("b", { scope: a.scope, target: { ...a.target, base_sha: "d".repeat(40) } }), c = seal(old, a), given = secure(c); old.review(a.id, "security", given, at(3)); old.close();
  const db = new DatabaseSync(file); db.exec("DROP TABLE decisions"); db.close();
  const s = new TaskStore(file, at2); t.after(() => s.close()); assert.throws(() => s.review(a.id, "security", given, at(4)), code("already_reviewed"));
  s.review(a.id, "verification", verify(a, c), at(4)); assert.equal(seal(s, b), c); assert.throws(() => s.review(b.id, "security", structuredClone(given), at(4)), code("decision_of_another_task"));
});
