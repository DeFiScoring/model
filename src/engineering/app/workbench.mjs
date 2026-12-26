// The writer and the verifier behind the lifecycle (#51). Every candidate is made under a lease of the scheduler (#16), sealed there
// and verified from Git objects. One digest names the patch in the scheduler, the lifecycle, the receipt and every review.
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { assertContract } from "../../contracts/index.mjs";
import { compare, digest, pretty, sha256 } from "../../lib/canonical.mjs";
import { DsiError, fail } from "../../lib/errors.mjs";
import { buildIndex } from "../../index/index.mjs";
import { Escalation } from "../../operations/executor.mjs";
import { patchDigest } from "../../operations/workflow.mjs";
import { profileFor } from "../../orchestration/profiles.mjs";
import { leaseWhenFree } from "../../orchestration/queue.mjs";
import { TaskStore } from "../../orchestration/store.mjs";
import { propose } from "../generate.mjs";
import { makePatch, patchProblems, patched, wholeChange } from "../patch.mjs";
import { environment, readTree } from "../replica.mjs";
import { writerFiles, writerView } from "../restricted.mjs";
import { securityReview, selectTests, verifyPatch } from "../review.mjs";
import { referenceProblems } from "./documents.mjs";
import { completion, family } from "./families.mjs";
import { inspect, STRUCTURE } from "./inspect.mjs";
import { DOSSIER } from "./intake.mjs";
import { behaviour } from "./behaviour.mjs";
import { migrationOnRows, stable, unnoticed } from "./probes.mjs";

/** Starts a limitation of the receipt that asks a reviewer something. The bundle lists these on their own. */
export const QUESTION = "Question for the reviewers: ";
export const TTL_MS = 5 * 60_000;
export const filesOf = (patch) => patch.files.map((f) => ({ path: f.path, mode: f.mode, digest: sha256(f.after) }));
/** The scheduler seals the patch under the same digest that the lifecycle and the reviewers use. */
export const sealOf = (patch) => patchDigest({ repo: patch.repo, base_sha: patch.base_sha, files: filesOf(patch) });

/** Task of the lifecycle for a ready dossier. The budget comes from the family, not from the request. Without max_tokens no model can write. */
export function taskFor({ dossier, digest: d }, { wf, at, max_tokens = 0 }) {
  if (dossier.schema !== DOSSIER || dossier.status !== "ready") fail("refused", "dossier_not_ready");
  const f = family(dossier.request.family);
  return assertContract("task", {
    schema: "dsi.task.v1", id: `task.${wf.slice(3)}`, parent: null, title: dossier.issue.title.slice(0, 200) || "Untitled", goal: `${f.label}: meet the acceptance criteria of issue ${dossier.issue.number}.`, profile: profileFor(f.work, "write"), mode: "write", state: "scoped",
    target: { repo: dossier.repo, base_sha: dossier.base_sha }, scope: { read: [...new Set([...dossier.request.write, ...dossier.request.targets.map((t) => t.split("#")[0])])].sort(compare), write: dossier.request.write, exclude: [] }, depends_on: [], evidence_ids: [`dossier.${d}`], missing_evidence: [],
    budget: { max_steps: 50, max_wall_ms: 3600_000, max_tokens, ...f.limits }, lease: null, checkpoint: null, terminal_reason: null, created_at: at, updated_at: at,
  });
}

/** Deterministic search for a small repair (#17). It has no method when an edit fits the test but nothing shows that it is meant. */
export const searchWriter = ({ dossier, tree, good, files, budget, scope }) => {
  const { target, known, suspects, test_file: testFile } = dossier.reproduction;
  return propose({ name: dossier.repo, tree: { ...tree, files }, good, testFile, target: { ...target, base: known }, suspects, scope, budget });
};
/** Takes candidates that a person or an agent wrote, one for each round. They are checked like any other. */
export const proposals = (list) => ({ round }) => (list[round] ? { method: "supplied", changes: new Map(Object.entries(list[round])) } : null);

export class Workbench {
  #store; #dir; #cache = new Map();
  /**
   * actors: { lead, writer, verifier, security }. writer(context) → { method, changes: Map path → text } or null.
   * The writer can be asynchronous. It gets copies, and no clone, verifier or later result. `generation` in its result is sealed with the candidate.
   * stopped() → null or a code. It is asked before every lease. crash(point, kind) imitates a dying process in tests.
   */
  constructor({ dir, anchorDir, clone, actors, writer = searchWriter, clock, stopped = () => null, crash = () => {}, waitMs = 30_000 }) {
    const ids = Object.values(actors).map((a) => a.id); if (new Set(ids).size !== ids.length) fail("refused", "writer_and_verifier_must_differ");
    Object.assign(this, { clone, actors, writer, clock, stopped, crash, waitMs }); this.#dir = path.join(dir, "dossiers");
    for (const d of [this.#dir, anchorDir]) mkdirSync(d, { recursive: true, mode: 0o700 });
    this.#store = new TaskStore(path.join(dir, "tasks.sqlite"), { anchor: path.join(anchorDir, "tasks-anchor.json"), digestOf: sealOf });
    this.tools = { prepare: (v) => this.#prepare(v), verify: (v) => this.#verify(v) };
  }
  close() { this.#store.close(); }
  get store() { return this.#store; }
  #iso = () => new Date(this.clock.now()).toISOString();

  /** Kept under its own digest, so a new process goes on with exactly the same facts. */
  save({ dossier, digest: d }) { if (digest(dossier) !== d) fail("drift", "dossier_digest_mismatch"); const file = path.join(this.#dir, `${d}.json`); writeFileSync(`${file}.tmp`, pretty(dossier), { mode: 0o600 }); renameSync(`${file}.tmp`, file); return d; }
  dossier(v) {
    const d = v.task.evidence_ids[0]?.slice("dossier.".length) ?? fail("refused", "dossier_missing");
    if (!this.#cache.has(d)) {
      let x; try { x = JSON.parse(readFileSync(path.join(this.#dir, `${d}.json`), "utf8")); } catch { fail("unavailable", "dossier_missing"); }
      if (digest(x) !== d) fail("drift", "dossier_digest_mismatch");
      const good = x.request.good ? readTree(this.clone, x.request.good) : null, tree = readTree(this.clone, x.base_sha), { path: p, content } = x.request.test ?? {};
      this.#cache.set(d, { dossier: x, tree, good, files: content ? new Map([...tree.files, [p, content]]) : tree.files });
    }
    return this.#cache.get(d);
  }
  #id(v, round) { return `${v.task.id}.r${round}`; }
  #round(v) { return v.candidates.lastIndexOf(v.patch_digest); }
  patch(v, round = this.#round(v)) { return round < 0 ? null : this.#store.candidate(this.#id(v, round))?.body ?? null; }

  /** How the current candidate was made: { method, generation? }. */
  origin(v, round = this.#round(v)) { return round < 0 ? null : this.#store.candidate(this.#id(v, round))?.context ?? null; }

  async #prepare(v) {
    const s = this.#store, round = v.candidates.length, id = this.#id(v, round), { lead, writer: actor } = this.actors, now = () => this.#iso();
    if (!s.list().some((t) => t.id === id)) s.propose({ ...v.task, id, state: "proposed", title: `${v.task.title.slice(0, 180)} (round ${round + 1})`, created_at: now(), updated_at: now() }, lead, now());
    if (s.get(id).state === "proposed") s.accept(id, lead, now());
    s.sweep(now());
    if (!s.candidate(id)) {
      const { state } = s.get(id);
      if (state === "awaiting_human" || state === "expired") throw new Escalation(`writer_${state === "expired" ? "ran_out_of_time" : "needs_a_person"}`);
      if (state !== "scoped") fail("unavailable", "writer_is_active", "its lease has not expired");
      // One worktree for each workflow. Overlapping work of other workflows waits as well, because their files overlap.
      const { fencing_token: token } = await leaseWhenFree(s, id, { worktree: `replica.${v.id.slice(3)}`, actor, ttlMs: TTL_MS, waitMs: this.waitMs, clock: now, stopped: this.stopped });
      s.start(id, actor, now(), token);
      try { await this.#write(v, id, round, token); } catch (e) {
        // A known refusal gives the lease back. After anything else it has to expire, because nobody knows what is still running.
        if (e instanceof Escalation) s.cancel(id, lead, now()); else if (e instanceof DsiError) s.release(id, actor, token, now());
        throw e;
      }
    }
    return filesOf(s.candidate(id).body);
  }
  async #write(v, id, round, token) {
    const { dossier, tree, good, files } = this.dossier(v), task = this.#store.get(id), { test } = dossier.request;
    this.crash("while_writing", "writer");
    const feedback = { receipt: v.receipt && { result: v.receipt.result, failed: v.receipt.checks.filter((c) => c.outcome !== "passed").map((c) => c.id) }, objections: v.verdict?.objections ?? [], ci: v.analysis && { kind: v.analysis.kind } };
    // Copies: a writer cannot change the facts that the verifier uses later.
    const made = await this.writer({ ...structuredClone({ dossier, tree: writerView(tree), good: writerView(good), files: writerFiles(files), round, feedback, budget: task.budget, scope: task.scope }), task_id: id });
    const why = this.stopped(); if (why) fail("refused", why);
    if (made?.method === null) throw new Escalation("writer_is_not_sure");
    if (!made?.changes?.size) throw new Escalation("writer_has_no_candidate");
    // The regression test comes from the request. A writer that changes it changes the question.
    if (test?.content && made.changes.has(test.path) && made.changes.get(test.path) !== test.content) throw new Escalation("candidate_edit_to_verifier");
    let patch; try { patch = makePatch({ repo: dossier.repo, base: dossier.base_sha, tree, changes: new Map([...made.changes, ...(test?.content ? [[test.path, test.content]] : [])]) }); } catch (e) { if (e instanceof DsiError && e.code.startsWith("patch_")) throw new Escalation(`candidate_${e.code.slice(6)}`); throw e; }
    const bad = patchProblems(patch, task, tree);
    if (bad.length) throw new Escalation(`candidate_${bad[0]}`);
    this.#store.submit(id, this.actors.writer, token, patch, this.#iso(), { method: made.method, ...(made.generation ? { generation: made.generation } : {}) });
    this.crash("after_sealing", "writer");
  }

  async #verify(v) {
    const s = this.#store, round = this.#round(v), id = this.#id(v, round), sealed = s.candidate(id);
    if (!sealed || sealed.digest !== v.patch_digest) throw new Escalation("candidate_not_sealed");
    const named = (r) => ({ ...r, id: `receipt.${v.patch_digest.slice(0, 16)}`, task_id: v.task.id });
    const old = s.reviews(id).find((r) => r.kind === "verification");
    let receipt = old?.receipt;
    if (!old) {
      const made = this.#check(v, id, sealed.body); receipt = made.receipt;
      if (s.get(id).state === "running") s.review(id, "verification", { decision: made.decision, receipt }, this.#iso());
      this.crash("after_verification", "verify");
    }
    if (s.get(id).state === "running") s.review(id, "security", { decision: this.#security(id, sealed.body, v.patch_digest).decision }, this.#iso());
    // A failed round ends here. The next candidate gets its own task.
    if (s.get(id).state !== "verified") s.cancel(id, this.actors.lead, this.#iso());
    return named(receipt);
  }
  #security(id, patch, sealed) { return securityReview({ repo: this.clone, task: this.#store.get(id), patch, sealed, reviewer: this.actors.security, clock: this.#iso }); }

  /** One receipt with everything that was checked: the repair, each required case, the rules of the family and the security scan. */
  #check(v, id, patch) {
    const { dossier, tree } = this.dossier(v), { request, reproduction } = dossier, f = family(request.family), task = this.#store.get(id), sealed = v.patch_digest, { writer: author, verifier } = this.actors;
    const add = (name, ok) => ({ id: `check.${name.replaceAll("_", "-")}`, argv: null, required: true, outcome: ok ? "passed" : "failed", exit_code: null, output_digest: null });
    let base, checks, rows = null;
    if (f.cases.length) {
      if (!this.#cache.has("index")) this.#cache.set("index", buildIndex({ repo: this.clone, name: dossier.repo, rev: dossier.base_sha }).index);
      base = verifyPatch({ repo: this.clone, task, patch, sealed, index: this.#cache.get("index"), target: reproduction.target, author, verifier, clock: this.#iso });
      checks = f.cases.map((c) => { const rows = base.target.filter((t) => t.name === request.cases[c]); return add(`case-${c}`, rows.length > 0 && rows.every((t) => t.state === "passed")); });
    } else {
      const started = this.#iso(), after = patched(tree, patch), bad = patchProblems(patch, task, tree), left = request.targets.map((t) => t.split("#")[0]).flatMap((p) => referenceProblems(after, p));
      checks = [add("patch-limits", !bad.length), add("fails-before", reproduction.references.length > 0), add("passes-after", !left.length)];
      base = { receipt: { schema: "dsi.receipt.v1", id: "", task_id: id, subject: { kind: "patch", digest: sealed }, repo: dossier.repo, base_sha: dossier.base_sha, author, verifier, independent: true, checks: [], input_digests: [sealed], output_digests: [], environment: environment(), limitations: ["No test ran. References were compared with the files of the revision."], started_at: started } };
    }
    // What a reader would ask about this change. A refusal fails the patch, and a question goes to the reviewers.
    const found = inspect({ family: request.family, inputs: request.inputs ?? {}, patch, tree, test: request.test?.content ? { path: request.test.path, text: request.test.content } : null }), ask = (x) => `${QUESTION}${x.path ? `${x.path}${x.line ? `:${x.line}` : ""}: ` : ""}${x.text}`;
    if (f.cases.length) {
      checks.push(...["syntax", ...STRUCTURE].map((id) => add(`structure-${id}`, !found.some((x) => x.id === id && x.level === "refuse"))));
      if (request.family === "d1_migration") { const m = rows = migrationOnRows({ tree, patch }); found.push(...m.findings); if (m.status !== "not_run") checks.push(add("migration-on-rows", m.status === "passed")); }
      if (![...base.receipt.checks, ...checks].some((c) => c.outcome === "failed")) {
        const file = reproduction.target.file, run = { name: dossier.repo, tree, patch, tests: [file, ...selectTests(this.#cache.get("index"), tree, patch, file).affected.slice(0, 4)] };
        checks.push(add("same-result-each-time", stable({ name: dossier.repo, files: patched(tree, patch), testFile: file })));
        found.push(...behaviour(run).found);
        const { found: idle, not_checked } = unnoticed(run); found.push(...idle.map((h) => ({ ...h, text: "No test notices when this part of the change is taken out. Is it needed, and is it right?" })), ...(not_checked ? [{ text: `${not_checked} parts of the change were not taken out one by one.` }] : []));
      }
    }
    // The receipt has room for 64. What does not fit is counted, so that nobody takes the list for complete.
    // The first one is always there. The others help a reader to find the right place, and none of them is a guarantee.
    found.unshift({ text: wholeChange({ patch, edges: this.#cache.get("index")?.edges }) });
    const room = 60 - base.receipt.limitations.length, asked = [...new Set(found.map((x) => ask(x).slice(0, 500)))];
    base.receipt.limitations = [...base.receipt.limitations.slice(0, 60), ...asked.slice(0, Math.max(0, room)), ...(asked.length > room ? [`${QUESTION}There are ${asked.length - Math.max(0, room)} more findings that are not listed.`] : [])];
    checks.push(...completion(request.family, { tree, patch, rows }).map((c) => add(`rule-${c.id}`, c.passed)), add("security-scan", !this.#security(id, patch, sealed).findings.length));
    const all = [...base.receipt.checks, ...checks], counts = { passed: 0, failed: 0, skipped: 0, not_run: 0 }; for (const c of all) counts[c.outcome]++;
    const result = counts.failed ? "failed" : counts.not_run || counts.skipped ? "incomplete" : "passed", at = this.#iso();
    const receipt = assertContract("receipt", { ...base.receipt, id: `receipt.${sealed.slice(0, 16)}`, checks: all, counts, result, finished_at: at });
    const decision = assertContract("decision", { schema: "dsi.decision.v1", id: `decision.verification.${sealed.slice(0, 12)}`, kind: "review", subject: { kind: "patch", digest: sealed }, outcome: result === "passed" ? "allow" : result === "failed" ? "deny" : "abstain", reason: result === "passed" ? "checks_passed" : "checks_not_passed", decided_by: verifier, policy_digest: null, evidence_ids: [], decided_at: at, expires_at: new Date(Date.parse(at) + 86_400_000).toISOString() });
    return { receipt, decision };
  }

  /** What the lifecycle needs from this work besides the tools. */
  engineOptions(v) {
    const { dossier, tree } = this.dossier(v), undo = dossier.request.inputs?.undo;
    return { tools: this.tools, tree: [...tree.files.keys()].sort(compare), notes: { limitations: dossier.person.map((p) => `A person must do this: ${p}`), ...(undo ? { migration_plan: { reversible: true, steps: undo }, rollback: undo } : {}) } };
  }
}
