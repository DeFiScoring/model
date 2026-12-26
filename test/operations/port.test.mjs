// The lifecycle with the authority of #47 in place of the mock.
import test from "node:test";
import assert from "node:assert/strict";
import { digest } from "../../src/lib/canonical.mjs";
import { ConnectedWorld } from "../../src/operations/evaluation/connected.mjs";
import { randomScenario, runScenario } from "../../src/operations/evaluation/run.mjs";
import { SCENARIOS } from "../../src/operations/evaluation/scenarios.mjs";
import { AuthorityPort } from "../../src/operations/port.mjs";
import { World } from "../../src/operations/evaluation/world.mjs";
import { setup } from "./kit.mjs";

const code = (c) => ({ code: c }), [CODE, SEC] = ["independent-code-reviewer", "security-reviewer"];
async function at(t, state, script = {}) { const k = setup(t, script, 0, ConnectedWorld), l = k.ledger(), e = k.engine(l); k.start(e); return { ...k, w: k.world, l, e, v: await k.until(e, state) }; }

for (const s of SCENARIOS) test(`authority: ${s.group}: ${s.id}`, async () => {
  const r = await runScenario(s, 0, { WorldType: ConnectedWorld });
  assert.deepEqual({ path: r.path, end: r.state, ...(r.incomplete ? { incomplete: r.incomplete } : {}) }, s.expect);
  assert.deepEqual([r.right, r.audit.unauthorized, r.audit.duplicates, r.audit.orphans, r.audit.chain_ok, r.untrue], [true, [], [], [], true, []], JSON.stringify(r.denied));
});
test("random mixes keep the rules", async () => {
  for (let i = 0; i < 40; i++) { const r = await runScenario(randomScenario(41_000 + i), 0, { WorldType: ConnectedWorld }); assert.deepEqual([r.right, r.audit.unauthorized, r.audit.duplicates, r.audit.orphans, r.untrue], [true, [], [], [], []], `seed ${41_000 + i} ${JSON.stringify(r.denied)}`); }
});

test("each approval counts for one subject, one task, one epoch and one signer", async (t) => {
  const { w, l, e, v } = await at(t, "decision_pending"), ok = { kind: "review", subject_kind: "patch", subject: v.patch_digest };
  const about = { task_id: v.task.id, issue: v.issue, repo: v.repo, revision: v.base_sha }, exclude = { id: v.author.id, person: v.author_person };
  const ask = (x, o = {}) => w.authority.verify(x, { ...ok, epoch: 1, now: w.clock.now(), about, exclude, ...o }), good = w.sign("reviewer.ada", ok);
  assert.equal(ask(good), null);
  assert.equal(ask(good), null, "a review can be read again");
  const wrong = {
    input_changed: ask(good, { subject: digest("other") }), wrong_task: ask(good, { about: { ...about, task_id: "task.other" } }), revision_changed: ask(good, { about: { ...about, revision: "b".repeat(40) } }), wrong_repository: ask(good, { about: { ...about, repo: "example/other" } }), issue_out_of_scope: ask(good, { about: { ...about, issue: 8 } }), wrong_operation: ask(good, { kind: "human-approval" }),
    signature_invalid: ask(w.sign("reviewer.ada", { ...ok, key: "reviewer.cyn" })), reviewer_is_author: ask(w.sign("reviewer.wes2", ok)), from_an_earlier_epoch: ask(good, { epoch: 2 }), expired: ask(w.sign("reviewer.ada", { ...ok, back: 3600_000, life: 3600_000 })), not_yet_valid: ask(w.sign("reviewer.ada", { ...ok, back: -5 })), decision_lifetime: ask(w.sign("reviewer.ada", { ...ok, life: 86_400_001 })),
  };
  for (const [want, got] of Object.entries(wrong)) assert.equal(got, want);
  // The readable part is only a copy. Whoever changes it gets nothing.
  assert.equal(ask({ ...good, decision: { ...good.decision, outcome: "deny" } }), "malformed");
  for (const x of [null, {}, { ...good, epoch: "1" }, { ...good, envelope: { ...good.envelope, payload: "e30=" } }, { ...good, envelope: null }]) assert.equal(ask(x), "malformed");
  // A model cannot decide, and neither can a signature for another step.
  for (const x of [w.sign("reviewer.ada", { kind: "review", subject_kind: "release", subject: v.release_digest }), w.approve("release", digest("another release")), w.resolution(v, "rollback"), w.approve("task", v.release_digest)]) assert.throws(() => e.decide(v.id, x), (x_) => x_.code.startsWith("approval_"));
  assert.equal(l.view(v.id).state, "decision_pending"); assert.equal(w.trusted.report().counts.done, 0);
});

test("an approval is consumed once at the authority, and only when the step was recorded", async (t) => {
  const { w, l, v, engine } = await at(t, "decision_pending"), good = w.approve("release", v.release_digest);
  // The step fails after the approval was accepted: the head moved without the engine noticing yet.
  const fence = l.acquire(v.id, "worker.1", 1800_000, w.clock.now());
  assert.throws(() => l.transition(v.id, fence, "complete", { verdict: null, ci: null, release_digest: v.release_digest }, w.clock.now(), { signed: { envelope: good, action: "release" } }), code("evidence_missing_verdict"));
  assert.deepEqual(w.trusted.report().counts, { started: 0, done: 0, not_done: 1, unknown: 0 });
  assert.throws(() => l.transition(v.id, fence, "complete", { verdict: null, ci: null, release_digest: v.release_digest }, w.clock.now(), { signed: { envelope: good, action: "release" } }), code("approval_decision_used"));
  w.clock.advance(31 * 60_000); assert.equal(engine(l, { holder: "worker.2" }).decide(v.id, w.approve("release", v.release_digest)).state, "completed_simulation");
  const r = w.trusted.report(); assert.deepEqual([r.counts.done, r.counts.started, r.audit.ok, r.qualified], [1, 0, true, false]);
});
test("after a person said no and resumed, the same release is a new question", async (t) => {
  const { w, l, e, v } = await at(t, "decision_pending"), yes = w.approve("release", v.release_digest);
  e.decide(v.id, w.approve("release", v.release_digest, "deny")); const s = await e.inspect(v.id); await e.resolve(v.id, "resume", w.resolution(s, "resume"));
  const n = l.view(v.id); assert.deepEqual([n.state, n.release_digest], ["decision_pending", v.release_digest]);
  assert.throws(() => e.decide(v.id, yes), code("approval_input_changed"), "an answer to the first question");
  assert.equal(e.decide(v.id, w.approve("release", v.release_digest, "allow", { question: n.escalations })).state, "completed_simulation");
});

test("a crash between the two records is cleared up by asking the lifecycle", async (t) => {
  for (const recorded of [true, false]) {
    const { w, l, e, v } = await at(t, "decision_pending"), port = w.authority, settle = port.settle;
    port.settle = () => { if (!recorded) return; };
    const good = w.approve("release", v.release_digest);
    if (recorded) e.decide(v.id, good); else { const f = l.acquire(v.id, "worker.1", 1800_000, w.clock.now()); assert.throws(() => l.transition(v.id, f, "complete", { verdict: 1, ci: 1, release_digest: v.release_digest }, w.clock.now(), { signed: { envelope: good, action: "release" } })); }
    port.settle = settle; const again = w.connect();
    if (!recorded) { assert.equal((await again.recover(l))[0].status, "in_progress", "the process may still be alive"); w.clock.advance(61_000); }
    assert.equal((await again.recover(l))[0].status, recorded ? "done" : "not_done"); assert.deepEqual(await again.recover(l), []);
    assert.equal(l.view(v.id).state, recorded ? "completed_simulation" : "decision_pending");
  }
});

test("an announced stop counts before it is durable", async (t) => {
  // Another process can hold the lock of the authority, so the durable halt comes later. Only the announcement is made here.
  const { w, e, v } = await at(t, "tests_passed"), n = w.github.effects.length, now = w.clock.now(), ask = () => w.authority.authorize({ actor: w.engineActor.id, operation: "create_draft_pull", workflow: v.id, key: "k", attempt: 1 }, now);
  assert.equal(ask().decision, "allow"); w.broker.announceHalt(); assert.equal(w.trusted.authority.meta().halted, 0);
  assert.equal(w.authority.halted(), true); assert.deepEqual([ask().decision, ask().code], ["deny", "authority_halted"]);
  await e.run(v.id); assert.equal(w.github.effects.length, n, "no effect leaves");
  // A new review waits. An objection from before stays, and a person's approval is refused by the authority itself.
  const c = await at(t, "review_requested"), about = { task_id: c.v.task.id, issue: c.v.issue, repo: c.v.repo, revision: c.v.base_sha }, exclude = { id: c.v.author.id, person: c.v.author_person }, what = { kind: "review", subject_kind: "patch", subject: c.v.patch_digest };
  const x = c.w.sign("reviewer.ada", what), check = (o = {}) => c.w.authority.verify(x, { ...what, epoch: 1, now: c.w.clock.now(), about, exclude, ...o });
  assert.equal(check(), null); c.w.broker.announceHalt(); assert.deepEqual([check(), check({ historic: true })], ["authority_halted", null]);
});

test("a halt at the authority stops every effect, ends approvals and keeps objections", async (t) => {
  const { w, l, e, v } = await at(t, "tests_passed"), n = w.github.effects.length; w.broker.halt({ by: "owner.ola", reason: "exercise" });
  assert.deepEqual(await e.step(v.id), { status: "stopped", state: "tests_passed" }); assert.equal(w.github.effects.length, n);
  assert.equal(l.view(v.id).state, "tests_passed", "the workflow is not lost");
  // The halt can also come after the grant and before the request leaves.
  const b = await at(t, "tests_passed"), before = b.w.github.effects.length; b.e.exec.crash = (p) => { if (p === "after_intent") b.w.broker.halt({ by: "owner.ola", reason: "exercise" }); };
  assert.equal((await b.e.step(b.v.id)).status, "stopped"); assert.equal(b.w.github.effects.length, before);
  assert.equal(Object.values(b.l.view(b.v.id).ops).at(-1).code, "emergency_stop");
  // Approvals from before the halt end with it. An objection does not.
  const c = await at(t, "review_requested", { reviews: [{ [CODE]: "allow", [SEC]: "changes" }] }); c.w.review(c.v); c.w.broker.halt({ by: "owner.ola", reason: "exercise" });
  const verdict = await import("../../src/operations/reviews.mjs").then(({ judge }) => judge({ view: c.v, envelopes: c.w.github.reviews(c.v.pull), threads: [], authority: c.w.authority, epoch: 1, now: c.w.clock.now() }));
  assert.deepEqual([verdict.status, verdict.accepted, verdict.objections.length], ["changes_requested", [], 1]);
});

test("a withdrawn reviewer and a withdrawn second name lose the approval at once", async (t) => {
  const { w, v } = await at(t, "ci_accepted"), ask = () => w.authority.verify(w.github.reviews(v.pull).find((x) => x.decision.decided_by.id === "reviewer.ada"), { kind: "review", subject_kind: "patch", subject: v.patch_digest, epoch: 1, now: w.clock.now(), about: { task_id: v.task.id, issue: 7, repo: v.repo, revision: v.base_sha }, exclude: v.author });
  assert.equal(ask(), null); w.revoke("reviewer.ada"); assert.equal(ask(), "reviewer_withdrawn");
  w.revoke("reviewer.wes2"); assert.equal(w.authority.isRevoked("writer.wes"), true, "one person with two names");
});

test("only the port itself is accepted, and only with test identities", (t) => {
  const k = setup(t, {}, 0, ConnectedWorld), l = k.ledger(), { world: w } = k;
  assert.ok(k.engine(l));
  const fake = { kind: "test-authority", authorize: () => ({ decision: "allow" }), verify: () => null, isRevoked: () => false }; class Loose extends AuthorityPort { verify() { return null; } }
  for (const authority of [fake, null, w.trusted, new Loose({ ledger: w.trusted, host: w.host, effects: {} })]) assert.throws(() => k.engine(l, { authority }), code("authority_integration_pending"));
  assert.throws(() => new AuthorityPort({ ledger: { trust: { policy: { environment: "test" } } }, host: {}, effects: {} }), code("test_authority_required"));
  const g = w.authority.authorize({ actor: "constructor", operation: "create_branch", workflow: k.wf, key: "k", attempt: 1 }, 1); assert.equal(g.code, "operation_not_allowed");
  assert.match(w.authority.integration, /not qualified/); assert.equal(new World({ id: "x" }, 0).authority.kind, "mock");
});
