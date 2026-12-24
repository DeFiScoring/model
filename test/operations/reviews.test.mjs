import test from "node:test";
import assert from "node:assert/strict";
import { buildRelease, releaseMatches } from "../../src/operations/release.mjs";
import { buildIncident, renderIncident } from "../../src/operations/incident.mjs";
import { judge, selectReviewers } from "../../src/operations/reviews.mjs";
import { setup } from "./kit.mjs";

const author = { id: "writer.wes", person: "wes" }; const paths = ["src/app/main.mjs"];

test("reviewers fit the change, are two different people and never the author", (t) => {
  const { world: w } = setup(t); const pick = (o = {}) => selectReviewers({ registry: w.registry, author, paths, ...o });
  // The author's second account has the lowest load and the widest expertise, and is still not chosen.
  assert.deepEqual(pick().reviewers.map((r) => r.id), ["reviewer.ada", "reviewer.cyn"]);
  assert.deepEqual(pick({ excluded: ["ada"] }).reviewers.map((r) => r.id), ["reviewer.ben", "reviewer.cyn"]);
  assert.deepEqual(pick({ keep: ["reviewer.ben"] }).reviewers.map((r) => r.id), ["reviewer.ben", "reviewer.cyn"]);
  assert.deepEqual(pick({ isRevoked: (id) => id === "reviewer.cyn" }).reviewers.map((r) => r.id), ["reviewer.ada", "reviewer.dov"]);
  assert.deepEqual(pick({ author: { id: "WRITER.WES", person: "wes" } }).reviewers.map((r) => r.id), ["reviewer.ada", "reviewer.cyn"]);
  // Nobody is better than somebody without the expertise.
  assert.deepEqual(pick({ paths: ["docs/x.md"] }), { reviewers: [], missing: ["independent-code-reviewer", "security-reviewer"] });
  // One person cannot fill both roles.
  const both = [{ id: "x.1", person: "x", role: "independent-code-reviewer", expertise: ["src/"] }, { id: "x.2", person: "x", role: "security-reviewer", expertise: ["src/"] }];
  assert.deepEqual(selectReviewers({ registry: both, author, paths }).missing, ["security-reviewer"]);
  assert.deepEqual(pick({ registry: [...w.registry].reverse() }), pick(), "the order of the registry does not matter");
});

test("the judgement follows the newest valid review of this patch", async (t) => {
  const k = setup(t, { reviews: [{ "independent-code-reviewer": "silent", "security-reviewer": "silent" }] }); const l = k.ledger(); const e = k.engine(l); k.start(e); const v = await k.until(e, "review_requested"); const { world: w } = k;
  const s = (by, extra = {}) => w.sign(by, { kind: "review", subject_kind: "patch", subject: v.patch_digest, ...extra });
  const look = (envelopes, threads = []) => judge({ view: v, envelopes, threads, authority: w.authority, epoch: 1, now: w.clock.now() });
  const [a, c] = [s("reviewer.ada"), s("reviewer.cyn")]; const MIN = 60_000;
  assert.equal(look([a, c]).status, "approved"); assert.equal(look([a]).status, "pending"); assert.equal(look([]).status, "pending");
  assert.equal(look([a, c], [{ id: "t", resolved: false }]).status, "pending");
  assert.equal(look([a, c, s("reviewer.ada", { outcome: "deny", reason: "changes_requested", back: 5 * MIN })]).status, "approved", "an older objection was replaced");
  assert.equal(look([s("reviewer.ada", { back: 5 * MIN }), c, s("reviewer.ada", { outcome: "deny", reason: "changes_requested" })]).status, "changes_requested");
  assert.equal(look([a, s("reviewer.ada", { outcome: "deny", reason: "changes_requested" }), c]).status, "changes_requested", "at the same moment the stricter one counts");
  assert.equal(look([a, c, s("reviewer.dov", { outcome: "deny", reason: "unsafe" })]).status, "rejected", "an objection counts although somebody else was assigned");
  assert.equal(look([a, s("reviewer.ben")]).status, "pending", "two code reviews are not a security review");
  assert.deepEqual(look([s("reviewer.wes2"), s("reviewer.ada", { key: "stranger.sam" }), s("reviewer.cyn", { epoch: 2 }), { junk: 1 }, null]).refused.map((r) => r.code).sort(), ["bad_signature", "from_an_earlier_epoch", "malformed", "malformed", "not_independent"]);
  // A new candidate makes every earlier review worthless.
  assert.equal(judge({ view: { ...v, patch_digest: "0".repeat(64) }, envelopes: [a, c], threads: [], authority: w.authority, epoch: 1, now: w.clock.now() }).status, "pending");
});

async function decided(t) {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e); const v = await k.until(e, "decision_pending");
  const verdict = judge({ view: v, envelopes: k.world.github.reviews(v.pull), threads: [], authority: k.world.authority, epoch: 1, now: k.world.clock.now() });
  const parts = { view: v, receipt: v.receipt, ci: { accepted: true, sha: v.head, checks: [], mixed: [] }, verdict, limitations: ["Simulated."], rollback: ["Delete the branch."] };
  return { k, l, v, parts };
}

test("a release candidate is bound to its parts and lists what is missing", async (t) => {
  const { v, parts } = await decided(t); const r = buildRelease(parts);
  assert.deepEqual([r.ready, r.blockers, r.simulation, r.qualified, r.authorizes, r.human_approval.required, r.human_approval.given], [true, [], true, false, "nothing", true, []]);
  assert.equal(r.revision.head, v.head); assert.equal(r.reviews.length, 2); assert.ok(r.observability.length > 0);
  assert.equal(releaseMatches(r, parts), true); assert.equal(releaseMatches({ ...r, ready: true, blockers: [], limitations: [] }, parts), false);
  const file = (path) => ({ ...v, files: [{ path, digest: "x" }] });
  const cases = {
    tests_not_proven: [{ receipt: null }, { receipt: { ...v.receipt, base_sha: "0".repeat(40) } }], ci_not_accepted: [{ ci: { ...parts.ci, accepted: false } }, { ci: { ...parts.ci, sha: "x" } }], review_not_approved: [{ verdict: { ...parts.verdict, status: "pending" } }, { verdict: { ...parts.verdict, head: "x" } }],
    review_role_missing: [{ verdict: { ...parts.verdict, accepted: parts.verdict.accepted.slice(1) } }], limitations_not_stated: [{ limitations: [] }], rollback_not_stated: [{ rollback: [] }], dependency_change_not_explained: [{ view: file("package-lock.json") }], migration_without_reversal: [{ view: file("db/migrations/1.sql") }, { view: file("db/migrations/1.sql"), migration_plan: { reversible: false, steps: ["x"] } }],
    shared_contract_without_compatibility_evidence: [{ view: file("contracts/a.json") }], nothing_changed: [{ view: { ...v, files: [] } }],
  };
  for (const [code, list] of Object.entries(cases)) for (const c of list) { const x = buildRelease({ ...parts, ...c }); assert.ok(x.blockers.includes(code) && !x.ready, code); }
  assert.ok(buildRelease({ ...parts, view: file("package.json"), dependency_notes: [{ path: "package.json", note: "why" }] }).ready);
  assert.ok(buildRelease({ ...parts, view: file("db/migrations/1.sql"), migration_plan: { reversible: true, steps: ["drop"] } }).ready);
  assert.match(buildRelease({ ...parts, ci: { ...parts.ci, mixed: ["Check"] } }).limitations.at(-1), /both outcomes/);
  assert.notEqual(buildRelease({ ...parts, candidate: 2, supersedes: r.release_digest }).release_digest, r.release_digest);
});

test("a replaced candidate leaves one draft release, and the new one names the old", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); const v = await k.until(e, "decision_pending");
  w.authority.revoke("reviewer.cyn"); await k.until(e, "review_requested"); const n = await k.until(e, "decision_pending");
  assert.deepEqual([n.release.version.candidate, n.release.version.supersedes], [2, v.release_digest]); assert.equal(w.github.releases().length, 1);
  assert.throws(() => e.decide(k.wf, w.approve("release", v.release_digest)), { code: "approval_for_something_else" }, "an approval of the old candidate does not carry over");
});

test("an incident report says what is known and lists the rest as open", async (t) => {
  const k = setup(t, { ci: [[{ Check: "dependency" }]] }); const l = k.ledger(); const e = k.engine(l); k.start(e); await k.until(e, "escalated"); const at = k.world.clock.now();
  const r = buildIncident(l, k.wf, { at, cause: { statement: "A | peer <b>conflict</b>\n# x", confidence: "high", evidence: ["d"] }, remediation: ["Pin the version."] });
  assert.equal(r.root_cause.confidence, "medium", "no high confidence without a reproduction that failed");
  assert.deepEqual(r.symptoms, ["CI failure of kind dependency", "Stopped: ci_dependency"]); assert.equal(r.timeline.length, l.events(k.wf).length); assert.equal(r.effects.still_in_place.length, 2);
  for (const x of ["Confirm the root cause", "Reproduce the failure in a disposable workspace", "Add a regression test that fails without the fix"]) assert.ok(r.corrective_actions.open.includes(x));
  const known = (reproduction) => buildIncident(l, k.wf, { at, cause: { statement: "x", confidence: "high", evidence: ["d"] }, reproduction }).root_cause.confidence;
  assert.deepEqual([known({ ran: true, runs: 3, failures: 3 }), known({ ran: true, runs: 3, failures: 1 }), known({ ran: false, runs: 3, failures: 3 }), known({ ran: true, runs: 0, failures: 0 })], ["high", "medium", "medium", "medium"]);
  assert.doesNotMatch(renderIncident(r), /<b>|\n# x/);
  assert.doesNotMatch(renderIncident({ ...r, remediation: ["![i](https://x.example/a) [l](www.x.example) @someone **b**"] }), /[^\\]\[[il]|:\/\/|@|[^\\]\*\*|www\./);
  assert.equal(buildIncident(l, k.wf, { at, cause: { statement: "x", confidence: "medium" } }).root_cause.confidence, "low", "no evidence"); assert.match(renderIncident(r), /## Timeline/);
  assert.deepEqual(buildIncident(l, k.wf, { at }), buildIncident(l, k.wf, { at }));
  const calm = setup(t); const cl = calm.ledger(); calm.start(calm.engine(cl)); assert.throws(() => buildIncident(cl, calm.wf, { at }), { code: "no_incident_recorded" });
});
