// Guards that had no test of their own: an independent review removed each one, and no test failed.
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { copyFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { regressions } from "../../src/operations/evaluation/run.mjs";
import { adoptionSubject } from "../../src/operations/ledger.mjs";
import { LIMITS } from "../../src/operations/states.mjs";
import { setup } from "./kit.mjs";

const start = (t, script) => { const k = setup(t, script), l = k.ledger(), e = k.engine(l); k.start(e); return { k, l, e, w: k.world, v: () => l.view(k.wf), fence: () => l.view(k.wf).lease.fence }; };

test("a stop holds every transition except the one to a person", async (t) => {
  const { k, l, e, w, v, fence } = start(t); await k.until(e, "commit_prepared"); l.halt({ by: "x", reason: "x" }, w.clock.now());
  assert.throws(() => l.transition(k.wf, fence(), "start_tests", { head: v().head }, w.clock.now()), { code: "emergency_stop" });
  assert.equal((await e.step(k.wf)).status, "stopped"); assert.equal(v().state, "commit_prepared");
});

test("a workflow cannot announce more operations than its limit", async (t) => {
  const { k, l, e, w, v, fence } = start(t); await k.until(e, "branch_proposed"); const now = w.clock.now(), one = (i) => l.intend(k.wf, fence(), { key: `k${i}`, kind: "create_comment", args: {}, grant: "g" }, now);
  for (let i = Object.keys(v().ops).length; i < LIMITS.operations; i++) one(i);
  assert.throws(() => one("more"), { code: "operation_budget_exhausted" }); assert.equal(Object.keys(v().ops).length, 60);
});

test("a signature for one action does not carry another transition", async (t) => {
  const { k, l, e, w, v, fence } = start(t); await k.until(e, "decision_pending"); const envelope = w.approve("release", v().release_digest);
  for (const [event, action] of [["complete", "resume"], ["resume", "release"], ["close", "release"], ["accept_ci", "release"]]) assert.throws(() => l.transition(k.wf, fence(), event, {}, w.clock.now(), { signed: { envelope, action } }), { code: "approval_for_something_else" }, event);
});

test("a restored copy that somebody changed is never adopted", async (t) => {
  const { k, l, e, w } = start(t), file = path.join(k.at.dir, "operations.sqlite"), copy = path.join(k.root, "copy"); await k.until(e, "branch_proposed"); l.close(); copyFileSync(file, copy);
  const later = k.ledger(); w.clock.advance(3_600_000); await k.until(k.engine(later), "tests_running"); later.close();
  const db = new DatabaseSync(copy); db.exec("DROP TRIGGER events_no_update; UPDATE events SET at = at + 1 WHERE seq = 2"); db.close(); copyFileSync(copy, file);
  const back = k.ledger(); assert.equal(back.restored(), true); assert.throws(() => back.adopt(w.approve("task", adoptionSubject(back)), w.clock.now()), { code: "ledger_damaged" });
});

test("too many files and a file outside the scope stop before anything is pushed", async (t) => {
  for (const [files, reason] of [[(v) => Array.from({ length: v.task.budget.max_files + 1 }, (_, i) => i), "candidate_too_large"], [() => [0], "candidate_outside_scope"]]) {
    const { k, e, w, v } = start(t), plain = w.tools.prepare;
    w.tools.prepare = async (x) => { const [f] = await plain(x); return files(x).map((i) => ({ ...f, path: reason === "candidate_too_large" ? `${x.task.scope.write[0]}f${i}.mjs` : "elsewhere/x.mjs" })); };
    await k.until(e, "escalated"); assert.equal(v().reason, reason); assert.ok(!Object.values(v().ops).some((o) => o.kind === "push_commit"));
  }
});

test("a receipt for another task, base or patch verifies nothing", async (t) => {
  for (const change of [{ task_id: "task.other" }, { base_sha: "f".repeat(40) }, { subject: { kind: "patch", digest: "f".repeat(64) } }, { independent: false }]) {
    const { k, e, w, v } = start(t), plain = w.tools.verify; w.tools.verify = async (x) => ({ ...await plain(x), ...change }); await k.until(e, "escalated"); assert.equal(v().reason, "verification_not_valid", JSON.stringify(change));
  }
});

test("a base that moved during the last question stops the release", async (t) => {
  const { k, e, w, v } = start(t); await k.until(e, "decision_pending"); const { release_digest: d, base_branch: b } = v(); w.github.world.move(b, "e".repeat(40));
  assert.equal((await e.decide(k.wf, w.approve("release", d))).state, "escalated"); assert.equal(v().reason, "base_moved");
});

test("the step that stops a workflow returns the incident note", async (t) => {
  const { k, e, w, l } = start(t); w.github.world.addPull({ number: 77, title: "Other", paths: ["src/app/main.mjs"] }); let r;
  do r = await e.step(k.wf); while (r.status === "advanced" && r.state !== "escalated");
  assert.deepEqual([r.state, r.incident.symptoms, r.incident.root_cause.confidence], ["escalated", ["Stopped: competing_pull_request"], "unknown"]); assert.deepEqual(r.incident, e.incident(k.wf)); assert.equal(l.view(k.wf).state, "escalated");
});

test("an evaluation is compared only with the same workflows, and says what got worse", () => {
  const r = { schema: "dsi.operations-evaluation.v1", authority: "mock", workflows: 10, scenarios: 5, variants: 2, random: 0, latency_ms: { p50: 60, p95: 100 }, peak_rss_mb: 110, retries: 9, orphaned_effects: 0, duplicate_effects: 0, unauthorized_effects: 0, outcome_digest: "a" };
  assert.deepEqual(regressions(r, r), { comparable: true, because: [], worse: [] });
  assert.deepEqual(regressions({ ...r, latency_ms: { p50: 111, p95: 170 }, peak_rss_mb: 216, orphaned_effects: 1, outcome_digest: "b" }, r).worse, ["latency_p50", "peak_rss_mb", "orphaned_effects", "outcome_digest"]);
  assert.deepEqual(regressions(r, { ...r, workflows: 9 }), { comparable: false, because: ["workflows"], worse: [] });
  assert.equal(regressions(r, null).comparable, false); assert.deepEqual(regressions(r, { ...r, latency_ms: undefined }).worse, ["latency_p50", "latency_p95"]);
});

test("a rival that opens after the start stops the work, also when it does not say what it changes", async (t) => {
  for (const [state, rival] of [["ci_accepted", { paths: ["src/app/main.mjs"] }], ["decision_pending", { issue: "same" }], ["decision_pending", {}], ["decision_pending", { paths: [null] }], ["ci_accepted", { paths: ["src/app"] }], ["ci_accepted", { paths: ["src/"] }], ["ci_accepted", { paths: ["."] }]]) {
    const { k, e, w, v } = start(t); await k.until(e, state); const own = v().pull;
    w.github.world.addPull({ number: 900, title: "Other", ...rival, ...(rival.issue ? { issue: v().issue } : {}) });
    await e.step(k.wf); assert.deepEqual([v().state, v().reason], ["escalated", "competing_pull_request"], JSON.stringify(rival)); assert.notEqual(own, 900);
  }
  const { k, e, w, v } = start(t); await k.until(e, "ci_accepted"); w.github.world.addPull({ number: 901, title: "Unrelated", paths: ["docs/other.md"], issue: 1 }); await k.until(e, "decision_pending"); assert.equal(v().state, "decision_pending");
});

test("one person in another spelling is still the author", async (t) => {
  const { selectReviewers } = await import("../../src/operations/reviews.mjs"), { PRECONDITIONS } = await import("../../src/operations/states.mjs");
  const registry = [{ id: "r.1", person: "Ada ", role: "independent-code-reviewer", kind: "human", expertise: ["src/"], load: 0 }];
  assert.deepEqual(selectReviewers({ registry, author: { id: "a", person: "ada" }, paths: ["src/x"] }).reviewers, []);
  const pair = ["independent-code-reviewer", "security-reviewer"].map((role, i) => ({ id: `r.${i}`, person: ["Eve", "e\u200bve"][i], role, kind: "human", expertise: ["src/"], load: 0 }));
  assert.deepEqual([selectReviewers({ registry: pair, author: { id: "a", person: "ada" }, paths: ["src/x"] }).missing.length, PRECONDITIONS.reviewers_cover_roles({}, { reviewers: pair })], [1, false]);
  assert.equal(PRECONDITIONS.author_does_not_review({ author: { id: "a" }, author_person: "ada" }, { reviewers: registry }), false);
  const { k, e, w, v } = start(t); await k.until(e, "tests_running"); const plain = w.tools.verify, who = "verifier.second.account";
  w.tools.verify = async (x) => { const r = await plain(x); return { ...r, verifier: { ...r.verifier, id: who } }; };
  e.registry.push({ id: who, person: ` ${v().author_person.toUpperCase()}`, role: "independent-verifier", kind: "human", expertise: [], load: 0 });
  await e.step(k.wf); assert.deepEqual([v().state, v().reason], ["escalated", "verifier_is_the_author"]);
});

test("a registry that cannot tell who is behind an account is refused, and a later change does not count", (t) => {
  const k = setup(t), l = k.ledger(), list = [...k.world.registry], make = (registry) => () => k.engine(l, { registry }), one = { id: "new.one", person: "new", role: "test-simulation-engineer", kind: "tool", expertise: [], load: 0 };
  for (const bad of [null, undefined, "x", [null], [...list, { ...one, person: undefined }], [...list, { ...one, person: " " }], [...list, { ...one, id: "" }], [...list, { ...one, role: undefined }]]) assert.throws(make(bad), { code: "registry_not_valid" }, JSON.stringify(bad));
  assert.throws(make([...list, { ...one, id: "VERIFIER.VIC ", person: "wes" }]), { code: "registry_has_an_id_twice" });
  const e = make(list)(); list.push(one); assert.ok(!e.registry.some((r) => r.id === one.id));
});
