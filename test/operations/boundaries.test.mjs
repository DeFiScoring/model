// Exact limits and rare branches. A mutation check showed that the other tests let changes here pass.
import test from "node:test";
import assert from "node:assert/strict";
import { digest } from "../../src/lib/canonical.mjs";
import { MAX_APPROVAL_MS, MockAuthority, signDecision } from "../../src/operations/authority.mjs";
import { analyze, firstFailure, gate } from "../../src/operations/ci.mjs";
import { lookup } from "../../src/operations/executor.mjs";
import { check } from "../../src/operations/states.mjs";
import { selectReviewers } from "../../src/operations/reviews.mjs";
import { buildIncident, renderIncident } from "../../src/operations/incident.mjs";
import { marker, operationKey } from "../../src/operations/operations.mjs";
import { TREE, World } from "../../src/operations/evaluation/world.mjs";
import { LOGS } from "../../src/operations/evaluation/logs.mjs";
import { setup } from "./kit.mjs";

test("the authority at its exact limits", () => {
  const w = new World({ id: "limits" }, 0); const now = w.clock.now(); const subject = digest("s"); const HOUR = 3600_000;
  const ask = (e, extra = {}) => w.authority.verify(e, { kind: "review", subject_kind: "patch", subject, epoch: 1, now, ...extra });
  const s = (extra = {}, by = "reviewer.ada") => w.sign(by, { kind: "review", subject_kind: "patch", subject, ...extra });
  assert.equal(ask(s()), null, "valid from its first moment");
  assert.equal(ask(s({ back: HOUR, life: HOUR })), "expired", "not valid at its last moment"); assert.equal(ask(s({ back: HOUR, life: HOUR + 1 })), null);
  assert.equal(ask(s({ back: -1 })), "not_yet_valid"); assert.equal(ask(s({ life: MAX_APPROVAL_MS })), null); assert.equal(ask(s({ life: MAX_APPROVAL_MS + 1 })), "bad_lifetime");
  assert.equal(ask(s({ life: 0 })), "bad_lifetime");
  assert.equal(ask(s({ kind: "human-approval" })), "malformed", "the shared contract already refuses an approval by a model"); assert.equal(ask(w.approve("patch", subject)), "wrong_kind");
  const e = s(); const change = (d) => signDecision({ ...e.decision, ...d }, 1, w.privateKey("reviewer.ada"));
  assert.equal(ask(change({ decided_by: { ...e.decision.decided_by, role: "security-reviewer" } })), "not_registered"); assert.equal(ask(change({ decided_by: { ...e.decision.decided_by, kind: "tool" } })), "not_registered");
  assert.equal(ask({ ...e, epoch: 1.5 }), "malformed"); assert.equal(ask({ ...e, epoch: "1" }), "malformed"); assert.equal(ask({ ...e, signature: 7 }), "malformed"); assert.equal(ask({ ...e, schema: "x" }), "malformed"); assert.equal(ask({ ...e, signature: "" }), "bad_signature");
  assert.equal(ask(e, { subject_kind: "release" }), "for_something_else");
  assert.equal(ask(e, { exclude: { id: "REVIEWER.ADA", person: "x" } }), "not_independent"); assert.equal(ask(e, { exclude: { id: "x", person: "ada" } }), "not_independent"); assert.equal(ask(e, { exclude: { id: "x", person: "y" } }), null);
  const own = w.approve("task", subject); const human = (action) => w.authority.verify(own, { kind: "human-approval", subject_kind: "task", subject, action, epoch: 1, now });
  assert.equal(human("resume"), null); assert.equal(human("merge"), "not_allowed_to_approve");
  // A model that is registered with a right to approve still is no person.
  const odd = new MockAuthority({ principals: [{ id: "reviewer.ada", person: "ada", kind: "model", role: "independent-code-reviewer", public_key: w.publicKey("reviewer.ada"), approves: ["resume"] }], policy: {} });
  assert.equal(odd.verify(s({ kind: "human-approval" }), { kind: "human-approval", subject_kind: "patch", subject, action: "resume", epoch: 1, now }), "malformed");
});

test("a CI result that is no result is neither accepted nor pending", () => {
  for (const c of [null, undefined, 7, "passed", {}, { checks: "x" }, { checks: null }]) { const g = gate(c, { head: "a", required: [{ name: "x", workflow: "y" }] }); assert.deepEqual([g.accepted, g.pending, g.reasons], [false, false, ["no_result"]]); }
});

test("the log of another job is not used, and only its own block explains a failed test", () => {
  const head = "c".repeat(40); const W = "ci.yml"; const required = [{ name: "Check", workflow: W }];
  const run = (state, logs) => { const c = { sha: head, event: "pull_request", checks: [{ name: "Check", workflow: W, state, attempt: 1 }], mixed_outcomes: [], gaps: [] }; return analyze({ ci: c, gate: gate(c, { head, required }), logs, tree: TREE }); };
  for (const l of [{ check: "Other", workflow: W }, { check: "Check", workflow: "other.yml" }]) { assert.equal(run("cancelled", [{ ...l, text: LOGS.timeout.text }]).kind, "canceled"); assert.equal(run("failed", [{ ...l, text: LOGS.unit.text }]).kind, "unknown"); }
  const f = firstFailure("ok 1 - a\nnot ok 2 - first\nnot ok 3 - second\n  location: '/x/test/app/main.test.mjs:9:1'\n  error: 'ENOSPC'", { tree: TREE });
  assert.deepEqual([f.log_line, f.test, f.path, f.line, f.inside, f.failures], [2, "first", null, null, null, 2]);
  assert.equal(firstFailure(`not ok 1 - far\n${"x\n".repeat(80)}  location: '/x/test/app/main.test.mjs:9:1'`, { tree: TREE }).path, null, "a block has an end");
});

test("an object is ours only with the marker and the account", (t) => {
  const { world: { github: g } } = setup(t); const mark = marker("wf.a", "k"); const pull = (n, extra) => g.world.addPull({ number: n, branch: `b${n}`, ...extra }); const look = (n) => lookup(g, "wf.a", "k", "create_draft_pull", { branch: `b${n}` }, "me");
  pull(1, { by: "me", body: mark }); pull(2, { by: "me", body: "x" }); pull(3, { by: "other", body: mark }); pull(4, { by: "me", body: mark, state: "closed" }); pull(5, { by: "me", body: mark }); g.world.addPull({ number: 6, branch: "b5", by: "me", body: mark });
  assert.deepEqual([look(1), look(2), look(3), look(4), look(5)], [{ target: "pull:1", number: 1 }, "taken", "taken", null, "taken"]);
});

test("our own late request that arrives between the look and the second send is recognized", async (t) => {
  const k = setup(t); const l = k.ledger(); const { world: w } = k; let n = 0;
  const e = k.engine(l, { crash: (p, kind) => { if (p === "after_intent" && kind === "create_draft_pull" && ++n === 2) w.clock.advance(100_000); } }); k.start(e); w.github.world.fault("create_draft_pull", "timeout_late");
  const v = await k.until(e, "draft_pr_prepared"); const op = Object.values(v.ops).find((o) => o.kind === "create_draft_pull");
  assert.deepEqual([n, op.attempts, op.state, op.via, w.github.openPulls().length], [2, 3, "confirmed", "already_there", 1]);
});

test("what stays visible after a rollback is listed, and an incident names what is unknown", async (t) => {
  const k = setup(t, { reviews: [{ "security-reviewer": "changes" }] }); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); w.github.world.fault("create_comment", "timeout_lost"); const v = await k.until(e, "escalated");
  const r = buildIncident(l, k.wf, { at: w.clock.now(), reproduction: { ran: "yes", runs: 1, failures: 1 } });
  assert.deepEqual([r.effects.unknown, r.reproduction.ran], [["create_comment"], false]); assert.ok(r.corrective_actions.open.includes("Find out by hand whether create_comment happened"));
  assert.match(renderIncident(r), /- Stopped: operation\\_outcome\\_unknown\n/); assert.doesNotMatch(renderIncident(r), /- "/);
  assert.equal(v.live.length, 2); await e.resolve(k.wf, "rollback", w.resolution(await e.inspect(k.wf), "rollback"));
  const end = l.events(k.wf).at(-1).body.facts; assert.deepEqual([end.residue, l.view(k.wf).live], [["request_reviewers"], []]);
});

test("the residue covers comments and reruns", async (t) => {
  const k = setup(t, { human: "deny", reviews: [{ "security-reviewer": "changes" }], ci: [[], [{ Check: "network" }]] }); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); const v = await k.until(e, "decision_pending");
  e.decide(k.wf, w.approve("release", v.release_digest, "deny")); await e.resolve(k.wf, "rollback", w.resolution(await e.inspect(k.wf), "rollback"));
  assert.deepEqual([...new Set(l.events(k.wf).at(-1).body.facts.residue)].sort(), ["create_comment", "request_reviewers", "rerun_checks"]);
});

test("an operation takes exactly its arguments", () => {
  const key = (args) => operationKey("wf.a", "close_pull", args); assert.match(key({ pull: 1 }), /^[0-9a-f]{64}$/);
  for (const bad of [{}, { pull: undefined }, { other: 1 }, { pull: 1, force: true }]) assert.throws(() => key(bad), { code: "operation_arguments" });
});

test("a decision that is awaited again keeps its first date", async (t) => {
  const k = setup(t, { again: true, reviews: [{ "security-reviewer": "short", life: 3 * 3600_000 }] }); const l = k.ledger(); const e = k.engine(l); k.start(e); const first = (await k.until(e, "decision_pending")).asked_at;
  await k.until(e, "review_requested"); assert.equal((await k.until(e, "decision_pending")).asked_at, first);
});

test("a stopped workflow accepts only an undo, and only after a person approved the rollback", async (t) => {
  const k = setup(t, { reviews: [{ "security-reviewer": "reject" }] }); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); const v = await k.until(e, "escalated"); const now = w.clock.now(); const f = v.lease.fence;
  const undo = { key: "u", kind: "close_pull", args: { pull: v.pull }, grant: "g" }; const add = { key: "a", kind: "create_comment", args: { pull: v.pull, body: "x" }, grant: "g" };
  for (const o of [undo, add]) assert.throws(() => l.intend(k.wf, f, o, now), { code: "workflow_is_escalated" });
  l.startRollback(k.wf, f, w.resolution(v, "rollback"), now);
  assert.throws(() => l.intend(k.wf, f, add, now), { code: "workflow_is_escalated" }); assert.equal(l.intend(k.wf, f, undo, now), 1);
});

test("with equal expertise the less busy reviewer is asked", () => {
  const r = (id, load) => ({ id, person: id, role: "independent-code-reviewer", expertise: ["src/"], load }); const pick = (registry, paths = ["src/a"]) => selectReviewers({ registry, author: { id: "w", person: "w" }, paths }).reviewers[0].id;
  assert.equal(pick([r("a", 5), r("b", 1)]), "b"); assert.equal(pick([r("b", 1), r("a", 1)]), "a"); assert.equal(pick([{ ...r("a", 0) }, { ...r("b", 9), expertise: ["src/", "test/"] }], ["src/a", "test/b"]), "b", "expertise comes before load");
});

test("a check that has not appeared yet is waited for, a refused one is not", () => {
  const required = [{ name: "x", workflow: "y" }, { name: "z", workflow: "y" }]; const g = (...states) => gate({ sha: "a", event: "pull_request", gaps: [], checks: states.map((state, i) => ({ name: required[i].name, workflow: "y", state })) }, { head: "a", required });
  assert.deepEqual([g("passed").pending, g("passed", "pending").pending, g("failed", "pending").pending, g("passed", "skipped").pending, g("passed", "passed").pending], [true, true, false, false, false]);
});

test("the scope step takes exactly the proposed, valid write task", () => {
  const w = new World({ id: "scope" }, 0); const base = { state: "task_proposed", task: w.task, base_sha: w.base, ops: {}, rolling_back: null }; const facts = { task: w.task, issue_open: true, base_head: w.base, snapshot_digest: "x" };
  const why = (task, view = base) => check(view, "verify_scope", { ...facts, task }).reason; const rule = "task_is_a_valid_write_task";
  assert.equal(check(base, "verify_scope", facts).to, "scope_verified"); assert.equal(why({ ...w.task, title: "Another title" }), rule);
  const invalid = { ...w.task, goal: "" }; assert.equal(why(invalid, { ...base, task: invalid }), rule);
  const reading = { ...w.task, mode: "read-only", scope: { ...w.task.scope, write: [] } }; assert.equal(why(reading, { ...base, task: reading }), rule);
});

test("run goes on while there is something to do and ends where a person is needed", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e);
  assert.deepEqual(await e.run(k.wf), { status: "waiting", state: "review_requested" });
  assert.deepEqual(await e.run(k.wf, { idle: (v) => (v.state === "review_requested" ? w.review(v) : v.state === "ci_pending" && w.ci(v)) }), { status: "waiting", state: "decision_pending" });
  l.halt({ by: "x", reason: "x" }, w.clock.now()); assert.equal((await e.run(k.wf)).status, "stopped"); await assert.rejects(e.run(k.wf, { max: 0 }), { code: "workflow_does_not_settle" });
});
