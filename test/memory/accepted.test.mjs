import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { digest } from "../../src/lib/canonical.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../src/knowledge/release/impact.mjs";
import { acceptedChange, draftFromAccepted } from "../../src/memory/accepted.mjs";
import { experienceSubject } from "../../src/memory/admission.mjs";
import { readReverts, revisionId, syncHistory } from "../../src/memory/history.mjs";
import { openMemory } from "../../src/memory/store.mjs";
import { syntheticRepo, tempDir } from "../support/repo.mjs";
import { samples } from "../support/samples.mjs";

const NONE = exclusionList({ version: "none" }), REPO = "example/synthetic", AT = "2026-01-10T00:00:00Z", LATER = "2026-01-20T00:00:00Z", TEST = { check_id: "check.limiter", argv: ["node", "--test", "test/limiter.test.mjs"] };
const FAILURE = { test: "limiter resets", error: "AssertionError", message: "expected 3 but got 0", frames: [] }, D = (s) => digest(`synthetic ${s}`);
function world(t) {
  const git = syntheticRepo(t), base = tempDir(t), before = git.commit({ "src/limiter.mjs": "old" }, "start"), after = git.commit({ "src/limiter.mjs": "new", "test/limiter.test.mjs": "test" }, "Fix the limiter because the clock was wrong");
  const state = { sequence: 1, withdrawn: [] }, memory = openMemory({ simulated: true, attempts: path.join(base, "a"), verified: path.join(base, "v"), watermarks: path.join(base, "m"), impact: createImpactMap(), now: () => Date.parse("2026-01-02T00:00:00Z"), revocations: () => state, exclusion: NONE });
  return { git, state, memory, before, after, change: () => acceptedChange({ clone: git.dir, repo: REPO, before, after, branch: "main" }), sync: (o = {}) => syncHistory(memory, { clone: git.dir, repo: REPO, branch: "main", at: LATER, ...o }) };
}
function receipt(change, subject, outcome, o = {}) {
  const r = structuredClone(samples.receipt); return { ...r, subject, repo: REPO, base_sha: change.pre_fix_sha, checks: [{ ...r.checks[0], id: TEST.check_id, argv: TEST.argv, outcome, exit_code: outcome === "passed" ? 0 : 1 }], counts: { passed: 0, failed: 0, skipped: 0, not_run: 0, [outcome]: 1 }, result: outcome, started_at: "2026-01-02T00:00:00Z", finished_at: "2026-01-02T00:01:00Z", ...o };
}
const receipts = (c) => [receipt(c, { kind: "task", digest: D("before") }, "failed"), receipt(c, { kind: "patch", digest: D("patch") }, "passed"), receipt(c, { kind: "replay", digest: D("fixture") }, "passed")];
const input = (change, o = {}) => ({ change, id: "exp.limiter", task_id: "task.limiter", failure: FAILURE, receipts: receipts(change), at: AT, exclusion: NONE, diagnosis: { stated_by: { id: "actor.model" }, cause: { id: "cause.clock", text: "The limiter reads the wall clock." }, applies_to: ["src/limiter.mjs"], contraindications: ["Not for block time."] }, verification: { test: TEST, environment: { runtime: "node 22" }, patch_digest: D("patch"), fixture_digest: D("fixture") }, ...o });
const admit = (memory, experience, rs, at = AT) => memory.admit({ experience, receipts: rs, at, decision: { ...structuredClone(samples.decision), subject: { kind: "evidence", digest: digest(experienceSubject(experience, rs)) }, decided_at: "2026-01-05T00:00:00Z", expires_at: "2027-01-01T00:00:00Z" } });
const status = (m, at = LATER) => Object.fromEntries(m.entries({ as_of: at }).map((e) => [e.id, e.status]));
const derived = (x, id, o = {}) => ({ ...structuredClone(x), id, parents: [x.id], ...o });

test("an accepted patch with a diagnosis and proof becomes a complete draft that a person still has to admit", (t) => {
  const { memory, change, after } = world(t), c = change(), r = draftFromAccepted(input(c, { sources: ["doc.incident"] })); assert.equal(r.status, "draft"); const x = r.experience;
  assert.deepEqual(x.parents, ["doc.incident", revisionId(REPO, after)].sort()); assert.equal(x.body.cause.id, "cause.clock"); assert.deepEqual(x.scope, ["src/limiter.mjs"]); assert.deepEqual(x.counterevidence, ["Not for block time."]); assert.equal(x.body.post_fix_sha, after);
  assert.deepEqual(status(memory), {}, "a draft is stored nowhere"); assert.equal(admit(memory, x, receipts(c)).status, "admitted"); assert.deepEqual(status(memory), { "exp.limiter": "current" });
});
test("a merge alone teaches nothing, and the message of the commit is never used", (t) => {
  const c = world(t).change(); assert.ok(!JSON.stringify(c).includes("clock")); assert.deepEqual(draftFromAccepted({ change: c, id: "exp.x", task_id: "task.x", at: AT, exclusion: NONE }), { status: "insufficient", missing: ["applicable_context", "contraindications", "failure_signature", "receipts", "regression_test", "root_cause", "verification"] });
  assert.throws(() => draftFromAccepted(input({ ...c, title: "Fix the clock" })), { code: "change_malformed" });
});
test("a missing contraindication, a test that is not in the source and receipts without proof are named", (t) => {
  const c = world(t).change(), i = input(c), missing = (o) => draftFromAccepted({ ...i, ...o }).missing; assert.deepEqual(missing({ diagnosis: { ...i.diagnosis, contraindications: [] } }), ["contraindications"]); assert.deepEqual(missing({ verification: { ...i.verification, test: { ...TEST, argv: ["node", "--test", "test/other.test.mjs"] } } }), ["regression_test_in_source"]);
  const [b, a, f] = receipts(c); assert.deepEqual(missing({ receipts: [a, a, f] }), ["not_reproduced"]); assert.deepEqual(missing({ receipts: [b, { ...a, independent: false }, f] }), ["not_independent"]); assert.deepEqual(missing({ receipts: [b, a] }), ["receipts"]);
  assert.throws(() => draftFromAccepted({ ...i, exclusion: exclusionList({ version: "x", ids: ["task.limiter"] }) }), { code: "evaluation_material" });
});
test("only a commit on the accepted branch counts", (t) => {
  const { git, before, after } = world(t); git.git("checkout", "-q", "-b", "side"); const side = git.commit({ "x.mjs": "x" }, "side"); assert.throws(() => acceptedChange({ clone: git.dir, repo: REPO, before, after: side, branch: "main" }), { code: "change_not_accepted" }); assert.throws(() => acceptedChange({ clone: git.dir, repo: REPO, before: after, after: before, branch: "main" }), { code: "change_malformed" });
});
test("a revert in Git ends the entry and what was built on it, once, and a second revert restores nothing", (t) => {
  const { git, memory, change, after, sync } = world(t), c = change(), x = draftFromAccepted(input(c)).experience; admit(memory, x, receipts(c)); admit(memory, derived(x, "exp.child"), receipts(c)); admit(memory, derived(x, "exp.grandchild", { parents: ["exp.child"] }), receipts(c));
  assert.deepEqual(sync().reverted, []); const by = git.commit({ "src/limiter.mjs": "old" }, `Revert "Fix"\n\nThis reverts commit ${after}.`); assert.deepEqual(readReverts({ clone: git.dir, branch: "main" }).reverts, [{ reverted: after, by }]);
  const r = sync(); assert.deepEqual([...r.reverted].sort(), ["exp.child", "exp.grandchild", "exp.limiter"]); assert.deepEqual(sync().reverted, []); git.commit({ "src/limiter.mjs": "new" }, `Reapply\n\nThis reverts commit ${by}.`); assert.deepEqual(sync().reverted, []); assert.equal(status(memory)["exp.limiter"], "reverted");
});
test("an entry built on a corrected one has to be proven again, and the correction itself stays", (t) => {
  const { git, memory, change, sync } = world(t), c = change(), x = draftFromAccepted(input(c)).experience, rs = receipts(c); admit(memory, x, rs); const other = (id, o, sha) => ({ ...derived(x, id, o), body: { ...x.body, post_fix_sha: sha.repeat(40) } });
  admit(memory, other("exp.child", {}, "b"), rs); admit(memory, other("exp.better", { supersedes: "exp.limiter" }, "c"), rs, "2026-01-15T00:00:00Z"); assert.deepEqual(status(memory), { "exp.better": "current", "exp.child": "parent_changed", "exp.limiter": "superseded" }); assert.equal(status(memory, "2026-01-12T00:00:00Z")["exp.child"], "current");
  const { hits, history } = memory.lookup({ kind: "repair", as_of: LATER }); assert.deepEqual(hits.map((h) => h.id), ["exp.better"]); assert.equal(history.find((h) => h.id === "exp.child").status, "parent_changed");
  git.commit({}, "nothing"); assert.deepEqual(sync().dependents, []);
});
test("a reverted parent is reported with its dependents, and two entries that name each other do not hang", (t) => {
  const { git, memory, change, after, sync } = world(t), c = change(), x = draftFromAccepted(input(c)).experience, rs = receipts(c), other = (id, parents, sha) => ({ ...derived(x, id, { parents }), body: { ...x.body, post_fix_sha: sha.repeat(40) } }); admit(memory, x, rs); admit(memory, other("exp.child", ["exp.limiter", "exp.loop"], "b"), rs); admit(memory, other("exp.loop", ["exp.child"], "c"), rs);
  assert.equal(status(memory)["exp.loop"], "current"); git.commit({}, `This reverts commit ${after.slice(0, 12)}.`); const r = sync(); assert.deepEqual(r.reverted, ["exp.limiter"]); assert.deepEqual(r.dependents, ["exp.child", "exp.loop"]);
});
test("a withdrawn incident record removes the lesson that rests on it", (t) => {
  const { state, memory, change } = world(t), c = change(), x = draftFromAccepted(input(c, { sources: ["doc.incident"] })).experience; admit(memory, x, receipts(c)); state.sequence = 2; state.withdrawn = ["doc.incident"]; assert.deepEqual(status(memory), { "exp.limiter": "withdrawn" }); assert.equal(memory.lookup({ as_of: LATER }).withheld, 1);
});
test("unclear reverts, removed tests and a rewritten branch are reported and not guessed", (t) => {
  const { git, memory, change, sync, after } = world(t), c = change(); admit(memory, draftFromAccepted(input(c)).experience, receipts(c)); git.commit({ "test/limiter.test.mjs": null }, "Reverts example/synthetic#12"); git.commit({}, `This reverts commit ${"d".repeat(40)}.`); git.commit({}, `Quote: "This reverts commit ${after}."`);
  const r = sync(); assert.deepEqual(r.reverted, []); assert.deepEqual(r.unresolved.map((u) => u.reason).sort(), ["only_a_pull_request_number", "unknown_commit"]); assert.deepEqual(r.check, [{ id: "exp.limiter", reason: "regression_test_removed" }]);
  const last = r.head; assert.deepEqual(readReverts({ clone: git.dir, branch: "main", since: last }).unresolved, []); git.git("reset", "-q", "--hard", after); assert.throws(() => sync({ since: last }), { code: "history_rewritten" });
});
test("a revert of one commit of the change, or of the merge that brought it in, ends the entry", (t) => {
  const a = world(t), mid = a.git.commit({ "src/limiter.mjs": "newer" }, "second"), c = acceptedChange({ clone: a.git.dir, repo: REPO, before: a.before, after: mid, branch: "main" }); admit(a.memory, draftFromAccepted(input(c)).experience, receipts(c)); a.git.commit({}, `This reverts commit ${a.after}.`); assert.deepEqual(a.sync().reverted, ["exp.limiter"]);
  const b = world(t), { git } = b; git.git("checkout", "-q", "-b", "pr"); const head = git.commit({ "src/limiter.mjs": "pr" }, "pr"); git.git("checkout", "-q", "main"); git.commit({ "other.mjs": "x" }, "other"); git.git("merge", "-q", "--no-ff", "-m", "merge", "pr"); const merge = git.git("rev-parse", "HEAD"), d = acceptedChange({ clone: git.dir, repo: REPO, before: b.after, after: head, branch: "main" });
  admit(b.memory, draftFromAccepted(input(d)).experience, receipts(d)); git.commit({}, `Revert\n\nThis reverts commit ${merge}, reversing\nchanges made to ${b.after}.`); assert.deepEqual(b.sync().reverted, ["exp.limiter"]); assert.throws(() => acceptedChange({ clone: git.dir, repo: REPO, before: b.after, after: head, branch: "main" }), { code: "change_reverted" });
});
test("a reapplied change can be proven again from the commit that reapplied it", (t) => {
  const { git, before, after } = world(t), by = git.commit({}, `This reverts commit ${after}.`), again = git.commit({}, `This reverts commit ${by}.`); assert.throws(() => acceptedChange({ clone: git.dir, repo: REPO, before, after, branch: "main" }), { code: "change_reverted" }); assert.equal(acceptedChange({ clone: git.dir, repo: REPO, before: by, after: again, branch: "main" }).post_fix_sha, again); assert.equal(acceptedChange({ clone: git.dir, repo: REPO, before, after: again, branch: "main" }).post_fix_sha, again);
});
test("lists of commits, upper case and a revert without an ID are read or reported", (t) => {
  const { git, before, after } = world(t); git.commit({}, `This reverts commits ${before} and ${after.toUpperCase()}.`); git.commit({}, "Reverts #12"); git.commit({}, "This reverts commit from yesterday."); const r = readReverts({ clone: git.dir, branch: "main" }); assert.deepEqual(r.reverts.map((x) => x.reverted), [before, after]); assert.deepEqual(r.unresolved.map((x) => x.reason), ["no_commit_id", "only_a_pull_request_number"]);
});
test("many shared parents stay fast", (t) => {
  const { memory, change } = world(t), c = change(), x = draftFromAccepted(input(c)).experience, rs = receipts(c); let last = [];
  for (let l = 0; l < 14; l++) { const now = []; for (let i = 0; i < 3; i++) { const id = `exp.l${l}n${i}`; admit(memory, { ...structuredClone(x), id, parents: last }, rs); now.push(id); } last = now; }
  const s = performance.now(); assert.equal(Object.values(status(memory)).filter((v) => v === "current").length, 42); assert.ok(performance.now() - s < 2000);
});
