// What the ledger must not believe: changed rows, claimed reviews, old answers and receipts of the author. Found by an independent review.
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import path from "node:path";
import test from "node:test";
import { Executor } from "../../src/operations/executor.mjs";
import { buildIncident } from "../../src/operations/incident.mjs";
import { PRECONDITIONS } from "../../src/operations/states.mjs";
import { judge } from "../../src/operations/reviews.mjs";
import { setup } from "./kit.mjs";

const judgeOf = (view, envelopes, w, now) => judge({ view, envelopes, threads: [], authority: w.authority, epoch: 1, now });
const start = (t, script) => { const k = setup(t, script), l = k.ledger(), e = k.engine(l); k.start(e); return { k, l, e, w: k.world }; };
const fence = (k, l) => l.view(k.wf).lease.fence;

test("a changed row stops the work, wherever it is, in this process and in a new one", async (t) => {
  for (const [where, hide] of [["ORDER BY seq DESC LIMIT 1", false], ["WHERE type = 'transition' ORDER BY seq LIMIT 1", false], ["ORDER BY seq DESC LIMIT 1", true]]) {
    const { k, l, e } = start(t, { tests: ["failed", "failed", "failed", "failed"] }); await k.until(e, "tests_failed"); l.close();
    const db = new DatabaseSync(path.join(k.at.dir, "operations.sqlite")); db.exec("DROP TRIGGER events_no_update");
    const row = db.prepare(`SELECT seq, body FROM events ${where}`).get(); assert.ok(row);
    db.prepare("UPDATE events SET body = ? WHERE seq = ?").run(hide ? row.body.replace("fail_tests", "pass_tests").replace('"to":"tests_failed"', '"to":"tests_passed"') : row.body.replace("{", '{"x":1,'), row.seq); db.close();
    const again = k.ledger(); assert.throws(() => again.view(k.wf), { code: "ledger_damaged", kind: "drift" }); assert.throws(() => again.acquire(k.wf, "w", 1000, k.world.clock.now() + 9e6), { code: "ledger_damaged" });
    await assert.rejects(k.engine(again).step(k.wf), { code: "ledger_damaged" });
  }
});

test("nobody can claim a review: the ledger judges the signed ones itself", async (t) => {
  const { k, l, e, w } = start(t); const v = await k.until(e, "review_requested"), now = w.clock.now(), given = { verdict: { status: "approved", head: v.head, patch_digest: v.patch_digest, accepted: [] } };
  assert.throws(() => l.transition(k.wf, fence(k, l), "accept_review", given, now), { code: "review_claimed" });
  w.review(v); const envelopes = w.github.reviews(v.pull); assert.equal(envelopes.length, 2);
  assert.throws(() => l.transition(k.wf, fence(k, l), "accept_review", given, now, { envelopes, threads: [] }), { code: "review_claimed" }, "and the verdict has to name them");
  assert.throws(() => l.transition(k.wf, fence(k, l), "accept_review", given, now, { envelopes: envelopes.slice(1), threads: [] }), { code: "review_claimed" });
  const good = { verdict: { ...given.verdict, accepted: judgeOf(l.view(k.wf), envelopes, w, now).accepted } };
  for (const more of [{}, { threads: [{ id: "t1", resolved: false }] }]) assert.throws(() => l.transition(k.wf, fence(k, l), "accept_review", good, now, { envelopes, ...more }), { code: "review_claimed" }, "an open or unknown thread");
  assert.equal((await e.step(k.wf)).state, "ci_pending");
});

test("a receipt from the future verifies nothing, and an authority with its own answers is refused", async (t) => {
  const { k, l, e, w } = start(t); await k.until(e, "tests_running"); const plain = w.tools.verify; w.tools.verify = async (x) => ({ ...await plain(x), finished_at: "2099-01-01T00:00:00.000Z" });
  await e.step(k.wf); assert.deepEqual([l.view(k.wf).state, l.view(k.wf).reason], ["escalated", "verification_not_valid"]);
  for (const name of ["authorize", "verify", "isRevoked"]) { const own = Object.create(Object.getPrototypeOf(w.authority), Object.getOwnPropertyDescriptors(w.authority)); own[name] = () => ({ decision: "allow" }); assert.throws(() => k.engine(l, { authority: own }), { code: "authority_integration_pending" }, name); }
});

test("a yes from before a no does not answer the question that comes after it", async (t) => {
  const { k, l, e, w } = start(t); const v = await k.until(e, "decision_pending"), early = w.approve("release", v.release_digest); w.clock.advance(60_000);
  await e.decide(k.wf, w.approve("release", v.release_digest, "deny")); assert.equal(l.view(k.wf).state, "escalated"); w.clock.advance(60_000);
  await e.inspect(k.wf); await e.resolve(k.wf, "resume", w.resolution(l.view(k.wf), "resume")); const back = await k.until(e, "decision_pending"); assert.equal(back.release_digest, v.release_digest);
  assert.throws(() => e.decide(k.wf, early), { code: "approval_before_the_question" }); w.clock.advance(60_000);
  assert.equal(e.decide(k.wf, w.approve("release", back.release_digest)).state, "completed_simulation");
});

test("a receipt of another author, or from before the candidate, verifies nothing", async (t) => {
  for (const change of [{ author: { id: "somebody.else", role: "test-simulation-engineer", kind: "model" } }, { finished_at: "2020-01-01T00:00:00.000Z", started_at: "2020-01-01T00:00:00.000Z" }]) {
    const { k, l, e, w } = start(t), plain = w.tools.verify; w.tools.verify = async (v) => ({ ...await plain(v), ...change }); await k.until(e, "escalated"); assert.equal(l.view(k.wf).reason, "verification_not_valid", JSON.stringify(change));
  }
  assert.equal(PRECONDITIONS.receipt_passed({}, { receipt: null }), false);
});

test("an object that only says that it is the mock authority is refused", (t) => {
  const { l, w } = start(t), look = { kind: "mock", authorize: () => ({ decision: "allow" }), verify: () => null };
  assert.throws(() => new Executor({ ledger: l, transport: w.github, authority: look, clock: w.clock, actor: w.engineActor }), { code: "authority_integration_pending" });
});

test("a name that every object has is no operation", async (t) => {
  const { k, l, e, w } = start(t); await k.until(e, "branch_proposed");
  for (const kind of ["constructor", "toString", "__proto__"]) assert.throws(() => l.intend(k.wf, fence(k, l), { key: "k", kind, args: {}, grant: "g" }, w.clock.now()), { code: "operation_disabled" });
});

test("a pull request from a fork on the same files stops the work, and a task for a fork never starts", async (t) => {
  const { k, l, e, w } = start(t); w.github.world.addPull({ number: 77, title: "From a fork", head_repo: "someone/fork", branch: "patch-1", paths: ["src/app/main.mjs"] });
  await k.until(e, "escalated"); assert.equal(l.view(k.wf).reason, "competing_pull_request"); assert.equal(w.github.pull(77).state, "open", "it belongs to somebody else");
  const other = setup(t), task = { ...other.world.task, target: { ...other.world.task.target, repo: "someone/fork" } };
  assert.throws(() => other.engine(other.ledger()).start(other.wf, { task, issue: 7, author: other.world.author, author_person: "wes" }), { code: "wrong_repository" });
});

test("a key that somebody writes into an incident does not reach the report", async (t) => {
  const { k, l, e, w } = start(t, { ci: [[{ Check: "dependency" }]] }); await k.until(e, "escalated"); const key = `gh${"p_"}${"a".repeat(36)}`;
  const text = JSON.stringify(buildIncident(l, k.wf, { at: w.clock.now(), cause: { statement: `Leaked ${key}`, confidence: "low" }, remediation: [`Rotate ${key}`], regression_tests: [key], actions: [{ what: `Tell ${key}`, done: true }, { what: key, done: false }] }));
  assert.ok(!text.includes(key)); assert.match(text, /\[token\]/);
});
