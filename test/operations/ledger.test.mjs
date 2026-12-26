import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { copyFileSync, rmSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { adoptionSubject, Ledger, resolutionSubject, stopSubject } from "../../src/operations/ledger.mjs";
import { operationKey } from "../../src/operations/operations.mjs";
import { setup } from "./kit.mjs";

const file = (k) => path.join(k.at.dir, "operations.sqlite");
const args = { branch: "dsi/kit-0/work", sha: "a".repeat(40) };

test("the ledger is append-only and shows any change made behind its back", (t) => {
  const k = setup(t); const l = k.ledger(); k.start(k.engine(l));
  l.acquire(k.wf, "w", 1000, k.world.clock.now());
  assert.equal(l.verify().ok, true);
  l.close();
  const db = new DatabaseSync(file(k));
  assert.throws(() => db.exec("UPDATE events SET at = 0"), /append_only/);
  assert.throws(() => db.exec("DELETE FROM events"), /append_only/);
  // An attacker with the file can drop the trigger. The chain still shows it.
  db.exec("DROP TRIGGER events_no_update; UPDATE events SET body = replace(body, 'synthetic', 'Synthetic') WHERE seq = 1"); db.close();
  const v = k.ledger().verify();
  assert.deepEqual([v.ok, v.broken_at], [false, 1]);
});

test("a restored copy refuses every change until a person adopts it", async (t) => {
  const k = setup(t); let l = k.ledger(); const e = k.engine(l); k.start(e);
  await k.until(e, "branch_proposed"); l.close();
  const copy = path.join(k.root, "copy"); copyFileSync(file(k), copy);
  l = k.ledger(); k.world.clock.advance(3_600_000); await k.until(k.engine(l), "review_requested"); l.close();
  copyFileSync(copy, file(k));
  l = k.ledger(); const now = k.world.clock.now(); const { world: w } = k;
  assert.equal(l.restored(), true);
  assert.throws(() => l.acquire(k.wf, "w", 1000, now), { code: "history_was_restored", kind: "drift" });
  const good = w.approve("task", adoptionSubject(l));
  assert.throws(() => l.adopt(w.approve("task", "0".repeat(64)), now), { code: "approval_for_something_else" });
  assert.throws(() => l.adopt(w.sign("reviewer.ada", { kind: "review", subject_kind: "task", subject: adoptionSubject(l) }), now), { code: "approval_wrong_kind" });
  assert.throws(() => l.resumeAll(good, now), { code: "history_was_restored" });
  assert.deepEqual(l.adopt(good, now), [k.wf]);
  assert.deepEqual(l.status(), { halted: true, generation: 2 });
  assert.equal(l.view(k.wf).state, "escalated");
  assert.throws(() => l.adopt(good, now), { code: "history_is_current" });
  // Approvals from before the restore are void.
  assert.throws(() => l.resumeAll(w.approve("task", stopSubject(l)), now), { code: "approval_from_an_earlier_epoch" });
  w.generation = 2; l.resumeAll(w.approve("task", stopSubject(l)), now);
  assert.equal(l.status().halted, false);
  // The commit and the draft were lost from the history. The rollback finds them by looking.
  const e2 = k.engine(l, { holder: "worker.2" }); await e2.inspect(k.wf);
  assert.equal((await e2.resolve(k.wf, "rollback", w.resolution(l.view(k.wf), "rollback"))).state, "rolled_back");
  assert.deepEqual(w.github.traces(k.wf, "dsi/kit-0/"), { branches: [], pulls: [], releases: [], comments: [] });
});

test("a missing anchor or ledger is not a fresh start", (t) => {
  const k = setup(t); k.ledger().close();
  rmSync(path.join(k.at.anchorDir, "operations-anchor.sqlite"));
  assert.throws(() => k.ledger(), { code: "anchor_missing" });
  const j = setup(t); j.ledger().close(); rmSync(file(j));
  assert.throws(() => j.ledger(), { code: "ledger_missing", kind: "drift" });
  assert.throws(() => new Ledger({ dir: j.root, anchorDir: j.root }), { code: "anchor_not_separate" });
});

test("one worker at a time, and a replaced worker can write nothing more", (t) => {
  const k = setup(t); const l = k.ledger(); k.start(k.engine(l)); const now = k.world.clock.now();
  const one = l.acquire(k.wf, "w1", 1000, now);
  assert.throws(() => l.acquire(k.wf, "w2", 1000, now + 999), { code: "workflow_is_leased" });
  const two = l.acquire(k.wf, "w2", 1000, now + 1000);
  assert.ok(two > one);
  const intent = { key: operationKey(k.wf, "create_branch", args), kind: "create_branch", args, grant: "g" };
  assert.throws(() => l.intend(k.wf, one, intent, now + 1001), { code: "lease_lost" });
  assert.throws(() => l.transition(k.wf, one, "abort", { reason: "x" }, now + 1001), { code: "lease_lost" });
  assert.throws(() => l.intend(k.wf, two, intent, now + 2000), { code: "lease_expired" });
  assert.equal(l.intend(k.wf, two, intent, now + 1500), 1);
});

test("an effect is announced once, and its outcome is final", (t) => {
  const k = setup(t); const l = k.ledger(); k.start(k.engine(l)); const now = k.world.clock.now(); const f = l.acquire(k.wf, "w", 1e6, now);
  const key = operationKey(k.wf, "create_branch", args); const intent = { key, kind: "create_branch", args, grant: "g" };
  l.intend(k.wf, f, intent, now);
  assert.throws(() => l.intend(k.wf, f, intent, now), { code: "operation_pending" });
  assert.throws(() => l.settle(k.wf, "nothing", { state: "confirmed", via: "x" }, now), { code: "outcome_without_intent" });
  l.settle(k.wf, key, { state: "confirmed", result: { target: "branch:x" }, via: "reply" }, now);
  assert.equal(l.settle(k.wf, key, { state: "confirmed", via: "reply" }, now), null);
  assert.throws(() => l.settle(k.wf, key, { state: "rejected", via: "reply" }, now), { code: "outcome_already_recorded" });
  assert.throws(() => l.intend(k.wf, f, intent, now), { code: "operation_confirmed" });
  assert.throws(() => l.intend(k.wf, f, { ...intent, key: "z", kind: "merge_pull" }, now), { code: "operation_disabled" });
});

test("an emergency stop blocks every new effect, records outcomes and ends only with a signature", (t) => {
  const k = setup(t); const l = k.ledger(); k.start(k.engine(l)); const now = k.world.clock.now(); const { world: w } = k; const f = l.acquire(k.wf, "w", 1e6, now);
  const key = operationKey(k.wf, "create_branch", args); l.intend(k.wf, f, { key, kind: "create_branch", args, grant: "g" }, now);
  l.halt({ by: "anyone", reason: "x" }, now); assert.equal(l.halt({ by: "anyone", reason: "again" }, now), null);
  assert.throws(() => l.intend(k.wf, f, { key: "k2", kind: "create_branch", args, grant: "g" }, now), { code: "emergency_stop" });
  assert.throws(() => l.create("wf.new", { task: w.task }, now), { code: "emergency_stop" });
  // Hiding what already happened would be worse than recording it.
  l.settle(k.wf, key, { state: "confirmed", result: { target: "branch:x" }, via: "reply" }, now);
  assert.throws(() => l.resumeAll(w.approve("task", stopSubject(l), "deny"), now), { code: "person_allowed_it" });
  const e = w.approve("task", stopSubject(l)); l.resumeAll(e, now);
  l.halt({ by: "anyone", reason: "x" }, now);
  assert.throws(() => l.resumeAll(e, now), { code: "approval_for_something_else" });
});

test("a caller cannot claim an approval, choose its subject or use it twice", async (t) => {
  const k = setup(t, { human: "silent" }); const l = k.ledger(); const e = k.engine(l); const { world: w } = k; k.start(e);
  const v = await k.until(e, "decision_pending"); const now = w.clock.now(); const f = l.acquire(k.wf, "worker.1", 1e6, now);
  const facts = { verdict: v.verdict, ci: { accepted: true, sha: v.head }, release_digest: v.release_digest }, envelopes = w.github.reviews(v.pull);
  const claim = { verified: true, by_kind: "human", outcome: "allow" };
  assert.throws(() => l.transition(k.wf, f, "complete", { ...facts, approval: claim }, now), { code: "approval_claimed" });
  assert.throws(() => l.transition(k.wf, f, "complete", facts, now), { code: "evidence_missing_approval" });
  const go = (envelope, action = "release") => l.transition(k.wf, f, "complete", facts, now, { signed: { envelope, action }, envelopes, threads: [] });
  const R = ["release", v.release_digest];
  for (const [envelope, code] of [
    [w.approve(...R, "allow", { key: "stranger.sam" }), "approval_bad_signature"], [w.approve(...R, "allow", { epoch: 9 }), "approval_from_an_earlier_epoch"], [w.approve(...R, "allow", { back: 7_200_000, life: 3_600_000 }), "approval_expired"],
    [w.approve(...R, "allow", { back: -60_000 }), "approval_not_yet_valid"], [w.approve(...R, "allow", { life: 2 * 86_400_000 }), "approval_bad_lifetime"], [w.approve("release", "0".repeat(64)), "approval_for_something_else"],
    [w.approve("task", v.release_digest), "approval_for_something_else"], [w.sign("stranger.sam", { kind: "human-approval", subject_kind: "release", subject: v.release_digest }), "approval_not_registered"], [null, "approval_malformed"], [{ schema: "dsi.signed-decision.v1" }, "approval_malformed"],
  ]) assert.throws(() => go(envelope), { code }, code);
  assert.throws(() => go(w.approve(...R), "resume"), { code: "approval_for_something_else" });
  const good = w.approve(...R); assert.equal(go(good), "completed_simulation");
  assert.throws(() => go(good), { code: "workflow_is_finished" });
});

test("one approval cannot serve two transitions", async (t) => {
  const k = setup(t, { reviews: [{ "security-reviewer": "reject" }] }); const l = k.ledger(); const e = k.engine(l); k.start(e); const { world: w } = k;
  const v = await k.until(e, "escalated"); const one = w.resolution(v, "resume");
  assert.notEqual(resolutionSubject(v, "resume"), resolutionSubject(v, "rollback"));
  assert.equal((await e.resolve(k.wf, "resume", one)).state, "review_requested");
  assert.equal((await e.step(k.wf)).state, "escalated");
  await assert.rejects(e.resolve(k.wf, "resume", one), { code: "approval_for_something_else" });
});

test("a delivery is recorded once, and its id cannot be reused for other content", (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e);
  const d = { delivery: "d1", type: "workflow_run", payload: { conclusion: "success" } };
  assert.deepEqual([e.deliver(k.wf, d), e.deliver(k.wf, d)], [true, false]);
  assert.throws(() => e.deliver(k.wf, { ...d, payload: { conclusion: "failure" } }), { code: "delivery_id_reused" });
  assert.equal(l.view(k.wf).state, "task_proposed", "an event alone changes nothing");
});

test("100 processes that ask for the same effect get one permission", { timeout: 60_000 }, async (t) => {
  const k = setup(t); const l = k.ledger(); k.start(k.engine(l)); const f = l.acquire(k.wf, "w", 1e9, k.world.clock.now()); l.close();
  const race = fileURLToPath(new URL("race.mjs", import.meta.url));
  const one = () => new Promise((done, bad) => execFile(process.execPath, ["--disable-warning=ExperimentalWarning", race, k.at.dir, k.at.anchorDir, k.wf, String(f), String(k.world.clock.now()), "10"], (e, out) => (e ? bad(e) : done(JSON.parse(out)))));
  const all = (await Promise.all(Array.from({ length: 10 }, one))).flat();
  assert.equal(all.length, 100);
  assert.equal(all.filter((r) => r === "granted").length, 1);
  assert.ok(all.every((r) => ["granted", "operation_pending"].includes(r)), String(new Set(all)));
  const after = k.ledger(); assert.equal(after.verify().ok, true); assert.equal(Object.keys(after.view(k.wf).ops).length, 1);
});
