import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { copyFileSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { promisify } from "node:util";
import { tempDir } from "../support/repo.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { DsiError } from "../../src/lib/errors.mjs";
import { TaskStore, returnSubject } from "../../src/orchestration/store.mjs";
import { PROFILES, profileFor } from "../../src/orchestration/profiles.mjs";
import { analyst, at, decision, human, lead, readTask, receipt, secure, security, task, verifier, verify, writer, writer2 } from "./kit.mjs";

const D = "d".repeat(64);
const code = (c) => ({ code: c });
function open(t, limits) {
  const file = path.join(tempDir(t), "tasks.sqlite");
  limits = { anchor: path.join(tempDir(t), "anchor.json"), authenticate: (e) => e, ...limits };
  let store = new TaskStore(file, limits);
  t.after(() => store.close());
  return { file, anchor: limits.anchor, get s() { return store; }, restart() { store.close(); store = new TaskStore(file, limits); return store; } };
}
const add = (s, x) => { s.propose(x, lead, at()); return s.accept(x.id, lead, at()); };
/** Takes a write task to a sealed candidate. */
function seal(s, x, body = { patch: "p" }) {
  add(s, x);
  const { fencing_token: k } = s.lease(x.id, { worktree: `wt.${x.id}`, actor: writer, ttlMs: 60000 }, at(1));
  s.start(x.id, writer, at(1), k);
  return s.submit(x.id, writer, k, body, at(2));
}

test("there are 16 profiles, one per kind of work, and unknown work is an abstention", () => {
  assert.equal(Object.keys(PROFILES).length, 16);
  const work = Object.values(PROFILES).flatMap((p) => p.work);
  assert.equal(new Set(work).size, work.length);
  assert.equal(profileFor("code-analysis", "read-only"), "repository-analyst");
  assert.throws(() => profileFor("solidity-deployment", "write"), { kind: "abstained", code: "unsupported_specialty" });
  assert.throws(() => profileFor("toString", "read-only"), code("unsupported_specialty"));
  assert.throws(() => profileFor("security-analysis", "write"), code("profile_cannot_write"));
  // No profile that writes also gives the security review.
  assert.ok(Object.values(PROFILES).every((p) => !(p.may_write && p.reviews.includes("security"))));
});

test("a full pass needs a lease, a sealed candidate and two separate reviews", (t) => {
  const { s } = open(t);
  const x = task("a");
  const c = seal(s, x);
  assert.equal(s.get(x.id).state, "running");
  assert.equal(s.review(x.id, "verification", verify(x, c), at(3)).state, "running");
  const done = s.review(x.id, "security", secure(c), at(3));
  assert.deepEqual([done.state, done.terminal_reason, done.lease], ["verified", "reviews_passed", null]);
  assert.deepEqual(s.events(x.id).map((e) => e.type), ["proposed", "scoped", "leased", "started", "candidate_sealed", "reviewed", "reviewed", "reviews_passed"]);
});

test("many processes race for one worktree and one wins", async (t) => {
  const o = open(t);
  for (let i = 0; i < 8; i++) add(o.s, task(`r${i}`));
  const script = fileURLToPath(new URL("./race.mjs", import.meta.url));
  const go = (id, wt, n) => promisify(execFile)(process.execPath, [script, o.file, o.anchor, id, wt, String(n)]).then((r) => r.stdout.trim());
  const shared = await Promise.all(Array.from({ length: 8 }, (_, i) => go(`task.r${i}`, "wt.shared", i)));
  assert.equal(shared.filter((x) => x === "token 1").length, 1);
  assert.equal(shared.filter((x) => x === "worktree_is_leased").length, 7);
  const free = o.s.list().find((x) => x.state === "scoped").id;
  const one = await Promise.all(Array.from({ length: 6 }, (_, i) => go(free, `wt.own${i}`, i)));
  assert.equal(one.filter((x) => x === "token 1").length, 1);
  assert.equal(one.filter((x) => x === "wrong_state").length, 5);
});

test("overlapping write scopes have one writer, and other scopes proceed", (t) => {
  const { s } = open(t);
  add(s, task("a"));
  add(s, task("b", { scope: { read: [], write: ["src/a/x.mjs"], exclude: [] } }));
  add(s, task("c"));
  add(s, task("d", { scope: { read: [], write: ["src/a/"], exclude: [] }, target: { repo: "example/other", base_sha: "a".repeat(40) } }));
  const lease = (id, wt) => s.lease(`task.${id}`, { worktree: wt, actor: writer, ttlMs: 1000 }, at(1));
  lease("a", "wt.1");
  assert.throws(() => lease("b", "wt.2"), code("scope_has_a_writer"));
  lease("c", "wt.3");
  lease("d", "wt.4");
});

test("a late worker with an old token cannot write after its lease expired", (t) => {
  const { s } = open(t);
  add(s, task("a"));
  const a = s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 10000 }, at(1));
  s.start("task.a", writer, at(1), a.fencing_token);
  s.checkpoint("task.a", writer, a.fencing_token, { step: 1, state_digest: D }, at(2));
  assert.throws(() => s.beginEffect("task.a", writer, a.fencing_token, "write-1", {}, at(11)), code("lease_lost"));
  assert.throws(() => s.lease("task.a", { worktree: "wt.1", actor: writer2, ttlMs: 10000 }, at(5)), code("wrong_state"));
  const b = s.lease("task.a", { worktree: "wt.1", actor: writer2, ttlMs: 10000 }, at(20));
  assert.equal(b.fencing_token, 2);
  s.start("task.a", writer2, at(20), b.fencing_token);
  for (const [who, k] of [[writer, 1], [writer, 2], [writer2, 1]]) assert.throws(() => s.submit("task.a", who, k, {}, at(21)), code("lease_lost"));
  // The next holder continues after the saved checkpoint.
  assert.equal(s.get("task.a").checkpoint.step, 1);
  assert.throws(() => s.checkpoint("task.a", writer2, 2, { step: 1, state_digest: D }, at(21)), code("checkpoint_out_of_order"));
  s.checkpoint("task.a", writer2, 2, { step: 2, state_digest: D }, at(21));
  assert.equal(s.renew("task.a", writer2, 2, 60000, at(22)).expires_at, at(82));
});

test("a restarted task does not repeat a finished write, and an unknown one stops for a person", (t) => {
  const o = open(t);
  add(o.s, task("a"));
  const k = o.s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)).fencing_token;
  o.s.start("task.a", writer, at(1), k);
  assert.deepEqual(o.s.beginEffect("task.a", writer, k, "one", { v: 1 }, at(2)), { run: true, result: null });
  o.s.completeEffect("task.a", writer, k, "one", { wrote: "x" }, at(2));
  assert.equal(o.s.beginEffect("task.a", writer, k, "two", { v: 2 }, at(3)).run, true);
  // The process dies here, before "two" is recorded.
  const s = o.restart();
  assert.deepEqual(s.beginEffect("task.a", writer, k, "one", { v: 1 }, at(4)), { run: false, result: { wrote: "x" } });
  assert.throws(() => s.beginEffect("task.a", writer, k, "one", { v: 9 }, at(4)), code("effect_key_reused"));
  assert.throws(() => s.submit("task.a", writer, k, {}, at(4)), code("effect_not_closed"));
  assert.throws(() => s.beginEffect("task.a", writer, k, "two", { v: 2 }, at(4)), code("effect_uncertain"));
  assert.equal(s.get("task.a").state, "awaiting_human");
  assert.throws(() => s.completeEffect("task.a", writer, k, "two", {}, at(5)), code("wrong_state"));
  assert.throws(() => s.resolve("task.a", human(s.get("task.a"), "allow", "task"), at(5)), code("effect_outcome_required"));
  const effects = { two: { done: true, result: { wrote: "y" } } };
  assert.throws(() => s.resolve("task.a", human(s.get("task.a"), "allow", "task"), at(5), { effects }), code("subject_changed"), "the person did not sign what happened");
  assert.throws(() => s.resolve("task.a", human(returnSubject(s.get("task.a"), { two: { done: false } }), "allow", "task"), at(5), { effects }), code("subject_changed"));
  assert.equal(s.resolve("task.a", human(returnSubject(s.get("task.a"), effects), "allow", "task"), at(5), { effects }).state, "scoped");
  const k2 = s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(6)).fencing_token;
  s.start("task.a", writer, at(6), k2);
  assert.deepEqual(s.beginEffect("task.a", writer, k2, "two", { v: 2 }, at(6)), { run: false, result: { wrote: "y" } });
});

test("a restart cannot skip review", (t) => {
  const o = open(t);
  const x = task("a");
  const c = seal(o.s, x);
  o.s.review(x.id, "verification", verify(x, c), at(3));
  const s = o.restart();
  assert.equal(s.get(x.id).state, "running");
  assert.throws(() => s.lease(x.id, { worktree: "wt.9", actor: writer, ttlMs: 1 }, at(1000)), code("wrong_state"));
  assert.throws(() => s.submit(x.id, writer, 1, { patch: "other" }, at(4)), code("candidate_is_sealed"));
  assert.throws(() => s.beginEffect(x.id, writer, 1, "late", {}, at(4)), code("candidate_is_sealed"));
  assert.throws(() => s.resolve(x.id, human(c), at(4)), code("wrong_state"));
  assert.throws(() => s.review(x.id, "verification", verify(x, c), at(1001)), code("already_reviewed"));
  assert.equal(s.review(x.id, "security", secure(c), at(1001)).state, "verified");
});

test("an author never reviews, under any spelling, and reviewers are two identities", (t) => {
  const { s } = open(t);
  const x = task("a", { profile: "test-simulation-engineer" });
  add(s, x);
  const w = { ...verifier, id: "actor.shared" };
  // The first writer loses the lease. It is still an author.
  s.lease(x.id, { worktree: "wt.1", actor: w, ttlMs: 1000 }, at(1));
  const k = s.lease(x.id, { worktree: "wt.1", actor: { ...w, id: "actor.second" }, ttlMs: 60000 }, at(10)).fencing_token;
  s.start(x.id, { ...w, id: "actor.second" }, at(10), k);
  const c = s.submit(x.id, { ...w, id: "actor.second" }, k, { patch: 1 }, at(11));
  const by = (who, kind = "verification") => () => s.review(x.id, kind, { decision: decision(who, { kind: "patch", digest: c }), receipt: receipt(x, c, { author: { ...w, id: "actor.second" }, verifier: who }) }, at(12));
  assert.throws(by(w), code("author_cannot_review"));
  assert.throws(by({ ...w, id: "actor.second" }), code("author_cannot_review"));
  assert.throws(by({ ...w, id: "actor.Second" }), code("author_cannot_review"));
  assert.throws(by(writer), code("role_cannot_review"));
  assert.throws(by(security), code("role_cannot_review"));
  by(verifier)();
  assert.throws(by({ ...security, id: verifier.id }, "security"), code("reviewer_identity_reused"));
  assert.equal(by(security, "security")().state, "verified");
});

test("a verification needs a passed, independent receipt for this candidate", (t) => {
  const { s } = open(t);
  const x = task("a");
  const c = seal(s, x);
  const give = (r) => () => s.review(x.id, "verification", { ...verify(x, c), receipt: r }, at(3));
  const failed = receipt(x, c, { result: "failed", counts: { passed: 0, failed: 1, skipped: 0, not_run: 0 } });
  failed.checks[0] = { ...failed.checks[0], outcome: "failed", exit_code: 1 };
  assert.throws(give(null), code("receipt_required"));
  assert.throws(give(failed), code("receipt_not_passed"));
  assert.throws(give(receipt(x, D)), code("receipt_for_another_candidate"));
  assert.throws(give(receipt(x, c, { base_sha: "b".repeat(40) })), code("receipt_for_another_candidate"));
  assert.throws(give(receipt(x, c, { independent: false })), code("receipt_not_independent"));
  assert.throws(give(receipt(x, c, { verifier: security })), code("receipt_not_independent"));
  assert.throws(() => s.review(x.id, "security", secure(D), at(3)), code("review_of_another_candidate"));
  assert.throws(() => s.review(x.id, "security", { decision: { ...secure(c).decision, expires_at: at(1), decided_at: at(0) } }, at(3)), code("review_not_current"));
  assert.throws(() => s.review(x.id, "security", { decision: { ...secure(c).decision, kind: "gate" } }, at(3)), code("invalid_decision"));
  assert.equal(s.reviews(x.id).length, 0);
});

test("reviewers that disagree go to a person, who cannot replace a failed verification", (t) => {
  const { s } = open(t);
  const [a, b, c] = ["a", "b", "c"].map((n) => task(n));
  const [ca, cb, cc] = [a, b, c].map((x) => seal(s, x, { patch: x.id }));
  s.review(a.id, "verification", verify(a, ca), at(3));
  assert.equal(s.review(a.id, "security", secure(ca, "deny"), at(3)).state, "awaiting_human");
  assert.throws(() => s.resolve(a.id, human(cb), at(4)), code("subject_changed"));
  assert.throws(() => s.resolve(a.id, { ...human(ca), kind: "review" }, at(4)), code("wrong_decision_kind"));
  assert.throws(() => s.resolve(a.id, { ...human(ca), decided_by: writer }, at(4)), code("invalid_decision"));
  assert.deepEqual([s.resolve(a.id, human(ca), at(4)).terminal_reason, s.get(a.id).state], ["human_approved", "verified"]);
  s.review(b.id, "verification", verify(b, cb, "deny"), at(3));
  s.review(b.id, "security", secure(cb), at(3));
  assert.throws(() => s.resolve(b.id, human(cb), at(4)), code("verification_did_not_pass"));
  assert.equal(s.resolve(b.id, human(cb, "deny"), at(4)).state, "rejected");
  s.review(c.id, "verification", verify(c, cc, "deny"), at(3));
  assert.equal(s.review(c.id, "security", secure(cc, "deny"), at(3)).state, "rejected");
});

test("a retry storm backs off and then stops for a person", (t) => {
  const { s } = open(t, { maxAttempts: 3, backoffMs: 10000 });
  add(s, task("a"));
  const lease = (now) => s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 1000 }, now);
  lease(at(0));
  assert.throws(() => lease(at(5)), code("retry_too_soon"));
  lease(at(10));
  assert.throws(() => lease(at(25)), code("retry_too_soon"));
  const k = lease(at(30)).fencing_token;
  assert.equal(k, 3);
  assert.throws(() => lease(at(200)), code("wrong_state"));
  assert.equal(s.get("task.a").state, "awaiting_human");
  assert.equal(s.events("task.a").at(-1).type, "retries_exhausted");
  assert.equal(s.resolve("task.a", human(s.get("task.a"), "allow", "task"), at(201)).state, "scoped");
  assert.equal(lease(at(202)).fencing_token, 4);
});

test("canceling stops subtasks and their late results, and dependents do not run", (t) => {
  const { s } = open(t);
  add(s, task("root"));
  add(s, readTask("child", { parent: "task.root" }));
  add(s, task("next", { depends_on: ["task.root"] }));
  s.start("task.child", analyst(1), at(1));
  const k = s.lease("task.root", { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)).fencing_token;
  s.start("task.root", writer, at(1), k);
  assert.throws(() => s.lease("task.next", { worktree: "wt.2", actor: writer, ttlMs: 1 }, at(1)), code("dependency_not_finished"));
  const x = s.cancel("task.root", lead, at(2));
  assert.deepEqual([x.state, x.terminal_reason, s.get("task.child").terminal_reason], ["expired", "cancelled", "parent_cancelled"]);
  assert.throws(() => s.submit("task.child", analyst(1), null, { answer: 1 }, at(3)), code("wrong_state"));
  assert.throws(() => s.beginEffect("task.root", writer, k, "w", {}, at(3)), code("wrong_state"));
  assert.throws(() => s.lease("task.next", { worktree: "wt.2", actor: writer, ttlMs: 1 }, at(3)), code("dependency_failed"));
  assert.throws(() => s.propose(readTask("late", { parent: "task.root" }), lead, at(3)), code("parent_is_finished"));
  assert.equal(s.cancel("task.root", lead, at(4)).updated_at, at(2));
});

test("only the orchestrator adds tasks, and subtasks cannot nest or write", (t) => {
  const { s } = open(t);
  s.propose(task("root"), lead, at());
  assert.throws(() => s.propose(task("x"), writer, at()), code("only_the_orchestrator_adds_tasks"));
  assert.throws(() => s.propose(task("x"), { ...lead, kind: "model" }, at()), code("only_the_orchestrator_adds_tasks"));
  s.propose(readTask("child", { parent: "task.root" }), lead, at());
  assert.throws(() => s.propose(readTask("deep", { parent: "task.child" }), lead, at()), code("no_nested_subtasks"));
  assert.throws(() => s.propose(task("w", { parent: "task.root" }), lead, at()), code("subtasks_are_read_only"));
  assert.throws(() => s.propose(task("root"), lead, at()), code("task_exists"));
  assert.throws(() => s.propose(task("x", { depends_on: ["task.none"] }), lead, at()), code("unknown_task"));
  assert.throws(() => s.propose(task("x", { profile: "security-reviewer" }), lead, at()), code("profile_cannot_write"));
  assert.throws(() => s.propose(task("x", { profile: "human-owner" }), lead, at()), code("not_an_agent_profile"));
  for (const n of [2, 3, 4]) s.propose(readTask(`c${n}`, { parent: "task.root" }), lead, at());
  assert.throws(() => s.propose(readTask("c5", { parent: "task.root" }), lead, at()), code("too_many_subtasks"));
});

function research(t, answers) {
  const { s } = open(t);
  add(s, task("root"));
  const kids = answers.map((_, i) => readTask(`h${i}`, { parent: "task.root" }));
  s.fanOut(kids, "Which change caused the failure?", lead, at());
  kids.forEach((x, i) => {
    s.accept(x.id, lead, at());
    s.start(x.id, analyst(i), at(1));
    if (answers[i] === undefined) { s.cancel(x.id, lead, at(2)); return; }
    const c = s.submit(x.id, analyst(i), null, { answer: answers[i] }, at(2));
    s.review(x.id, "verification", { ...verify(x, c), receipt: receipt(x, c, { subject: { kind: "task", digest: c }, author: analyst(i) }) }, at(3));
  });
  return s;
}

test("fan-out needs a comparison, and conflicting or missing answers go to a person", (t) => {
  const { s } = open(t);
  add(s, task("root"));
  const kids = [readTask("h1", { parent: "task.root" }), readTask("h2", { parent: "task.root" })];
  assert.throws(() => s.fanOut(kids, " ", lead, at()), code("comparison_required"));
  assert.throws(() => s.fanOut(kids.slice(0, 1), "Which?", lead, at()), code("bad_fan_out"));
  assert.throws(() => s.reconcile("task.root", at()), code("nothing_to_compare"));
  assert.deepEqual(research(t, ["a", "a"]).reconcile("task.root", at(4)), { agreed: true, answer: "a", from: ["task.h0", "task.h1"] });
  const split = research(t, ["a", "b"]);
  assert.equal(split.reconcile("task.root", at(4)).agreed, false);
  assert.equal(split.get("task.root").state, "awaiting_human");
  assert.deepEqual(split.events("task.root").at(-1).detail.answers.map((a) => a.answer), ["a", "b"]);
  const partial = research(t, ["a", undefined]);
  assert.equal(partial.reconcile("task.root", at(4)).agreed, false);
  assert.equal(partial.events("task.root").at(-1).type, "incomplete_research");
});

test("a person cannot approve a sealed candidate that lost a review to a research conflict", (t) => {
  const s = research(t, ["a", "b"]);
  const k = s.lease("task.root", { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(4)).fencing_token;
  s.start("task.root", writer, at(4), k);
  const c = s.submit("task.root", writer, k, { patch: 1 }, at(5));
  s.review("task.root", "verification", verify(s.get("task.root"), c), at(5));
  s.reconcile("task.root", at(6));
  assert.equal(s.get("task.root").state, "awaiting_human");
  assert.throws(() => s.resolve("task.root", human(c), at(7)), code("review_missing"));
});

test("a new holder cannot close a write that an earlier holder left open", (t) => {
  const { s } = open(t);
  add(s, task("a"));
  const lease = (who, now) => { const k = s.lease("task.a", { worktree: "wt.1", actor: who, ttlMs: 5000 }, now).fencing_token; s.start("task.a", who, now, k); return k; };
  s.beginEffect("task.a", writer, lease(writer, at(1)), "one", {}, at(2));
  const k = lease(writer2, at(10));
  assert.throws(() => s.completeEffect("task.a", writer2, k, "one", {}, at(11)), code("effect_not_open"));
  assert.throws(() => s.beginEffect("task.a", writer2, k, "one", {}, at(11)), code("effect_uncertain"));
});

test("steps, wall time, slots and tokens are bounded", (t) => {
  const { s } = open(t, { maxRunning: 2, maxTokens: 100 });
  const budget = { ...task("a").budget, max_steps: 1, max_wall_ms: 5000, max_tokens: 60 };
  for (const n of ["a", "b", "c"]) add(s, task(n, { budget: { ...budget, max_tokens: n === "c" ? 0 : 60 } }));
  add(s, task("d", { budget: { ...budget, max_tokens: 0 } }));
  const go = (n) => { const k = s.lease(`task.${n}`, { worktree: `wt.${n}`, actor: writer, ttlMs: 60000 }, at(1)).fencing_token; s.start(`task.${n}`, writer, at(1), k); return k; };
  const a = go("a");
  assert.throws(() => go("b"), code("token_reserve_exhausted"));
  const c = go("c");
  assert.throws(() => go("d"), code("no_free_slot"));
  s.checkpoint("task.a", writer, a, { step: 1, state_digest: D }, at(2));
  assert.throws(() => s.checkpoint("task.a", writer, a, { step: 2, state_digest: D }, at(2)), code("step_budget_exhausted"));
  assert.throws(() => s.beginEffect("task.c", writer, c, "w", {}, at(7)), code("wall_budget_exhausted"));
  assert.deepEqual(["a", "c"].map((n) => s.get(`task.${n}`).state), ["expired", "expired"]);
  // A reader that died is cleaned up by the same limit.
  add(s, readTask("r", { budget }));
  s.start("task.r", analyst(1), at(8));
  s.sweep(at(60));
  assert.equal(s.get("task.r").terminal_reason, "wall_budget_exhausted");
});

test("a clock that moves back and a malformed time are refused", (t) => {
  const { s } = open(t);
  s.propose(task("a"), lead, at());
  assert.throws(() => s.accept("task.a", lead, "2025-12-31T00:00:00Z"), code("clock_moved_back"));
  assert.throws(() => s.accept("task.a", lead, "2026-02-30T00:00:00Z"), code("invalid_time"));
  assert.equal(s.get("task.a").state, "proposed");
});

test("a restored backup cannot bring back dead work, and a person can adopt it", (t) => {
  const o = open(t);
  add(o.s, task("a"));
  const old = o.s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 5000 }, at(1)).fencing_token;
  o.s.start("task.a", writer, at(1), old);
  const backup = `${o.file}.bak`;
  copyFileSync(o.file, backup);
  o.s.lease("task.a", { worktree: "wt.1", actor: writer2, ttlMs: 60000 }, at(10));
  o.s.cancel("task.a", lead, at(11));
  copyFileSync(backup, o.file);
  const s = o.restart();
  assert.equal(s.get("task.a").state, "running");
  assert.throws(() => s.submit("task.a", writer, old, { patch: 1 }, at(2)), { kind: "drift", code: "store_rolled_back" });
  assert.throws(() => s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 1 }, at(20)), code("store_rolled_back"));
  assert.throws(() => s.adoptRestored(human({ wrong: 1 }, "allow", "evidence"), at(21)), code("subject_changed"));
  s.adoptRestored(human(s.rollback(), "allow", "evidence"), at(21));
  assert.equal(s.rollback(), null);
  assert.equal(s.get("task.a").state, "awaiting_human");
  assert.throws(() => s.adoptRestored(human({}, "allow", "evidence"), at(22)), code("nothing_was_restored"));
  s.resolve("task.a", human(s.get("task.a"), "allow", "task"), at(22));
  // Tokens 1 and 2 were given out before the restore. Neither is given out again, also for a new worktree.
  assert.ok(s.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(23)).fencing_token > 2);
  add(s, task("b"));
  assert.ok(s.lease("task.b", { worktree: "wt.new", actor: writer, ttlMs: 60000 }, at(24)).fencing_token > 2);
});

test("a deleted database, a lost or damaged anchor and a second store are refused", (t) => {
  const o = open(t);
  add(o.s, task("a"));
  const good = readFileSync(o.anchor);
  rmSync(o.anchor);
  assert.throws(() => add(o.s, task("b")), code("anchor_missing"));
  writeFileSync(o.anchor, "{");
  assert.throws(() => add(o.s, task("b")), code("anchor_damaged"));
  writeFileSync(o.anchor, good);
  add(o.s, task("b"));
  const other = new TaskStore(path.join(tempDir(t), "other.sqlite"), { anchor: o.anchor });
  t.after(() => other.close());
  assert.throws(() => add(other, task("c")), code("store_rolled_back"));
  assert.throws(() => new TaskStore(o.file), code("anchor_required"));
  assert.throws(() => new TaskStore(o.file, { anchor: o.file }), code("anchor_beside_database"));
  assert.throws(() => new TaskStore(o.file, { anchor: path.join(path.dirname(o.file), "sub", "a.json") }), code("anchor_beside_database"));
});

test("the sealed digest covers the candidate only, or what the verifier uses to name it", (t) => {
  const a = open(t).s;
  add(a, task("a"));
  const k = a.lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 60000 }, at(1)).fencing_token;
  a.start("task.a", writer, at(1), k);
  assert.equal(a.submit("task.a", writer, k, { patch: 1 }, at(2), { facts: ["x"] }), digest({ patch: 1 }));
  assert.deepEqual(a.candidate("task.a").context, { facts: ["x"] });
  const b = open(t, { digestOf: () => D }).s;
  const x = task("b");
  const c = seal(b, x);
  assert.equal(c, D);
  b.review(x.id, "verification", verify(x, c), at(3));
  assert.equal(b.review(x.id, "security", secure(c, "deny"), at(3)).state, "awaiting_human");
  assert.equal(b.resolve(x.id, human(c), at(4)).state, "verified");
});

test("records are checked by the authenticator, and marked when there is none", (t) => {
  const x = task("a");
  const signed = (v) => ({ signed: v });
  const authenticate = (e, { purpose }) => { if (!e.signed) throw new DsiError("refused", "not_signed", purpose); return e.signed; };
  const { s } = open(t, { authenticate });
  const c = seal(s, x);
  const v = verify(x, c);
  assert.throws(() => s.review(x.id, "verification", v, at(3)), code("not_signed"));
  assert.throws(() => s.review(x.id, "verification", { ...v, decision: signed(v.decision) }, at(3)), code("not_signed"));
  s.review(x.id, "verification", { decision: signed(v.decision), receipt: signed(v.receipt) }, at(3));
  s.review(x.id, "security", { decision: signed(secure(c, "deny").decision) }, at(3));
  assert.throws(() => s.resolve(x.id, human(c), at(4)), code("not_signed"));
  assert.equal(s.resolve(x.id, signed(human(c)), at(4)).state, "verified");
  assert.deepEqual(s.reviews(x.id).map((r) => [r.authenticated, r.decision.signed !== undefined]), [[true, true], [true, true]]);
  const plain = open(t, { authenticate: null }).s;
  const d = seal(plain, x);
  plain.review(x.id, "security", secure(d), at(3));
  assert.equal(plain.reviews(x.id)[0].authenticated, false);
  plain.review(x.id, "verification", verify(x, d, "deny"), at(3));
  for (const outcome of ["allow", "deny"]) assert.throws(() => plain.resolve(x.id, human(d, outcome), at(4)), code("authenticator_required"));
  assert.throws(() => plain.adoptRestored(human({}, "allow", "evidence"), at(4)), code("authenticator_required"));
  assert.equal(plain.get(x.id).state, "awaiting_human");
});

test("losing only the last change is noticed too", (t) => {
  const o = open(t);
  add(o.s, task("a"));
  copyFileSync(o.file, `${o.file}.bak`);
  o.s.cancel("task.a", lead, at(1));
  copyFileSync(`${o.file}.bak`, o.file);
  assert.throws(() => o.restart().lease("task.a", { worktree: "wt.1", actor: writer, ttlMs: 1 }, at(2)), code("store_rolled_back"));
});
