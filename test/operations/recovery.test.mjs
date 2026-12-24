// Each of these was a defect that an independent review found. The first line says what went wrong.
import test from "node:test";
import assert from "node:assert/strict";
import { copyFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { audit } from "../../src/operations/audit.mjs";
import { Executor } from "../../src/operations/executor.mjs";
import { adoptionSubject, stopSubject } from "../../src/operations/ledger.mjs";
import { judge } from "../../src/operations/reviews.mjs";
import { GitHubSimulator } from "../../src/operations/simulator.mjs";
import { setup } from "./kit.mjs";

const file = (k) => path.join(k.at.dir, "operations.sqlite");
const MIN = 60_000;
const clean = (a) => assert.deepEqual([a.unauthorized, a.duplicates, a.orphans, a.unrecorded], [[], [], [], []]);
const look = (k, l) => audit({ ledger: l, transport: k.world.github, authority: k.world.authority });

test("a stop does not turn a restored copy into the current history", async (t) => {
  const k = setup(t); let l = k.ledger(); const e = k.engine(l); k.start(e); await k.until(e, "branch_proposed"); l.close();
  const copy = path.join(k.root, "copy"); copyFileSync(file(k), copy);
  l = k.ledger(); k.world.clock.advance(31 * MIN); await k.until(k.engine(l), "tests_running"); l.close(); copyFileSync(copy, file(k));
  l = k.ledger(); const now = k.world.clock.now(); l.halt({ by: "x", reason: "x" }, now);
  assert.deepEqual([l.restored(), l.verify().ok, l.status().halted], [true, false, true]);
  assert.throws(() => l.resumeAll(k.world.approve("task", stopSubject(l)), now), { code: "history_was_restored" });
  assert.deepEqual(l.adopt(k.world.approve("task", adoptionSubject(l)), now), [k.wf]);
});

test("the same copy restored twice revives no approval and no fence", async (t) => {
  const k = setup(t); let l = k.ledger(); const e = k.engine(l); k.start(e); await k.until(e, "branch_proposed"); l.close(); const { world: w } = k;
  const copy = path.join(k.root, "copy"); copyFileSync(file(k), copy);
  l = k.ledger(); w.clock.advance(31 * MIN); l.acquire(k.wf, "w", MIN, w.clock.now()); w.clock.advance(2 * MIN); l.close();
  const fences = []; const generations = []; const used = [];
  for (let i = 0; i < 2; i++) {
    copyFileSync(copy, file(k)); l = k.ledger(); const now = w.clock.now();
    l.adopt(w.approve("task", adoptionSubject(l), "allow", { epoch: i + 1 }), now); generations.push(l.status().generation);
    for (const old of used) assert.throws(() => l.resumeAll(old, now), { code: /approval_/ });
    const s = w.approve("task", stopSubject(l), "allow", { epoch: i + 2 }); l.resumeAll(s, now); used.push(s);
    fences.push(l.acquire(k.wf, `w${i}`, MIN, now)); w.clock.advance(2 * MIN); l.close();
  }
  assert.deepEqual(generations, [2, 3]); assert.ok(fences[1] > fences[0]);
});

test("a handle that was open during a restore does not answer from memory", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e); await k.until(e, "branch_proposed");
  const copy = path.join(k.root, "copy"); copyFileSync(file(k), copy); await k.until(e, "decision_pending");
  copyFileSync(copy, file(k)); assert.equal(l.restored(), true);
  assert.deepEqual(l.adopt(k.world.approve("task", adoptionSubject(l)), k.world.clock.now()), [k.wf]);
  assert.equal(l.view(k.wf).state, "escalated"); assert.deepEqual(l.view(k.wf), k.ledger().view(k.wf));
});

test("resuming a restored ledger leaves one draft release", async (t) => {
  const k = setup(t, { again: true }); let l = k.ledger(); const { world: w } = k; let e = k.engine(l); k.start(e); await k.until(e, "ci_accepted"); l.close();
  const copy = path.join(k.root, "copy"); copyFileSync(file(k), copy); l = k.ledger(); w.clock.advance(31 * MIN); await k.until(k.engine(l), "decision_pending"); l.close();
  assert.equal(w.github.releases().length, 1);
  copyFileSync(copy, file(k)); l = k.ledger(); l.adopt(w.approve("task", adoptionSubject(l)), w.clock.now()); w.generation = 2; l.resumeAll(w.approve("task", stopSubject(l)), w.clock.now());
  e = k.engine(l, { holder: "w2" }); await e.resolve(k.wf, "resume", w.resolution(await e.inspect(k.wf), "resume")); const v = await k.until(e, "decision_pending");
  assert.equal(w.github.releases().length, 1); assert.deepEqual(v.live.filter((x) => x.kind === "create_draft_release").map((x) => x.target), [`release:${w.github.releases()[0].id}`]);
});

for (const kind of ["create_branch", "create_comment"]) test(`a worker that slept through its lease does not send ${kind}`, async (t) => {
  const k = setup(t, { tests: ["passed", "passed"], reviews: [{ "security-reviewer": "changes" }] }); const { world: w } = k; const [a, b] = [k.ledger(), k.ledger()];
  let wake; let asleep; const sleeping = new Promise((r) => { asleep = r; });
  const slow = k.engine(a, { holder: "slow" }); k.start(slow);
  // The process stops after its announcement. Its request is not on the way, so no timeout covers it.
  const perform = slow.exec.perform.bind(slow.exec);
  slow.exec.perform = async (wf, fence, what, args) => { if (what === kind && !wake) { const p = new Promise((r) => { wake = r; }); const real = a.refusal.bind(a); let first = true; const held = perform; a.refusal = (...x) => { if (first) { first = false; throw new Error("slept"); } return real(...x); }; try { return await held(wf, fence, what, args); } catch (e) { if (e.message !== "slept") throw e; asleep(); await p; const o = a.view(wf).ops; const op = Object.values(o).find((y) => y.kind === kind); const why = real(wf, fence, op.key, 1, w.clock.now()); assert.ok(["lease_lost", "attempt_replaced"].includes(why), why); throw new Error("refused", { cause: e }); } } return perform(wf, fence, what, args); };
  const run = (async () => { for (let i = 0; i < 60; i++) { const v = a.view(k.wf); if (v.state === "review_requested") w.review(v); await slow.step(k.wf); } })();
  const over = assert.rejects(run, /refused/);
  await sleeping; w.clock.advance(31 * MIN);
  const fresh = k.engine(b, { holder: "fresh" }); let r; for (let i = 0; i < 4; i++) { r = await fresh.step(k.wf); if (r.status === "stopped") break; }
  if (r.status === "stopped") await fresh.resolve(k.wf, "resume", w.resolution(await fresh.inspect(k.wf), "resume"));
  for (let i = 0; i < 2; i++) await fresh.step(k.wf);
  const before = w.github.effects.filter((x) => x.kind === kind).length; wake(); await over;
  assert.equal(before, 1); assert.equal(w.github.effects.filter((x) => x.kind === kind).length, 1); clean(look(k, b));
});

test("an old worker's late reply corrects a record, but cannot close a newer attempt", (t) => {
  const k = setup(t); const l = k.ledger(); k.start(k.engine(l)); const now = k.world.clock.now(); const f = l.acquire(k.wf, "w", 1e9, now); const o = { key: "k", kind: "create_branch", args: {}, grant: "g" };
  l.intend(k.wf, f, o, now); l.settle(k.wf, "k", { state: "absent", via: "lookup", ambiguous: true }, now); l.intend(k.wf, f, o, now);
  assert.equal(l.settle(k.wf, "k", { state: "rejected", via: "reply", attempt: 1 }, now), null); assert.equal(l.view(k.wf).ops.k.state, "pending");
  l.settle(k.wf, "k", { state: "absent", via: "lookup", ambiguous: true, attempt: 2 }, now);
  l.settle(k.wf, "k", { state: "confirmed", result: { target: "branch:x" }, via: "reply", attempt: 1 }, now);
  assert.equal(l.view(k.wf).live.length, 1, "what did happen is recorded, however late");
});

test("a workflow is closed only by a person and only when nothing can arrive any more", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e);
  for (const f of ["timeout_late", "server_error", "server_error"]) w.github.world.fault("create_branch", f);
  let v = await k.until(e, "escalated"); assert.equal(v.reason, "attempts_exhausted");
  assert.throws(() => l.transition(k.wf, v.lease.fence, "abort", { reason: "x", remote_left: 0 }, w.clock.now()), { code: "transition_not_allowed" });
  await assert.rejects(e.resolve(k.wf, "close"), { code: /approval_malformed/ });
  await assert.rejects(e.resolve(k.wf, "close", w.resolution(v, "close")), { code: /outcomes_are_certain|no_effect_left/ });
  v = await e.inspect(k.wf); assert.equal(v.live.length, 1, "the late branch was found");
  await assert.rejects(e.resolve(k.wf, "close", w.resolution(v, "close")), { code: "no_effect_left" });
  assert.equal((await e.resolve(k.wf, "rollback", w.resolution(v, "rollback"))).state, "rolled_back"); clean(look(k, l));
  // Without any effect it can be closed, but not before the time for a late request is over.
  const j = setup(t, {}, 1); const m = j.ledger(); const g = j.engine(m); j.start(g); j.world.github.world.fault("create_branch", "timeout_lost"); j.world.github.world.fault("create_branch", "forbidden");
  await j.until(g, "escalated"); assert.throws(() => m.looked(j.wf, j.world.clock.now()), { code: "outcome_not_settled" });
  assert.equal((await g.resolve(j.wf, "close", j.world.resolution(await g.inspect(j.wf), "close"))).state, "aborted");
});

test("an objection is not lost by order, notation or time", async (t) => {
  const k = setup(t, { reviews: [{ "independent-code-reviewer": "silent", "security-reviewer": "silent" }] }); const l = k.ledger(); const e = k.engine(l); k.start(e); const v = await k.until(e, "review_requested"); const { world: w } = k;
  const s = (by, extra = {}) => w.sign(by, { kind: "review", subject_kind: "patch", subject: v.patch_digest, ...extra });
  const at = (list, epoch = 1, now = w.clock.now()) => judge({ view: v, envelopes: list, threads: [], authority: w.authority, epoch, now }).status;
  const deny = { outcome: "deny", reason: "unsafe" }; const [a, c] = [s("reviewer.ada"), s("reviewer.cyn")];
  const [no, abstain] = [s("reviewer.cyn", deny), s("reviewer.cyn", { outcome: "abstain", reason: "x" })];
  assert.deepEqual([at([a, no, abstain]), at([a, abstain, no]), at([a, c, no]), at([a, no, c])], ["rejected", "rejected", "rejected", "rejected"]);
  const old = s("reviewer.cyn", { ...deny, back: 120 * MIN, life: 10 * MIN });
  assert.equal(at([a, old]), "rejected", "time does not end an objection"); assert.equal(at([a, old, c]), "approved", "its author can");
  assert.equal(at([old], 2), "rejected", "a new generation does not end it"); assert.equal(at([a, c], 2), "pending", "but it ends approvals");
  assert.equal(at([a, s("reviewer.cyn", { ...deny, back: -10 * MIN }), c]), "approved", "one from the future does not count yet");
  assert.equal(at([a, s("reviewer.cyn", { ...deny, key: "stranger.sam", life: MIN, back: 5 * MIN }), c]), "approved", "a forged one never counts");
});

test("after a decision that came too late, the wait starts again", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); await k.until(e, "decision_pending"); w.clock.advance(49 * 60 * MIN);
  const v = await k.until(e, "escalated"); await e.resolve(k.wf, "resume", w.resolution(v, "resume"));
  if (v.reason === "no_human_decision") assert.equal(l.view(k.wf).asked_at, w.clock.now());
  assert.notEqual((await e.step(k.wf)).state, "escalated");
});

test("a copied marker does not make a stranger's work ours", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); const v = await k.until(e, "decision_pending");
  w.github.world.addPull({ number: 900, branch: "someone/copy", body: w.github.pull(v.pull).body }); w.github.world.release({ tag: "x", body: w.github.releases()[0].body });
  e.decide(k.wf, w.approve("release", v.release_digest, "deny"));
  assert.equal((await e.resolve(k.wf, "rollback", w.resolution(await e.inspect(k.wf), "rollback"))).state, "rolled_back");
  assert.equal(w.github.pull(900).state, "open"); assert.equal(w.github.releases().length, 1); clean(look(k, l));
});

test("a branch that was already there is not adopted and not deleted", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e); w.github.world.move("dsi/kit-0/work", w.base);
  assert.equal((await k.until(e, "escalated")).reason, "create_branch_conflict");
  assert.equal((await e.resolve(k.wf, "rollback", w.resolution(await e.inspect(k.wf), "rollback"))).state, "rolled_back"); assert.equal(w.github.branchHead("dsi/kit-0/work"), w.base);
});

test("a decision looks at the ground once more and leaves the approval unused", async (t) => {
  for (const [change, reason] of [[(g) => g.setIssue(7, { state: "closed" }), "issue_not_open"], [(g) => g.setDependency(3, "open"), "dependency_disappeared"], [(g) => g.move("main", "f".repeat(40)), "base_moved"], [(g, v) => g.move(v.branch, "e".repeat(40)), "branch_head_moved"]]) {
    const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e); const v = await k.until(e, "decision_pending"); change(k.world.github.world, v);
    assert.equal(e.decide(k.wf, k.world.approve("release", v.release_digest)).state, "escalated"); assert.equal(l.view(k.wf).reason, reason);
  }
});

test("the author's own person cannot approve the release", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); e.start(k.wf, { task: k.world.task, issue: 7, dependencies: [], author: k.world.author, author_person: "ola" }); const v = await k.until(e, "decision_pending");
  assert.throws(() => e.decide(k.wf, k.world.approve("release", v.release_digest)), { code: "approval_not_independent" });
});

test("evidence must fit the facts, and notes cannot remove a limitation", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l, { notes: { limitations: ["One more."], rollback: [] } }); k.start(e); let v = await k.until(e, "commit_prepared"); const push = Object.values(v.ops).find((o) => o.kind === "push_commit");
  await k.until(e, "tests_passed"); v = await k.until(e, "draft_pr_prepared"); const { check } = await import("../../src/operations/states.mjs");
  const again = { operation: push.key, head: "9".repeat(40), patch_digest: "8".repeat(64), files: push.args.files, answers: [] };
  assert.equal(check({ ...v, state: "tests_failed" }, "revise", again).reason, "commit_confirmed", "the push of an earlier candidate proves nothing for this one");
  v = await k.until(e, "decision_pending"); assert.ok(v.release.limitations.some((x) => /#47/.test(x)) && v.release.limitations.includes("One more.")); assert.ok(v.release.rollback.length >= 4);
  const edited = { ...v.release, limitations: [] }; const op = Object.values(v.ops).find((o) => o.kind === "create_draft_release").key;
  assert.equal(check({ ...v, state: "ci_accepted" }, "prepare_release", { operation: op, release: edited, verdict: v.verdict, ci: { accepted: true, sha: v.head } }).reason, "release_ready");
});

test("a class that only looks like the simulator is refused", (t) => {
  const k = setup(t); const l = k.ledger(); class Fake extends GitHubSimulator { async send() { return {}; } }
  const make = (transport) => new Executor({ ledger: l, clock: k.world.clock, actor: k.world.engineActor, authority: k.world.authority, transport });
  const snap = { repo: "a/b", base_branch: "main", heads: {}, issues: {} };
  assert.throws(() => make(new Fake(snap, () => 0)), { code: "live_transport_disabled" }); const own = new GitHubSimulator(snap, () => 0); own.send = async () => ({}); assert.throws(() => make(own), { code: "live_transport_disabled" }); assert.throws(() => make(null), { code: "live_transport_disabled" });
});

test("a crash during the very first start can be repaired by starting again", (t) => {
  const k = setup(t); k.ledger().close(); const j = setup(t); const l = j.ledger(); l.close();
  writeFileSync(file(j), ""); writeFileSync(path.join(j.at.anchorDir, "operations-anchor.sqlite"), ""); assert.equal(j.ledger().verify().events, 0);
});
