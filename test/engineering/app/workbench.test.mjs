import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { duplicateWriters } from "../../../src/engineering/app/evaluation/run.mjs";
import { FIXTURES } from "../../../src/engineering/app/evaluation/fixtures.mjs";
import { Workbench, proposals, taskFor } from "../../../src/engineering/app/workbench.mjs";
import { patchDigest } from "../../../src/operations/workflow.mjs";
import { code, setup } from "./kit.mjs";

const actor = (id, role, kind = "tool") => ({ id, role, kind });
const actors = { lead: actor("lead.lin", "lead-orchestrator"), writer: actor("writer.wes", "typescript-cloudflare-engineer", "model"), verifier: actor("verifier.vic", "test-simulation-engineer"), security: actor("security.sue", "security-reviewer") };
function clockAt() { let at = Date.parse("2026-01-05T08:00:00Z"); return { now: () => at, advance: (ms) => { at += ms; } }; }
/** What the lifecycle passes to its tools: only the fields that they read. */
const viewOf = (task, id) => ({ id, task, repo: task.target.repo, base_sha: task.target.base_sha, author: actors.writer, candidates: [], patch_digest: null, receipt: null, verdict: null, analysis: null, round: 0 });
const sealed = (v, files) => { const d = patchDigest({ repo: v.repo, base_sha: v.base_sha, files }); return { ...v, files, candidates: [...v.candidates, d], patch_digest: d }; };
function at(t, id, options = {}) {
  const s = setup(t, id), ready = s.prepare(), clock = options.clock ?? clockAt(), f = FIXTURES[id];
  const open = (o = {}) => { const b = new Workbench({ dir: path.join(s.dir, "bench"), anchorDir: path.join(s.dir, "anchor"), clone: s.clone, actors, writer: proposals([f.good]), clock, ...options, ...o }); t.after(() => { try { b.close(); } catch { /* closed by the test */ } }); b.save(ready); return b; };
  const view = (wf = "wf.one") => viewOf(taskFor(ready, { wf, at: new Date(clock.now()).toISOString() }), wf);
  return { s, ready, clock, open, view, f };
}

test("one digest names the patch in the scheduler, the lifecycle and the receipt", async (t) => {
  const x = at(t, "financial_calculation"), b = x.open(), v = sealed(x.view(), await b.tools.prepare(x.view())), r = await b.tools.verify(v);
  assert.equal(b.store.candidate("task.one.r0").digest, v.patch_digest);
  assert.deepEqual([r.result, r.subject.digest, r.task_id, r.independent], ["passed", v.patch_digest, "task.one", true]);
  for (const id of ["check.case-reference-values", "check.case-parts-add-up", "check.case-limits", "check.rule-no-binary-fractions", "check.security-scan"]) assert.equal(r.checks.find((c) => c.id === id)?.outcome, "passed", id);
  assert.equal(b.store.get("task.one.r0").state, "verified");
  assert.deepEqual(await b.tools.verify(v), r, "asked again, the same receipt comes back");
});

test("two workflows for the same files never write at the same time", async (t) => {
  const x = at(t, "kv_cache"); let writing = 0, most = 0;
  const b = x.open({ writer: () => { writing += 1; most = Math.max(most, writing); writing -= 1; return { method: "supplied", changes: new Map(Object.entries(x.f.good)) }; }, waitMs: 5_000 });
  const run = async (wf) => { const v = x.view(wf), done = sealed(v, await b.tools.prepare(v)); return b.tools.verify(done); };
  const all = await Promise.all(["wf.one", "wf.two", "wf.three"].map(run));
  assert.deepEqual(all.map((r) => r.result), ["passed", "passed", "passed"]);
  assert.equal(most, 1); assert.deepEqual(duplicateWriters(b.store), []);
});

test("a second process waits for the lease of a writer that died, and then finishes", async (t) => {
  const x = at(t, "queue_job"), dies = x.open({ crash: (p) => { if (p === "while_writing") throw new Error("died"); } });
  await assert.rejects(dies.tools.prepare(x.view()), /died/); dies.close();
  const next = x.open();
  await assert.rejects(next.tools.prepare(x.view()), code("writer_is_active"));
  x.clock.advance(6 * 60_000);
  assert.equal((await next.tools.verify(sealed(x.view(), await next.tools.prepare(x.view())))).result, "passed");
  assert.deepEqual(duplicateWriters(next.store), []);
});

test("a sealed candidate survives a crash and is not written again", async (t) => {
  const x = at(t, "node_service"); let calls = 0;
  const writer = () => { calls += 1; return { method: "supplied", changes: new Map(Object.entries(x.f.good)) }; }, dies = x.open({ writer, crash: (p) => { if (p === "after_sealing") throw new Error("died"); } });
  await assert.rejects(dies.tools.prepare(x.view()), /died/); dies.close();
  const files = await x.open({ writer }).tools.prepare(x.view());
  assert.equal(calls, 1); assert.deepEqual(files.map((f) => f.path), ["src/server.mjs", "test/regression.test.mjs"]);
});

test("a stop gives no lease", async (t) => {
  const x = at(t, "api_contract"), b = x.open({ stopped: () => "emergency_stop" });
  await assert.rejects(b.tools.prepare(x.view()), code("emergency_stop"));
  assert.equal(b.store.candidate("task.one.r0"), null);
});

test("only the sealed candidate can be verified", async (t) => {
  const x = at(t, "kv_cache"), b = x.open(), v = sealed(x.view(), await b.tools.prepare(x.view()));
  await assert.rejects(b.tools.verify({ ...v, patch_digest: "0".repeat(64), candidates: ["0".repeat(64)] }), /candidate_not_sealed/);
});

test("a changed dossier is found, also after a restart", async (t) => {
  const x = at(t, "kv_cache"), b = x.open(), dir = path.join(x.s.dir, "bench", "dossiers"), [file] = readdirSync(dir);
  assert.throws(() => b.save({ ...x.ready, dossier: { ...x.ready.dossier, status: "ready", person: [] } }), code("dossier_digest_mismatch"));
  writeFileSync(path.join(dir, file), readFileSync(path.join(dir, file), "utf8").replace("src/settings.mjs", "src/names.mjs"));
  await assert.rejects(b.tools.prepare(x.view()), code("dossier_digest_mismatch"));
});

test("a stopped dossier never becomes a task", (t) => {
  const s = setup(t, "node_service", { backlog: { state: "closed" } });
  assert.throws(() => taskFor(s.prepare(), { wf: "wf.one", at: "2026-01-05T08:00:00Z" }), code("dossier_not_ready"));
});

test("the writer gets no evaluation content, and the verifier still does", async (t) => {
  const s = setup(t, "kv_cache", { files: { "evaluation/answers.json": "[1]\n", "test/evaluation/key.mjs": "export const key = 1;\n" } }), ready = s.prepare(), clock = clockAt(); let given = null;
  const b = new Workbench({ dir: path.join(s.dir, "bench"), anchorDir: path.join(s.dir, "anchor"), clone: s.clone, actors, clock, writer: (x) => { given = x; return { method: "supplied", changes: new Map(Object.entries(FIXTURES.kv_cache.good)) }; } }); t.after(() => b.close()); b.save(ready);
  const v = viewOf(taskFor(ready, { wf: "wf.one", at: new Date(clock.now()).toISOString() }), "wf.one"); await b.tools.prepare(v);
  for (const map of [given.tree.files, given.tree.blobs, given.files]) assert.ok(map.size > 3 && ![...map.keys()].some((p) => p.includes("evaluation/")));
  assert.ok(b.dossier(v).tree.files.has("evaluation/answers.json"));
});
