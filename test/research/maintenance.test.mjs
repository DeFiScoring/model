import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { digest } from "../../src/lib/canonical.mjs";
import { syntheticGraph } from "../../src/domain/protocols/graph-synthetic.mjs";
import { createImpactMap } from "../../src/knowledge/release/impact.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { openAccess } from "../../src/memory/access.mjs";
import { acceptedChange, draftFromAccepted } from "../../src/memory/accepted.mjs";
import { experienceSubject } from "../../src/memory/admission.mjs";
import { openJournal } from "../../src/memory/journal.mjs";
import { openMemory } from "../../src/memory/store.mjs";
import { priorExperience } from "../../src/planning/experience.mjs";
import * as command from "../../src/research/command.mjs";
import { checkScope, runMaintenance } from "../../src/research/maintenance.mjs";
import { syntheticRepo, tempDir } from "../support/repo.mjs";
import { samples } from "../support/samples.mjs";

const AT = "2026-01-19T00:00:00Z", LATER = "2026-01-20T00:00:00Z", NONE = exclusionList({ version: "none" }), REPO = "example/synthetic", D = (s) => digest(`synthetic ${s}`), TEST = { check_id: "check.limiter", argv: ["node", "--test", "test/limiter.test.mjs"] };
const source = (id, o = {}) => ({ id, record_id: null, protocol_id: "p", title: id, url: null, first_party: true, upstream_group: id, version: "1", digest: D(id), published_at: null, retrieved_at: "2026-01-02T00:00:00Z", last_verified_at: null, rights: { status: "cleared", expires_at: null }, facts: [], ...o });
const snapshot = (id, taken_at, sources) => ({ schema: "dsi.source-snapshot.v1", id, taken_at, sources });
function tree(dir) { return fs.existsSync(dir) ? fs.readdirSync(dir, { recursive: true, withFileTypes: true }).map((e) => { const f = path.join(e.parentPath, e.name); return [path.relative(dir, f), e.isFile() ? fs.readFileSync(f, "base64") : null]; }).sort(([a], [b]) => (a < b ? -1 : 1)) : null; }

function world(t) {
  const base = tempDir(t), home = path.join(base, "home"), files = path.join(base, "in"); fs.mkdirSync(files);
  const git = syntheticRepo(t), before = git.commit({ "src/limiter.mjs": "old" }, "start"), after = git.commit({ "src/limiter.mjs": "new", "test/limiter.test.mjs": "test" }, "fix"), put = (name, v) => { fs.writeFileSync(path.join(files, `${name}.json`), JSON.stringify(v)); return `${name}.json`; };
  const env = { DSI_HOME: home }, state = { sequence: 1, withdrawn: [] };
  const open = (o = {}) => openMemory({ simulated: true, attempts: path.join(home, "attempts"), verified: path.join(home, "verified"), watermarks: path.join(home, "watermarks"), impact: createImpactMap(), now: () => Date.parse("2026-01-02T00:00:00Z"), revocations: () => state, exclusion: NONE, ...o });
  const change = acceptedChange({ clone: git.dir, repo: REPO, before, after, branch: "main" });
  const receipt = (subject, outcome) => { const r = structuredClone(samples.receipt); return { ...r, subject, repo: REPO, base_sha: before, checks: [{ ...r.checks[0], id: TEST.check_id, argv: TEST.argv, outcome, exit_code: outcome === "passed" ? 0 : 1 }], counts: { passed: 0, failed: 0, skipped: 0, not_run: 0, [outcome]: 1 }, result: outcome, started_at: "2026-01-02T00:00:00Z", finished_at: "2026-01-02T00:01:00Z" }; };
  const receipts = [receipt({ kind: "task", digest: D("before") }, "failed"), receipt({ kind: "patch", digest: D("patch") }, "passed"), receipt({ kind: "replay", digest: D("fixture") }, "passed")];
  const draft = draftFromAccepted({ change, id: "exp.limiter", task_id: "task.limiter", failure: { test: "limiter resets", error: "AssertionError", message: "expected 3 but got 0", frames: [] }, receipts, sources: ["doc.incident"], at: "2026-01-10T00:00:00Z", exclusion: NONE, diagnosis: { stated_by: { id: "actor.model" }, cause: { id: "cause.clock", text: "The limiter reads the wall clock." }, applies_to: ["src/limiter.mjs"], contraindications: ["Not for block time."] }, verification: { test: TEST, environment: { runtime: "node 22" }, patch_digest: D("patch"), fixture_digest: D("fixture") } }).experience;
  const admit = (memory, x = draft) => memory.admit({ experience: x, receipts, at: "2026-01-10T00:00:00Z", decision: { ...structuredClone(samples.decision), subject: { kind: "evidence", digest: digest(experienceSubject(x, receipts)) }, decided_at: "2026-01-05T00:00:00Z", expires_at: "2027-01-01T00:00:00Z" } });
  const scope = (o = {}) => ({ schema: "dsi.maintenance-scope.v1", id: "scope.nightly", inputs: { before: put("before", snapshot("s1", "2026-01-05T00:00:00Z", [source("docs"), source("old")])), after: put("after", snapshot("s2", "2026-01-15T00:00:00Z", [source("docs", { version: "2", digest: D("docs 2"), retrieved_at: "2026-01-14T00:00:00Z" })])), reliability: put("reliability", { graph: syntheticGraph() }), withdrawn: put("withdrawn", { sequence: 1, withdrawn: ["s-swap"] }), exclusion: put("exclusion", { version: "none" }), plans: put("plans", [{ plan_id: "plan.one", memory_ids: ["exp.limiter"] }]) }, history: { clone: git.dir, repo: REPO, branch: "main" }, limits: { max_gaps: 200, max_input_bytes: 1_000_000 }, ...o });
  const run = async (s = scope(), { at = AT, dry = false, signal } = {}) => { let out = ""; const code = await command.run(["maintain", path.join(files, put("scope", s)), "--at", at, ...(dry ? ["--dry-run"] : [])], { env, signal, out: (x) => { out += x; }, err: () => {} }), r = JSON.parse(out); return { code, r, step: (n) => r.steps.find((x) => x.name === n) }; };
  return { home, git, after, state, open, admit, draft, scope, run, put };
}

test("a scope names every input, and an unknown, missing or unbounded one is refused", (t) => {
  const s = world(t).scope(); assert.equal(checkScope(s), s);
  for (const bad of [{ ...s, extra: 1 }, { ...s, inputs: { url: "x" } }, { ...s, inputs: { before: "a" } }, { ...s, limits: { max_gaps: 0, max_input_bytes: 1 } }, { ...s, limits: { max_gaps: 1 } }, { ...s, inputs: {}, history: null }, { ...s, history: { clone: "x" } }]) assert.throws(() => checkScope(bad), { code: "scope_malformed" });
});
test("a dry run reports the same work and leaves no trace on the disk", async (t) => {
  const w = world(t); w.admit(w.open()); w.git.commit({ "src/limiter.mjs": "old" }, `Revert\n\nThis reverts commit ${w.after}.`);
  const before = tree(w.home), dry = await w.run(undefined, { dry: true }); assert.deepEqual(tree(w.home), before); assert.equal(dry.r.mode, "dry_run"); assert.deepEqual(dry.step("history").reverted, ["exp.limiter"]);
  const real = await w.run(); assert.equal(real.code, 0); assert.deepEqual(real.step("history").reverted, ["exp.limiter"]); for (const n of ["sources", "reliability", "withdrawals"]) { assert.deepEqual(real.step(n).gaps, dry.step(n).gaps, n); assert.ok(real.step(n).queue.added > 0, n); }
  assert.deepEqual(real.step("plans").stale, [{ plan_id: "plan.one", status: "stale", reasons: [{ id: "exp.limiter", status: "reverted" }] }]);
  const empty = world(t); await empty.run(undefined, { dry: true }); assert.equal(tree(empty.home), null, "not even an empty store");
});
test("the same run is done once, and the next run adds only what is new and reads only new commits", async (t) => {
  const w = world(t); w.admit(w.open()); const first = await w.run(), saved = tree(w.home), again = await w.run(); assert.equal(again.r.repeated, true); assert.deepEqual({ ...again.r, repeated: false }, first.r); assert.deepEqual(tree(w.home), saved);
  const next = await w.run(undefined, { at: LATER }); for (const n of ["sources", "withdrawals"]) assert.equal(next.step(n).queue.added + next.step(n).queue.updated, 0, n); assert.equal(first.step("history").since, null); assert.equal(next.step("history").since, first.step("history").head);
  w.admit(w.open(), { ...structuredClone(w.draft), id: "exp.second", parents: [...w.draft.parents] }); assert.equal((await w.run(undefined, { at: "2026-01-21T00:00:00Z" })).step("history").since, null, "a new entry can rest on an old revert");
});
test("a stopped run goes on after its last finished step", async (t) => {
  const w = world(t), dir = path.join(w.home, "m"), journal = openJournal({ dir, watermark: path.join(w.home, "watermarks", "m.json") }), ran = [], stop = new AbortController();
  const steps = (cut) => [["one", () => { ran.push("one"); if (cut) stop.abort(); return { status: "done" }; }], ["two", () => { ran.push("two"); return { status: "done" }; }]], go = (cut, signal) => runMaintenance({ scope: w.scope(), input_digests: {}, steps: steps(cut), at: AT, journal, dir, signal });
  const first = await go(true, stop.signal); assert.equal(first.status, "interrupted"); assert.deepEqual(first.steps.map((s) => s.name), ["one"]); const second = await go(false); assert.equal(second.status, "complete"); assert.deepEqual(ran, ["one", "two"]); assert.equal(second.run, first.run);
  // The process ends after the work and before the note about it: the step runs again.
  let broken = true, n = 0; const dying = { ...journal, append: (e, g) => { if (broken && e.type === "step") throw new TypeError("killed"); return journal.append(e, g); } }, crash = () => runMaintenance({ scope: w.scope(), input_digests: {}, at: LATER, journal: dying, dir, steps: [["one", () => { n++; return { status: "done" }; }]] }); await assert.rejects(crash, TypeError); broken = false; assert.equal((await crash()).status, "complete"); assert.equal(n, 2);
  const stopped = new AbortController(); stopped.abort(); const c = await w.run(undefined, { signal: stopped.signal }); assert.notEqual(c.code, 0); assert.equal(c.r.status, "interrupted");
});
test("a step that fails is named, the others go on, and it is tried again", async (t) => {
  const w = world(t); w.admit(w.open()); const small = w.scope({ limits: { max_gaps: 5, max_input_bytes: 1_000_000 } }), r = await w.run(small); assert.notEqual(r.code, 0); assert.equal(r.r.status, "incomplete"); assert.deepEqual([r.step("sources").status, r.step("sources").code], ["failed", "too_many_gaps"]); assert.equal(r.step("history").status, "done"); assert.equal((await w.run(small)).r.repeated, false);
  const list = w.scope(); w.put("withdrawn", ["s-swap"]); assert.equal((await w.run(list, { at: LATER })).step("history").code, "revocation_state_missing");
  await assert.rejects(w.run(w.scope({ limits: { max_gaps: 5, max_input_bytes: 10 } })), { code: "input_too_large" }); await assert.rejects(w.run({ ...w.scope(), inputs: { plans: "none.json" } }), { code: "input_unreadable" });
});
test("nothing is admitted or released, and a receipt holds no text of a source", async (t) => {
  const w = world(t), s = w.scope(); fs.mkdirSync(path.join(w.home, "research", "objects"), { recursive: true }); s.inputs.release = w.put("release", { purpose: "engineering", audience: "programme" }); const r = await w.run(s); assert.equal(r.step("release").status, "done"); assert.deepEqual(r.step("release").propose_withdrawal, []); assert.equal(r.step("history").reason, "no_memory");
  for (const d of ["research/admissions", "research/releases", "verified", "authority"]) assert.equal(fs.existsSync(path.join(w.home, d)), false, d); assert.ok(!/Example Swap|Lend Pool/.test(JSON.stringify(r.r)));
});

const signed = (w) => w.open({ authenticate: (envelope) => envelope });
test("advice is current and authenticated, and history never shows the repair", (t) => {
  const w = world(t), q = { repo: REPO, as_of: AT, paths: ["src/limiter.mjs"] }; w.admit(signed(w)); const a = openAccess(signed(w)), x = a.advice(q); assert.deepEqual([x.status, x.advice.map((h) => h.id)], ["ok", ["exp.limiter"]]); assert.deepEqual(priorExperience(a, q).entries.map((e) => e.id), ["exp.limiter"]);
  assert.equal(a.advice({ ...q, paths: ["docs/x.md"] }).status, "none"); assert.deepEqual(a.advice({ ...q, environment: { runtime: "node 24" } }).not_advice.other_environment, ["exp.limiter"]); assert.deepEqual(Object.keys(a).sort(), ["advice", "checkPlan", "interface", "lookup"]);
  const plan = (id = "exp.limiter") => a.checkPlan({ plan_id: "plan.one", memory_ids: [id], as_of: AT }); assert.equal(plan().status, "current"); assert.deepEqual(plan("exp.none").reasons, [{ id: "exp.none", status: "unknown" }]);
  signed(w).revert({ id: "exp.limiter", reverted_by: "a".repeat(40), reason: "Reverted.", at: "2026-01-12T00:00:00Z" }); const y = a.advice(q); assert.equal(y.status, "none"); assert.deepEqual(y.not_advice.history.map((h) => [h.id, h.status, h.cause.id]), [["exp.limiter", "reverted", "cause.clock"]]); assert.ok(!JSON.stringify(y).includes("patch_digest")); assert.equal(plan().status, "stale");
});
test("a withdrawn incident report ends the advice and every plan on it, and an unsigned entry is none", (t) => {
  const w = world(t), q = { repo: REPO, as_of: AT }; w.admit(w.open()); const u = openAccess(w.open()); const plan = () => u.checkPlan({ plan_id: "p", memory_ids: ["exp.limiter"], as_of: AT }).reasons[0].status; assert.equal(plan(), "not_authenticated"); assert.deepEqual([u.advice(q).status, u.advice(q).not_advice.not_authenticated], ["none", ["exp.limiter"]]);
  Object.assign(w.state, { sequence: 2, withdrawn: ["doc.incident"] }); assert.equal(u.advice(q).not_advice.withheld, 1); assert.equal(plan(), "withdrawn"); Object.assign(w.state, { withdrawn: [] }); assert.equal(openAccess(w.open({ exclusion: exclusionList({ version: "x", ids: ["task.limiter"] }) })).checkPlan({ plan_id: "p", memory_ids: ["exp.limiter"], as_of: AT }).reasons[0].status, "withheld"); assert.throws(() => openAccess({}), { code: "bad_memory" });
});
test("a corrected scope, a commit that was unknown and a late entry make the history step read everything", async (t) => {
  const w = world(t); w.admit(w.open()); w.git.commit({ "src/limiter.mjs": "old" }, `Revert\n\nThis reverts commit ${w.after}.`); const s = w.scope(), wrong = { ...s, history: { ...s.history, repo: "example/synthetc" } };
  assert.deepEqual((await w.run(wrong)).step("history").reverted, []); const r = await w.run(s, { at: LATER }); assert.equal(r.step("history").since, null); assert.deepEqual(r.step("history").reverted, ["exp.limiter"]);
  const next = await w.run(s, { at: "2026-01-21T00:00:00Z" }); assert.notEqual(next.step("history").since, null); assert.deepEqual([next.step("history").reverted, next.step("history").all_reverted], [[], ["exp.limiter"]]);
  w.git.commit({ "x.md": "x" }, `Revert\n\nThis reverts commit ${"9".repeat(40)}.`); assert.equal((await w.run(s, { at: "2026-01-22T00:00:00Z" })).step("history").unresolved.length, 1); assert.equal((await w.run(s, { at: "2026-01-23T00:00:00Z" })).step("history").since, null, "an unknown commit is looked up again");
});
test("a malformed input fails its own step only, and a dry run opens no store", async (t) => {
  const w = world(t); w.admit(w.open()); w.git.commit({ "src/limiter.mjs": "old" }, `Revert\n\nThis reverts commit ${w.after}.`); const s = w.scope(); w.put("reliability", { records: 5 }); const r = await w.run(s); assert.equal(r.r.status, "incomplete"); assert.equal(r.step("reliability").status, "failed"); assert.deepEqual(r.step("history").reverted, ["exp.limiter"]);
  const e = world(t), x = e.scope(); fs.mkdirSync(path.join(e.home, "research"), { recursive: true }); x.inputs.release = e.put("release", { purpose: "engineering", audience: "programme" }); const before = tree(e.home), dry = await e.run(x, { dry: true }); assert.deepEqual(tree(e.home), before); assert.equal(dry.step("release").status, (await e.run(x)).step("release").status);
});
test("a dry run names the same dependents, and a correction of the reverted entry is none", async (t) => {
  const w = world(t); w.admit(w.open()); w.admit(w.open(), { ...structuredClone(w.draft), id: "exp.fix", parents: ["exp.limiter"], supersedes: "exp.limiter" }); w.git.commit({ "src/limiter.mjs": "old" }, `Revert\n\nThis reverts commit ${w.after}.`);
  const dry = (await w.run(undefined, { dry: true })).step("history"), real = (await w.run()).step("history"); assert.deepEqual([dry.reverted, dry.dependents], [real.reverted, real.dependents]);
});
test("the rollback example of the guide empties the queue, and a run with a new time fills it again", async (t) => {
  const w = world(t), first = await w.run(), queued = (r) => r.r.steps.reduce((n, s) => n + (s.queue?.added ?? 0), 0), n = queued(first); assert.ok(n > 0);
  fs.renameSync(path.join(w.home, "research/queue"), path.join(w.home, "research/queue.old")); fs.renameSync(path.join(w.home, "watermarks/research-queue.json"), path.join(w.home, "watermarks/research-queue.old.json"));
  assert.equal((await w.run()).r.repeated, true, "the old time gives only the stored receipt"); assert.equal(queued(await w.run(undefined, { at: LATER })), queued(await world(t).run(undefined, { at: LATER })), "as many as in a new store");
});
