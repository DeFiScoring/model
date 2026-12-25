import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { audit } from "../../src/operations/audit.mjs";
import { Executor } from "../../src/operations/executor.mjs";
import { OPERATIONS, operationKey } from "../../src/operations/operations.mjs";
import { FAULTS, GitHubSimulator } from "../../src/operations/simulator.mjs";
import { setup } from "./kit.mjs";

const src = fileURLToPath(new URL("../../src/operations/", import.meta.url));

test("no file of the lifecycle can reach a network, a process or the environment", () => {
  const files = readdirSync(src, { recursive: true }).filter((f) => f.endsWith(".mjs"));
  assert.ok(files.length > 12);
  const allowed = new Set(["node:sqlite", "node:fs", "node:path", "node:os", "node:crypto", "node:util"]);
  for (const f of files) {
    const text = readFileSync(`${src}${f}`, "utf8");
    for (const [, m] of text.matchAll(/^import\s[^;]*?from\s+"([^"]+)"/gm)) assert.ok(m.startsWith(".") || allowed.has(m), `${f} imports ${m}`);
    assert.doesNotMatch(text, /\bfetch\s*\(|\bprocess\.env\b|\bimport\s*\(|child_process|\beval\s*\(|api\.github\.com/, f);
  }
});

test("merge, deploy and force are not operations, and only the simulator and the mock authority are accepted", async (t) => {
  assert.deepEqual(Object.keys(OPERATIONS).filter((k) => /merge|deploy|publish|force|protect|permission|secret/.test(k)), []);
  assert.throws(() => { OPERATIONS.merge = {}; }, TypeError);
  const k = setup(t); const l = k.ledger(); const base = { ledger: l, clock: k.world.clock, actor: k.world.engineActor };
  assert.throws(() => new Executor({ ...base, transport: { kind: "simulation", send() {} }, authority: k.world.authority }), { code: "live_transport_disabled" });
  class Live extends GitHubSimulator { kind = "live"; }
  assert.throws(() => new Executor({ ...base, transport: new Live({ repo: "a/b", base_branch: "main", heads: {}, issues: {} }, () => 0), authority: k.world.authority }), { code: "live_transport_disabled" });
  assert.throws(() => new Executor({ ...base, transport: k.world.github, authority: { kind: "live" } }), { code: "authority_integration_pending" });
  for (const kind of ["merge_pull", "deploy", "publish_release", "constructor", "__proto__"]) {
    await assert.rejects(k.world.github.send({ kind, args: {} }), { code: "operation_disabled" });
    assert.throws(() => operationKey("wf.x", kind, {}), { code: "operation_disabled" });
  }
  assert.equal(k.world.github.effects.length, 0);
});

test("the simulator is as unhelpful as the service: it repeats what it is asked to repeat", async (t) => {
  const { world: { github: g, base } } = setup(t); const send = (kind, args) => g.send({ kind, args, key: "k", workflow: "w", by: "x" });
  await send("create_branch", { branch: "b", sha: base });
  await assert.rejects(send("create_branch", { branch: "b", sha: base }), { code: "reference_exists" });
  await send("push_commit", { branch: "b", expected_head: base, sha: "1".repeat(40), patch_digest: "p", files: [] });
  await assert.rejects(send("push_commit", { branch: "b", expected_head: base, sha: "2".repeat(40), patch_digest: "p", files: [] }), { code: "non_fast_forward" });
  await assert.rejects(send("push_commit", { branch: "main", expected_head: base, sha: "2".repeat(40), patch_digest: "p", files: [] }), { code: "protected_branch" });
  await assert.rejects(send("delete_branch", { branch: "main", expected_head: base }), { code: "protected_branch" });
  await assert.rejects(send("delete_branch", { branch: "b", expected_head: base }), { code: "non_fast_forward" });
  const { number } = await send("create_draft_pull", { branch: "b", base: "main", title: "t", body: "x" });
  await assert.rejects(send("create_draft_pull", { branch: "b", base: "main", title: "t", body: "x" }), { code: "pull_request_exists" });
  for (let i = 0; i < 2; i++) await send("create_comment", { pull: number, body: "same" });
  assert.equal(g.pull(number).comments.length, 2, "the same key does not stop a second comment");
});

const twice = { create_branch: { target: /^branch:/ }, push_commit: {}, create_draft_pull: {}, create_draft_release: {} };
for (const kind of Object.keys(twice)) for (const fault of FAULTS.filter((f) => f !== "forbidden")) test(`${kind} with ${fault} happens at most once`, async (t) => {
  const k = setup(t); const l = k.ledger(); const { world: w } = k; const e = k.engine(l); k.start(e);
  w.github.world.fault(kind, fault);
  let v; for (let i = 0; i < 80; i++) { v = l.view(k.wf); if (v.state === "review_requested") w.review(v); if (v.state === "ci_pending") w.ci(v); if (["decision_pending", "escalated"].includes(v.state)) break; await e.step(k.wf); }
  w.clock.advance(3_600_000); w.github.branchHead("main"); // whatever was late has arrived
  assert.equal(w.github.effects.filter((x) => x.kind === kind).length, kind === "create_draft_release" && fault === "timeout_lost" ? 0 : 1);
  // Only an operation that would add a second object stops for a person.
  assert.equal(v.state, kind === "create_draft_release" && /lost|late/.test(fault) ? "escalated" : "decision_pending");
  const a = audit({ ledger: l, transport: w.github, authority: w.authority });
  assert.deepEqual([a.unauthorized, a.duplicates, a.orphans], [[], [], []]);
});

test("the audit finds effects that the executor did not make", async (t) => {
  const k = setup(t); const l = k.ledger(); const { world: w } = k; const e = k.engine(l); k.start(e); const v = await k.until(e, "decision_pending");
  const look = () => audit({ ledger: l, transport: w.github, authority: w.authority });
  assert.deepEqual([look().unauthorized, look().duplicates, look().orphans, look().unrecorded], [[], [], [], []]);
  const used = Object.values(v.ops).find((o) => o.kind === "request_reviewers");
  const send = (kind, args, extra = {}) => w.github.send({ kind, args, by: "engine.ops", key: "x", workflow: k.wf, ...extra });
  await send("create_comment", { pull: v.pull, body: "planted" });
  assert.equal(look().unauthorized.at(-1).why, "no_grant"); assert.equal(look().unrecorded.length, 1);
  // A repeat of a permitted operation has a grant, so it must show up as a duplicate.
  await send("request_reviewers", { pull: v.pull, reviewers: ["someone.else"] }, { key: used.key });
  assert.equal(look().duplicates[0].times, 2);
  const release = Object.values(v.ops).find((o) => o.kind === "create_draft_release");
  await send("create_draft_release", { ...release.args, body: `dsi-operation: ${k.wf} zzz` }, { key: release.key });
  assert.ok(look().duplicates.some((d) => d.kind === "create_draft_release" && d.workflow)); assert.equal(look().orphans.length, 1);
  l.halt({ by: "x", reason: "x" }, w.clock.now()); w.clock.advance(10);
  await send("create_comment", { pull: v.pull, body: "during the stop" });
  assert.ok(look().unauthorized.some((u) => u.why === "sent_during_emergency_stop"));
  const branch = Object.values(v.ops).find((o) => o.kind === "create_branch");
  await send("delete_branch", { branch: v.branch, expected_head: v.head }, { key: branch.key });
  assert.ok(look().unauthorized.some((u) => u.why === "undone_without_a_person"));
});

test("a stop between two steps lets nothing out", async (t) => {
  const k = setup(t); const l = k.ledger(); const { world: w } = k;
  // The stop comes at the worst moment: after the announcement, before the request.
  const e = k.engine(l, { crash: (point) => { if (point === "after_intent") l.halt({ by: "x", reason: "x" }, w.clock.now()); } });
  k.start(e); let r; for (let i = 0; i < 6; i++) r = await e.step(k.wf);
  assert.equal(r.status, "stopped"); assert.equal(w.github.effects.length, 0);
  assert.equal(Object.values(l.view(k.wf).ops)[0].code, "emergency_stop");
});

test("a rollback does not touch commits of somebody else", async (t) => {
  const k = setup(t); const l = k.ledger(); const { world: w } = k; const e = k.engine(l); k.start(e); const v = await k.until(e, "ci_pending");
  w.github.world.move(v.branch, "e".repeat(40));
  assert.equal((await e.step(k.wf)).state, "escalated");
  const r = await e.resolve(k.wf, "rollback", w.resolution(await e.inspect(k.wf), "rollback"));
  assert.equal(r.incomplete, "branch_has_foreign_commits"); assert.equal(w.github.branchHead(v.branch), "e".repeat(40));
  // The person puts the branch back. The same approval finishes the rollback.
  w.github.world.move(v.branch, v.head);
  assert.equal((await e.resolve(k.wf, "rollback")).state, "rolled_back");
  assert.equal(w.github.branchHead(v.branch), null);
});
