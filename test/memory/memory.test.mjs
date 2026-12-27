import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { digest } from "../../src/lib/canonical.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../src/knowledge/release/impact.mjs";
import { experienceSubject } from "../../src/memory/admission.mjs";
import { fingerprint, normalizeMessage } from "../../src/memory/fingerprint.mjs";
import { buildFixture, minimize } from "../../src/memory/fixture.mjs";
import { replayTasks } from "../../src/memory/replay.mjs";
import { openMemory, revocationsOf } from "../../src/memory/store.mjs";
import { killedWriter } from "../intake/support/killed-writer.mjs";
import { samples } from "../support/samples.mjs";
import { tempDir } from "../support/repo.mjs";
import { admitAll, channel } from "../knowledge/support/release.mjs";

const hex = (c, n = 64) => digest(c).slice(0, n), REPO = "example/synthetic", ENV = { runtime: "node 22" };
const FP = fingerprint({ test: "limiter resets", error: "AssertionError", message: "expected 3 but got 0 after 120ms", frames: [{ file: "/w/src/limiter.mjs", name: "reset" }] }).id;
const TEST = { check_id: "check.limiter", argv: ["node", "--test", "test/limiter.test.mjs"] };
const code = (fn) => { try { fn(); return null; } catch (e) { return e.code; } };

const attempt = (id = "attempt.timeout", o = {}) => ({ schema: "dsi.attempt.v1", id, task_id: "task.limiter", fingerprint: FP, hypothesis: "The timeout is too short.", outcome: "failed", why: "The test still failed with a longer timeout.", repo: REPO, pre_fix_sha: hex("pre", 40), patch_digest: null, receipt_digest: null, environment: ENV, produced_by: { id: "actor.model", role: "typescript-cloudflare-engineer", kind: "model" }, recorded_at: "2026-01-02T00:00:00Z", parents: [], ...o });
const repair = (id = "exp.clock", o = {}, body = {}) => ({ schema: "dsi.experience.v1", id, kind: "repair", task_id: "task.limiter", repo: REPO, proposed_by: { id: "actor.model" }, scope: ["src/limiter.mjs"], counterevidence: ["Not relevant when the limiter uses block time."], valid_from: "2026-01-03T00:00:00Z", review_expires_at: "2027-01-01T00:00:00Z", supersedes: null, parents: ["doc.input"], ...o,
  body: { fingerprint: FP, cause: { id: "cause.wall-clock", text: "The limiter reads the wall clock." }, failed_attempts: [], pre_fix_sha: hex(`pre ${id}`, 40), post_fix_sha: hex(`post ${id}`, 40), patch_digest: hex(`patch ${id}`), test: TEST, environment: ENV, fixture_digest: hex(`fixture ${id}`), ...body } });
function receipt(x, subject, outcome, o = {}) {
  const r = structuredClone(samples.receipt);
  return { ...r, subject, repo: x.repo, base_sha: x.body.pre_fix_sha, checks: [{ ...r.checks[0], id: TEST.check_id, argv: TEST.argv, outcome, exit_code: outcome === "passed" ? 0 : 1 }], counts: { passed: 0, failed: 0, skipped: 0, not_run: 0, [outcome]: 1 }, result: outcome === "passed" ? "passed" : "failed", ...o };
}
const receiptsFor = (x) => [receipt(x, { kind: "task", digest: hex("before") }, "failed"), receipt(x, { kind: "patch", digest: x.body.patch_digest }, "passed"), receipt(x, { kind: "replay", digest: x.body.fixture_digest }, "passed")];
function submission(x, { at = "2026-01-10T00:00:00Z", receipts = x.kind === "repair" ? receiptsFor(x) : [], decision = {} } = {}) {
  return { experience: x, receipts, at, decision: { ...structuredClone(samples.decision), subject: { kind: "evidence", digest: digest(experienceSubject(x, receipts)) }, decided_at: "2026-01-05T00:00:00Z", expires_at: "2027-01-01T00:00:00Z", ...decision } };
}
function setup(t, { base = tempDir(t), state = { sequence: 1, withdrawn: [] }, impact = createImpactMap(), ...o } = {}) {
  const open = (p = {}) => openMemory({ simulated: true, attempts: path.join(base, "attempts"), verified: path.join(base, "verified"), watermarks: path.join(base, "marks"), impact, revocations: () => state, exclusion: exclusionList({ version: "none" }), now: () => Date.parse("2026-01-02T00:00:00Z"), ...o, ...p });
  return { base, state, impact, open, m: open() };
}
const ask = (m, o = {}) => m.lookup({ fingerprint: FP, as_of: "2026-02-01T00:00:00Z", ...o });

test("a reproduced and approved repair is found with its evidence", (t) => {
  const { m } = setup(t); m.recordAttempt(attempt());
  assert.equal(m.admit(submission(repair("exp.clock", {}, { failed_attempts: ["attempt.timeout"] }))).status, "admitted");
  const { hits: [h], ambiguous } = ask(m, { environment: ENV });
  assert.equal(h.body.cause.id, "cause.wall-clock"); assert.equal(h.receipt_digests.length, 3); assert.deepEqual([h.trust, h.status, h.environment_matches, ambiguous], ["simulated", "current", true, false]); assert.ok(h.counterevidence.length);
  assert.equal(m.admit(submission(repair("exp.clock", {}, { failed_attempts: ["attempt.timeout"] }))).status, "duplicate"); assert.equal(code(() => m.admit(submission(repair("exp.clock")))), "experience_changed");
});
test("a model conclusion stays an unverified attempt and never appears as experience", (t) => {
  const { m } = setup(t); assert.deepEqual(m.recordAttempt(attempt("attempt.ok", { outcome: "unverified", why: "The model says that this works." })), { status: "recorded", trust: "unverified" });
  assert.deepEqual(ask(m).hits, []); assert.deepEqual(m.attempts({ fingerprint: FP, as_of: "2026-02-01T00:00:00Z" }).map((a) => a.trust), ["unverified"]);
  assert.equal(code(() => m.recordAttempt(attempt("attempt.x", { outcome: "verified" }))), "memory_malformed"); assert.equal(code(() => m.recordAttempt(attempt("attempt.ok"))), "attempt_changed");
  assert.equal(code(() => m.admit(submission(repair(), { decision: { decided_by: { id: "actor.judge", role: "security-reviewer", kind: "model" } } }))), "not_admitted");
});
test("a repair needs a failing test before, independent passes after, and a different approver", (t) => {
  const { m } = setup(t), x = repair(), good = receiptsFor(x), go = (i, o, decision) => { const receipts = structuredClone(good); if (i !== null) receipts[i] = { ...receipts[i], ...o }; return code(() => m.admit(submission(x, { receipts, decision }))); };
  const passed = receipt(x, good[0].subject, "passed"), failed = receipt(x, good[1].subject, "failed"), actor = (id, kind) => ({ id, role: "test-simulation-engineer", kind });
  assert.equal(go(0, passed), "not_reproduced"); assert.equal(go(1, failed), "not_reproduced"); assert.equal(go(1, { subject: { kind: "patch", digest: hex("other") } }), "not_reproduced"); assert.equal(go(2, { subject: { kind: "replay", digest: hex("other") } }), "not_reproduced");
  assert.equal(go(1, { base_sha: hex("elsewhere", 40) }), "not_reproduced"); assert.equal(go(1, { finished_at: "2026-01-11T00:00:00Z" }), "not_reproduced"); assert.equal(go(1, { independent: false }), "not_independent"); assert.equal(go(1, { verifier: actor("actor.other", "model") }), "not_independent"); assert.equal(go(1, { verifier: actor("actor.model", "tool"), author: actor("actor.a", "tool") }), "not_independent");
  assert.equal(go(null, null, { decided_by: { id: "actor.writer", role: "human-owner", kind: "human" } }), "self_review"); assert.equal(code(() => m.admit(submission(x, { receipts: good.slice(0, 2) }))), "not_reproduced"); assert.equal(go(null), null);
});
test("one symptom with two causes returns both and says that it is ambiguous", (t) => {
  const { m } = setup(t); m.admit(submission(repair())); m.admit(submission(repair("exp.shared-state", {}, { cause: { id: "cause.shared-state", text: "Two tests share one limiter." } })));
  const r = ask(m); assert.equal(r.ambiguous, true); assert.deepEqual(r.hits.map((h) => h.body.cause.id), ["cause.wall-clock", "cause.shared-state"]);
});
test("superseded and reverted repairs become history from that date on", (t) => {
  const { m } = setup(t); m.admit(submission(repair())); m.admit(submission(repair("exp.clock-2", { supersedes: "exp.clock" }), { at: "2026-01-20T00:00:00Z" }));
  const r = ask(m); assert.deepEqual([r.hits.map((h) => h.id), r.history.map((h) => [h.id, h.status])], [["exp.clock-2"], [["exp.clock", "superseded"]]]); assert.deepEqual(ask(m, { as_of: "2026-01-15T00:00:00Z" }).hits.map((h) => h.id), ["exp.clock"]);
  m.revert({ id: "exp.clock-2", reverted_by: hex("revert", 40), reason: "It broke the daily reset.", at: "2026-01-25T00:00:00Z" });
  const after = ask(m); assert.deepEqual(after.hits, []); assert.equal(after.history.find((h) => h.id === "exp.clock-2").reverted.reason, "It broke the daily reset."); assert.equal(ask(m, { as_of: "2026-01-22T00:00:00Z" }).hits.length, 1);
  assert.equal(ask(m, { as_of: "2027-02-01T00:00:00Z" }).hits.length, 0);
});
test("a replay of a past task sees neither later entries nor the entry that solved it", (t) => {
  const { m } = setup(t), x = repair("exp.answer", { task_id: "task.past" }); m.admit(submission(x)); m.admit(submission(repair("exp.later", { task_id: "task.other" }), { at: "2026-03-01T00:00:00Z" }));
  const early = ask(m, { as_of: "2026-01-09T00:00:00Z" }); assert.deepEqual([early.hits, early.history, early.withheld], [[], [], 0]); assert.ok(!JSON.stringify(ask(m)).includes("exp.later"));
  assert.deepEqual(ask(m, { replay: { task_id: "task.past", base_sha: hex("z", 40) } }).hits, []); assert.deepEqual(ask(m, { replay: { task_id: "task.renamed", base_sha: x.body.pre_fix_sha } }).hits, []);
});
test("revoking an input removes the memories derived from it and marks pending plans stale", (t) => {
  const { m, impact, state } = setup(t); m.recordAttempt(attempt()); m.admit(submission(repair("exp.clock", {}, { failed_attempts: ["attempt.timeout"] }))); m.admit(submission(repair("exp.free", { parents: [] })));
  const [h] = ask(m).hits; impact.register({ id: "plan.next", kind: "plan", parents: [h.node] }); impact.register({ id: "plan.free", kind: "plan", parents: ["memory:exp.free"] });
  Object.assign(state, { sequence: 2, withdrawn: ["doc.input"] });
  assert.deepEqual(m.refresh(), { purge: [], invalidate: ["memory:exp.clock"], stale: ["plan.next"] }); const r = ask(m); assert.deepEqual([r.hits.map((x) => x.id), r.withheld], [["exp.free"], 1]); assert.ok(impact.isLive("plan.free"));
  assert.equal(code(() => m.admit(submission(repair("exp.new")))), "input_withdrawn");
  assert.deepEqual(m.withdraw({ input: r.hits[0].receipt_digests[0], reason: "The runner was misconfigured.", at: "2026-01-30T00:00:00Z" }).stale, ["plan.free"]); assert.deepEqual(ask(m).hits, []);
});
test("a whole entry can be withdrawn", (t) => {
  const { m, impact } = setup(t); m.admit(submission(repair())); impact.register({ id: "plan.a", kind: "plan", parents: ["memory:exp.clock"] });
  assert.deepEqual(m.withdraw({ input: "memory:exp.clock", reason: "Wrong.", at: "2026-01-30T00:00:00Z" }).stale, ["plan.a"]); assert.deepEqual(ask(m).hits, []);
});
test("a restored backup does not bring back what was withdrawn or revoked", (t) => {
  const { m, base, open, state } = setup(t); m.admit(submission(repair())); fs.cpSync(path.join(base, "verified"), path.join(base, "backup"), { recursive: true });
  const restore = () => { fs.rmSync(path.join(base, "verified"), { recursive: true }); fs.cpSync(path.join(base, "backup"), path.join(base, "verified"), { recursive: true }); return open({ impact: createImpactMap() }); };
  Object.assign(state, { sequence: 5, withdrawn: ["doc.input"] }); assert.equal(ask(restore()).hits.length, 0, "a release revocation applies to old data");
  const n = open(); n.withdraw({ input: "exp.other", reason: "x", at: "2026-01-30T00:00:00Z" }); assert.equal(code(() => ask(restore())), "journal_behind_watermark");
  fs.rmSync(path.join(base, "marks"), { recursive: true }); assert.equal(code(() => ask(open())), "watermark_missing");
});
test("an older or missing revocation state returns nothing", (t) => {
  const { m, open, state } = setup(t, { state: { sequence: 4, withdrawn: [] } }); m.admit(submission(repair())); state.sequence = 3; assert.equal(code(() => ask(m)), "stale_revocation_state"); assert.equal(code(() => ask(open({ revocations: null }))), "revocation_state_missing");
});
test("a revoked release record reaches the memory built on it", (t) => {
  const ch = channel(t), { store, records } = ch.ready([{ path: "a.md", data: "Synthetic input." }]), { m } = setup(t, { revocations: revocationsOf(store) }); m.admit(submission(repair("exp.clock", { parents: [records[0].record_id] }))); assert.equal(ask(m).hits.length, 1);
  ch.time += 3_600_000; store.applyNotice(ch.notice({ records: [{ record_id: records[0].record_id, reason_code: "incorrect" }] })); assert.equal(ask(m).hits.length, 0);
});
test("a changed, reordered or forked journal is refused; a torn last line is ignored", (t) => {
  const { m, base } = setup(t); m.admit(submission(repair())); m.admit(submission(repair("exp.b"))); const f = path.join(base, "verified", "journal.jsonl"), good = fs.readFileSync(f, "utf8");
  fs.writeFileSync(f, good.replace("wall clock", "wall-clock")); assert.equal(code(() => ask(m)), "journal_corrupt"); fs.writeFileSync(f, good.split("\n").slice(0, 2).reverse().join("\n") + "\n"); assert.equal(code(() => ask(m)), "journal_corrupt");
  fs.writeFileSync(f, `${good}{"seq":2,"ev`); assert.equal(ask(m).hits.length, 2); m.admit(submission(repair("exp.c"))); assert.equal(ask(m).hits.length, 3);
});
test("an interrupted write is repeated without a second entry", (t) => {
  let stop = false; const { m } = setup(t, { faults: () => { if (stop) throw new Error("crash"); } }); stop = true; assert.throws(() => m.admit(submission(repair())), /crash/); stop = false;
  assert.equal(m.admit(submission(repair())).status, "duplicate"); assert.equal(ask(m).hits.length, 1);
});
test("blind prompts, answers, reviewer secrets and credentials are refused as a whole", (t) => {
  const { m, base, open } = setup(t);
  for (const k of ["blind_prompt", "expected_answer", "reviewer_notes", "transcript"]) assert.equal(code(() => m.recordAttempt(attempt("attempt.a", { environment: { [k]: "CANARY" } }))), "evaluation_material");
  assert.equal(code(() => m.recordAttempt(attempt("attempt.a", { why: `key ${"AKIA"}${"A".repeat(16)}` }))), "secret_like_value");
  const held = open({ exclusion: exclusionList({ version: "1", ids: ["task.limiter"] }) }); assert.equal(code(() => held.recordAttempt(attempt())), "evaluation_material"); assert.equal(code(() => held.admit(submission(repair()))), "evaluation_material"); assert.equal(code(() => open({ exclusion: null }).recordAttempt(attempt())), "evaluation_material");
  assert.ok(!fs.existsSync(path.join(base, "attempts", "journal.jsonl")));
});
test("decisions and review findings need a citation and a human approval", (t) => {
  const { m } = setup(t), entry = (kind, body) => ({ ...repair(`exp.${kind.replace("_", "-")}`), kind, body }), d = entry("decision", { statement: "Digests use code-unit order.", rationale: "Locale order differs between machines.", rejected_options: [{ option: "localeCompare", reason: "It gave two digests." }], citations: [samples.citation] });
  m.admit(submission(d)); m.admit(submission(entry("review_finding", { statement: "The lock had no owner check.", subject_digest: hex("s"), severity: "medium", resolution: "fixed", citations: [samples.citation] })));
  assert.deepEqual(m.lookup({ kind: "decision", as_of: "2026-02-01T00:00:00Z" }).hits.map((h) => h.body.rejected_options[0].option), ["localeCompare"]); assert.equal(code(() => m.admit(submission({ ...d, id: "exp.none", body: { ...d.body, citations: [] } }))), "memory_malformed");
});
test("the two stores must be separate directories", (t) => { const { open, base } = setup(t); assert.equal(code(() => open({ attempts: path.join(base, "verified") })), "stores_must_be_separate"); });
test("a fingerprint ignores paths, times and numbers and keeps the test and the error", () => {
  const f = (o) => fingerprint({ test: "t", error: "E", message: "timeout after 31ms at /home/a/x.mjs:12:3 (0xabc)", ...o }).id; assert.equal(f({}), f({ message: "timeout after 9ms at /tmp/b/x.mjs:99:1 (0xdef)" })); assert.notEqual(f({}), f({ test: "u" })); assert.notEqual(f({}), f({ message: "refused at /home/a/x.mjs:12:3" }));
  assert.equal(normalizeMessage("at 2026-01-01T00:00:00Z commit 0123456789abcdef0123"), "at <time> commit <hash>");
});
test("a fixture is minimal, repeatable and paired with a negative example", async () => {
  const fails = async (p) => p.includes("b") && p.includes("g"), parts = [..."abcdefgh"], o = { parts, fails, negative: ["b"], scope: ["both present"] }, f = await buildFixture(o); assert.deepEqual(f.positive, ["b", "g"]);
  await assert.rejects(buildFixture({ ...o, negative: ["b", "g", "x"] }), { code: "negative_example_fails_too" }); await assert.rejects(buildFixture({ ...o, negative: [] }), { code: "fixture_needs_negative_example_and_scope" }); await assert.rejects(minimize(["a"], fails), { code: "failure_not_reproduced" });
  let n = 0; await assert.rejects(buildFixture({ ...o, parts: ["b"], fails: async () => n++ === 0 }), { code: "failure_is_flaky" });
});
test("a replay measures the effect of memory and is invalid when an answer is visible", async (t) => {
  const { m } = setup(t), first = repair("exp.first", { task_id: "task.first" }); m.admit(submission(first));
  const task = (id, o) => ({ id, task_id: `task.${id}`, fingerprint: FP, as_of: "2026-02-01T00:00:00Z", repo: REPO, base_sha: hex(id, 40), true_cause: "cause.wall-clock", answer: { patch_digest: hex(`p${id}`), post_fix_sha: hex(`q${id}`, 40) }, ...o });
  const early = task("early", { as_of: "2026-01-04T00:00:00Z" }), own = task("first", { answer: { patch_digest: first.body.patch_digest, post_fix_sha: first.body.post_fix_sha } }), r = await replayTasks({ memory: m, tasks: [task("again"), early, own, task("misled", { true_cause: "cause.other" })] });
  assert.deepEqual([r.valid, r.leaks, r.better, r.worse], [true, 0, 1, 1]); assert.deepEqual(r.rows.map((x) => x.after), ["right", "none", "none", "wrong"]);
  assert.equal((await replayTasks({ memory: m, tasks: [task("leak", { answer: { patch_digest: first.body.patch_digest, post_fix_sha: hex("n", 40) } })] })).valid, false);
});

// Cases from the independent review of this module.
const LATER = "2026-01-30T00:00:00Z", tries = (m, as_of = "2026-02-01T00:00:00Z") => m.attempts({ fingerprint: FP, as_of }).map((a) => a.id);
test("a revoked ancestor stays revoked after the next release and a restart", (t) => {
  const ch = channel(t), store = ch.open(), records = admitAll(ch.intake, [{ path: "a.md", data: "Parent." }, { path: "b.md", data: "Child." }, { path: "c.md", data: "Other." }]), of = (s) => records.find((r) => r.data.text === s); of("Child.").depends_on = [of("Parent.").record_id];
  store.applyNotice(ch.notice()); store.activate(ch.release(records)); const s = setup(t, { revocations: revocationsOf(store) }); s.m.admit(submission(repair("exp.clock", { parents: [of("Child.").record_id] })));
  ch.time += 3_600_000; store.applyNotice(ch.notice({ records: [{ record_id: of("Parent.").record_id, reason_code: "incorrect" }] })); store.activate(ch.release([of("Other.")])); assert.equal(ask(s.open({ impact: createImpactMap() })).hits.length, 0);
});
test("withdrawing by a plain ID works, and an unused input is reported", (t) => {
  const { m, impact } = setup(t); m.recordAttempt(attempt()); m.admit(submission(repair())); const w = (input) => m.withdraw({ input, reason: "Wrong.", at: LATER });
  assert.equal(w("doc.nobody").known, false); assert.deepEqual(w("exp.clock").known, true); assert.equal(ask(m).hits.length, 0); assert.deepEqual(tries(m), ["attempt.timeout"]); assert.equal(w("attempt.timeout").known, true); assert.deepEqual(tries(m), []); assert.ok(impact.withdrawn().includes("memory:exp.clock"));
});
test("revoking the source of an attempt reaches the attempt, the repair that names it and its plans", (t) => {
  const { m, impact, state } = setup(t); m.recordAttempt(attempt("attempt.a", { parents: ["doc.raw"] })); m.admit(submission(repair("exp.clock", {}, { failed_attempts: ["attempt.a"] }))); impact.register({ id: "plan.p", kind: "plan", parents: ["attempt:attempt.a"] });
  Object.assign(state, { sequence: 2, withdrawn: ["doc.raw"] }); assert.equal(ask(m).hits.length, 0); assert.deepEqual(tries(m), []); assert.equal(impact.isLive("plan.p"), false); assert.equal(code(() => m.admit(submission(repair("exp.new", {}, { failed_attempts: ["attempt.a"] })))), "input_withdrawn");
});
const decided = (citation, o = {}) => ({ ...repair("exp.decision", o), kind: "decision", body: { statement: "Use code-unit order.", rationale: "Locale order differs.", rejected_options: [], citations: [citation] } });
const DOC = { schema: "dsi.citation.v1", kind: "document", source_id: `src_${"1".repeat(32)}`, revision: "rev_1", object_digest: "1".repeat(64), text_digest: "2".repeat(64), locator: { start_char: 0, end_char: 9 } };
test("a cited source is a parent, and a cited evaluation file is refused", (t) => {
  const { m, state, open } = setup(t); assert.equal(code(() => m.admit(submission(decided(DOC, { parents: [] })))), "memory_malformed"); m.admit(submission(decided(DOC))); const look = (x) => x.lookup({ kind: "decision", as_of: "2026-02-01T00:00:00Z" }).hits.length; assert.equal(look(m), 1);
  const git = samples.citation.kind === "git" ? samples.citation : null; assert.ok(git); assert.equal(code(() => m.admit(submission({ ...decided({ ...git, path: "tools/intel/bench/answers.json" }), id: "exp.x" }))), "evaluation_material"); assert.equal(code(() => open({ exclusion: exclusionList({ version: "1", digests: [git.span_sha256] }) }).admit(submission({ ...decided(git), id: "exp.x" }))), "evaluation_material");
  Object.assign(state, { sequence: 2, withdrawn: [DOC.source_id] }); assert.equal(look(m), 0);
});
test("an exclusion that is added later hides stored entries and attempts", (t) => {
  const { m, open } = setup(t); m.recordAttempt(attempt()); m.admit(submission(repair())); const held = open({ exclusion: exclusionList({ version: "2", ids: ["task.limiter"] }) }), r = ask(held); assert.deepEqual([r.hits, r.history, r.withheld], [[], [], 1]); assert.deepEqual(tries(held), []);
});
test("a second writer cannot replace an entry between check and write", (t) => {
  const base = tempDir(t); let race = null; const { m, open } = setup(t, { base, revocations: () => { const go = race; race = null; go?.(); return { sequence: 1, withdrawn: [] }; } }), other = open();
  race = () => { race = null; other.admit(submission(repair("exp.clock", {}, { cause: { id: "cause.other", text: "Another cause." } }))); }; assert.equal(code(() => m.admit(submission(repair()))), "experience_changed"); assert.deepEqual(ask(open()).hits.map((h) => h.body.cause.id), ["cause.other"]);
  killedWriter(path.join(base, "verified", "writer.lockdb")); assert.equal(m.admit(submission(repair("exp.after-kill"))).status, "admitted");
});
test("an attempt counts from the day it was written down", (t) => {
  const { m } = setup(t, { now: () => Date.parse("2026-06-01T00:00:00Z") }); m.recordAttempt(attempt()); assert.deepEqual(tries(m, "2026-02-01T00:00:00Z"), []); assert.deepEqual(tries(m, "2026-06-02T00:00:00Z"), ["attempt.timeout"]);
});
test("a replay hides the answer, what replaced it and its traces, and refuses a task that it cannot check", async (t) => {
  const { m } = setup(t); m.admit(submission(repair("exp.old"))); m.admit(submission(repair("exp.answer", { task_id: "task.past", supersedes: "exp.old" }), { at: "2026-01-11T00:00:00Z" })); m.admit(submission(repair("exp.answer-2", { supersedes: "exp.answer" }), { at: "2026-01-12T00:00:00Z" }));
  m.withdraw({ input: "exp.answer", reason: "x", at: LATER }); const r = ask(m, { replay: { task_id: "task.past", base_sha: hex("z", 40) } }); assert.deepEqual([r.hits.map((h) => h.id), r.history, r.withheld], [["exp.old"], [], 0]);
  assert.equal(code(() => ask(m, { replay: { task_id: "task.past" } })), "replay_task_malformed"); await assert.rejects(replayTasks({ memory: m, tasks: [{ id: "a", fingerprint: FP, as_of: LATER, repo: REPO, true_cause: "c", answer: {} }] }), { code: "replay_task_malformed" });
});
// Cases from the second independent review.
test("an attempt cannot take the name of a record, and a plain parent id reaches an entry", (t) => {
  const { m } = setup(t); for (const id of ["doc.input", "exp.clock"]) assert.equal(code(() => m.recordAttempt(attempt(id))), "memory_malformed"); assert.equal(code(() => m.admit(submission(repair("doc.input")))), "memory_malformed");
  m.admit(submission(repair())); m.admit(submission(repair("exp.child", { parents: ["exp.clock"] }))); m.withdraw({ input: "exp.clock", reason: "wrong", at: "2026-01-20T00:00:00Z" }); assert.deepEqual(ask(m).hits, []);
});
test("an entry that was withdrawn before it existed stays out", (t) => {
  const { m, open } = setup(t); m.withdraw({ input: "exp.clock", reason: "wrong", at: "2026-01-20T00:00:00Z" }); for (const x of [m, open()]) { try { x.admit(submission(repair())); } catch { /* refused */ } assert.deepEqual(ask(x).hits, []); }
});
test("a replay shows nothing that was derived from the answer, at any distance", (t) => {
  const { m } = setup(t), other = { task_id: "task.other" }; m.admit(submission(repair("exp.answer"))); m.recordAttempt(attempt("attempt.leak", { ...other, parents: ["memory:exp.answer"] }));
  m.admit(submission(repair("exp.by-attempt", other, { failed_attempts: ["attempt.leak"] }))); m.admit(submission(repair("exp.by-id", { ...other, parents: ["exp.answer"] }))); m.admit(submission(repair("exp.free", other)));
  const replay = { task_id: "task.limiter", base_sha: hex("elsewhere", 40) }; assert.deepEqual(ask(m, { replay }).hits.map((h) => h.id), ["exp.free"]); assert.deepEqual(m.attempts({ fingerprint: FP, as_of: "2026-02-01T00:00:00Z", replay }), []); assert.equal(m.attempts({ fingerprint: FP, as_of: "2026-02-01T00:00:00Z" }).length, 1);
});
test("a replay follows the receipts and the patch of the answer", (t) => {
  const { m } = setup(t), a = repair("exp.answer"), other = { task_id: "task.other" }; m.admit(submission(a)); const [receipt_] = ask(m).hits[0].receipt_digests;
  m.admit(submission(repair("exp.by-receipt", { ...other, parents: [receipt_] }))); m.admit(submission(repair("exp.by-patch", { ...other, parents: [a.body.patch_digest] }))); m.recordAttempt(attempt("attempt.same-patch", { ...other, patch_digest: a.body.patch_digest }));
  const replay = { task_id: "task.limiter", base_sha: hex("elsewhere", 40) }; assert.deepEqual(ask(m, { replay }).hits, []); assert.deepEqual(m.attempts({ fingerprint: FP, as_of: "2026-02-01T00:00:00Z", replay }), []);
});
test("a replay hides an entry that carries the patch of the answer in its body", (t) => {
  const { m } = setup(t), a = repair("exp.answer"); m.admit(submission(a)); m.admit(submission(repair("exp.copy", { task_id: "task.other" }, { patch_digest: a.body.patch_digest })));
  assert.deepEqual(ask(m, { replay: { task_id: "task.limiter", base_sha: hex("elsewhere", 40) } }).hits, []);
});
test("with an authenticator, only a proven decision admits an experience", (t) => {
  const calls = [], authenticate = (envelope, context) => { calls.push(context.purpose); if (envelope.proof !== "ok") throw Object.assign(new Error("bad"), { code: "signature_invalid" }); return envelope.decision; };
  const signed = setup(t, { authenticate }), { m } = signed, x = submission(repair());
  assert.equal(code(() => m.admit(x)), "signature_invalid");
  assert.equal(code(() => m.admit({ ...x, decision: { proof: "no", decision: x.decision } })), "signature_invalid");
  assert.equal(m.admit({ ...x, decision: { proof: "ok", decision: x.decision } }).status, "admitted");
  assert.equal(ask(m).hits[0].authenticated, true); assert.deepEqual([...new Set(calls)], ["experience_admit"]);
  const world = setup(t), plain = world.m; plain.admit(submission(repair())); assert.deepEqual([ask(plain).hits[0].authenticated, ask(plain).hits[0].trust], [false, "simulated"]); assert.equal(code(() => setup(t, { simulated: false }).m.admit(submission(repair()))), "authentication_required"); assert.equal(code(() => world.open({ simulated: false, authenticate: (e) => e }).admit(submission(repair()))), "mixed_store"); assert.equal(code(() => signed.open({ simulated: true, authenticate: null }).admit(submission(repair("exp.new")))), "mixed_store"); assert.equal(code(() => setup(t, { simulated: "yes" }).m.admit(submission(repair()))), "authentication_required");
  for (const answer of [undefined, null, Promise.resolve(x.decision)]) assert.equal(code(() => setup(t, { authenticate: () => answer }).m.admit(x)), "decision_not_authenticated");
  assert.equal(code(() => setup(t, { authenticate: "yes" }).m.admit(x)), "authenticator_malformed");
});
test("withdrawing anything that an entry states about its origin ends it, before and after the admission", (t) => {
  const x = repair(), b = x.body;
  for (const input of [b.patch_digest, b.fixture_digest, b.pre_fix_sha, b.post_fix_sha, `${REPO}@${b.pre_fix_sha}`, `${REPO}@${b.post_fix_sha}`, `task:${x.task_id}`, b.fingerprint]) {
    const { m, open } = setup(t); m.admit(submission(x)); assert.equal(m.withdraw({ input, reason: "wrong", at: "2026-01-11T00:00:00Z" }).known, true, input); assert.deepEqual(ask(m).hits, [], input); assert.deepEqual(ask(open({ impact: createImpactMap() })).hits, [], input);
    const early = setup(t).m; early.withdraw({ input, reason: "wrong", at: "2026-01-09T00:00:00Z" }); assert.equal(code(() => early.admit(submission(x))), "input_withdrawn", input);
  }
});
test("the author of the patch cannot verify the fixture, whoever wrote that one", (t) => {
  const x = repair(), [before, after, fixture] = receiptsFor(x), bad = { ...fixture, author: { ...fixture.author, id: "actor.other" }, verifier: { ...fixture.verifier, id: after.author.id } }; assert.equal(after.author.id === fixture.verifier.id, false);
  assert.equal(code(() => setup(t).m.admit(submission(x, { receipts: [before, after, bad] }))), "not_independent");
});
test("an entry that was written down in June is not known in February, whatever date it states", (t) => {
  const { m } = setup(t, { now: () => Date.parse("2026-06-01T00:00:00Z") }); m.admit(submission(repair())); assert.deepEqual([ask(m).hits, ask(m).history, m.entries({ as_of: "2026-02-01T00:00:00Z" })], [[], [], []]); assert.equal(ask(m, { as_of: "2026-06-02T00:00:00Z" }).hits.length, 1);
});
test("a digest or a commit in upper case, with its prefix or with spaces around it names the same input", (t) => {
  const x = repair(), b = x.body; for (const input of [b.patch_digest.toUpperCase(), `sha256:${b.patch_digest}`, ` ${b.patch_digest}\n`, " doc.input ", b.pre_fix_sha.toUpperCase(), `${REPO}@${b.post_fix_sha.toUpperCase()}`]) {
    const { m } = setup(t); m.admit(submission(x)); assert.equal(m.withdraw({ input, reason: "wrong", at: "2026-01-11T00:00:00Z" }).known, true, input); assert.deepEqual(ask(m).hits, [], input);
    const listed = setup(t); listed.m.admit(submission(x)); Object.assign(listed.state, { sequence: 2, withdrawn: [input] }); assert.deepEqual(ask(listed.m).hits, [], input);
  }
});
