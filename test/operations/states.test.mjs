import test from "node:test";
import assert from "node:assert/strict";
import { check, matrix, PRECONDITIONS, STATES, TRANSITIONS } from "../../src/operations/states.mjs";

const H = "a".repeat(40), P = "b".repeat(64);
const view = (state, extra = {}) => ({ state, base_sha: H, head: H, patch_digest: P, ops: {}, live: [], candidates: [], round: 0, reruns: 0, reopened: 0, release_digest: "r", escalated_from: "ci_pending", rolling_back: null, author: { id: "a" }, ...extra });
const approval = { verified: true, by_kind: "human", outcome: "allow" };
const verdict = { status: "approved", head: H, patch_digest: P };
const ci = { accepted: true, sha: H };

test("every requested state exists, and only listed pairs of state and event are allowed", () => {
  assert.equal(Object.keys(STATES).length, 22);
  for (const { state, event, allowed } of matrix()) {
    const r = check(view(state), event, {});
    if (!allowed) assert.deepEqual([r.ok, ["transition_not_allowed", "workflow_is_finished"].includes(r.reason)], [false, true], `${state} ${event}`);
    // Nothing is allowed without evidence.
    else assert.match(r.reason, /^evidence_missing_/, `${state} ${event}`);
  }
  assert.equal(check(view("ci_accepted"), "merge", {}).reason, "unknown_event");
  assert.equal(check(view("ci_accepted"), "deploy", {}).reason, "unknown_event");
});

test("a finished workflow never moves again", () => {
  for (const s of Object.keys(STATES).filter((x) => STATES[x] === "terminal")) for (const t of TRANSITIONS) assert.equal(check(view(s), t.event, { reason: "x" }).reason, "workflow_is_finished");
});

test("no route reaches completion without tests, review, CI, a release and a person", () => {
  const reach = (without) => {
    const seen = new Set(["task_proposed"]);
    for (let grew = true; grew;) { grew = false; for (const t of TRANSITIONS) if (t.event !== without && t.to !== "@escalated_from" && t.from.some((s) => seen.has(s)) && !seen.has(t.to)) { seen.add(t.to); grew = true; } }
    return seen;
  };
  assert.ok(reach(null).has("completed_simulation"));
  for (const gate of ["verify_scope", "verify_ownership", "ready_dependencies", "propose_branch", "start_tests", "pass_tests", "open_draft", "request_review", "accept_review", "accept_ci", "prepare_release", "await_decision", "complete"]) assert.ok(!reach(gate).has("completed_simulation"), gate);
  // Resuming returns to the state that was left, so it cannot skip a gate either.
  assert.deepEqual(TRANSITIONS.filter((t) => t.to === "@escalated_from").map((t) => t.event), ["resume"]);
});

test("completion needs all of its gates at that moment", () => {
  const facts = { approval, verdict, ci, release_digest: "r" };
  assert.deepEqual(check(view("decision_pending"), "complete", facts), { ok: true, to: "completed_simulation" });
  const bad = {
    person_allowed_it: [{ approval: { ...approval, by_kind: "model" } }, { approval: { ...approval, verified: false } }, { approval: { ...approval, outcome: "deny" } }, { approval: "yes" }],
    release_is_current: [{ release_digest: "other" }],
    review_approved: [{ verdict: { ...verdict, status: "pending" } }, { verdict: { ...verdict, patch_digest: "x" } }, { verdict: { ...verdict, head: "x" } }],
    ci_passed_on_head: [{ ci: { ...ci, sha: "x" } }, { ci: { ...ci, accepted: "true" } }],
  };
  for (const [reason, list] of Object.entries(bad)) for (const b of list) assert.equal(check(view("decision_pending"), "complete", { ...facts, ...b }).reason, reason);
  assert.equal(check(view("decision_pending", { ops: { k: { state: "unknown" } } }), "complete", facts).reason, "no_unknown_operation");
});

test("effects must be gone before a workflow is rolled back or aborted", () => {
  const live = [{ kind: "create_branch", target: "branch:x" }];
  assert.equal(check(view("escalated", { live }), "close", { approval, remote_left: 0 }).reason, "no_effect_left");
  assert.equal(check(view("escalated"), "close", { approval, remote_left: 1 }).reason, "no_effect_left");
  assert.equal(check(view("escalated"), "close", { approval, remote_left: 0 }).to, "aborted");
  assert.equal(check(view("escalated"), "abort", { reason: "x", remote_left: 0 }).reason, "transition_not_allowed");
  assert.equal(check(view("task_proposed"), "abort", { reason: "x", remote_left: 0 }).to, "aborted");
  const late = { ops: { k: { state: "absent", ambiguous: true, certain: false } } };
  for (const [state, event] of [["task_proposed", "abort"], ["escalated", "close"], ["escalated", "roll_back"]]) assert.equal(check(view(state, late), event, { reason: "x", approval, remote_left: 0, residue: [] }).reason, "outcomes_are_certain");
  const facts = { approval, remote_left: 0, residue: [] };
  assert.equal(check(view("escalated"), "roll_back", facts).to, "rolled_back");
  assert.equal(check(view("escalated"), "roll_back", { ...facts, remote_left: 1 }).reason, "no_effect_left");
  assert.equal(check(view("escalated", { live }), "roll_back", facts).reason, "no_effect_left");
  // Once a rollback has started, the workflow cannot go back to work or end as if nothing had happened.
  const started = view("escalated", { rolling_back: { approval } });
  assert.equal(check(started, "resume", { approval }).reason, "rollback_in_progress");
  assert.equal(check(started, "close", { approval, remote_left: 0 }).reason, "rollback_in_progress");
});

test("limits on rounds, reruns and renewed reviews hold", () => {
  const f = { operation: "o", head: H, patch_digest: "c".repeat(64), files: [{ path: "src/a" }], answers: [] };
  assert.equal(check(view("tests_failed", { round: 3 }), "revise", f).reason, "rounds_left");
  assert.equal(check(view("ci_failed", { reruns: 1, failure: "flaky" }), "rerun_ci", { operation: "o" }).reason, "reruns_left");
  assert.equal(check(view("ci_failed", { failure: "unit_test" }), "rerun_ci", { operation: "o" }).reason, "failure_can_be_rerun");
  assert.equal(check(view("ci_accepted", { reopened: 3 }), "reopen_review", { verdict: { status: "pending", head: H } }).reason, "reopenings_left");
});

test("malformed facts satisfy no precondition and never throw", () => {
  for (const [name, fn] of Object.entries(PRECONDITIONS)) for (const junk of [null, 1, "x", [], { operation: "__proto__" }]) {
    let ok = false;
    try { ok = fn(view("ci_pending", { live: [1], round: 9, reruns: 9, reopened: 9, ops: { a: { state: "pending", ambiguous: true } }, dependencies: [1], task: { scope: { write: ["src/"] } } }), junk) === true; } catch { /* denied by check() */ }
    assert.equal(ok, false, name);
  }
  for (const t of TRANSITIONS.filter((x) => x.preconditions.length)) { const r = check(view(t.from[0], { live: [1], round: 9, reruns: 9 }), t.event, Object.fromEntries(t.evidence.map((e) => [e, 7]))); assert.equal(r.ok, false, t.event); }
});
