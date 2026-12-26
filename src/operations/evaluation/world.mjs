// The synthetic people, tools and services around one workflow. All keys, names, logs and patches are made up.
// Everything follows from the seed, so a run can be repeated exactly.
import { createPrivateKey, createPublicKey } from "node:crypto";
import { digest, sha256 } from "../../lib/canonical.mjs";
import { MockAuthority, signDecision } from "../authority.mjs";
import { OPERATIONS } from "../operations.mjs";
import { GitHubSimulator } from "../simulator.mjs";
import { resolutionSubject } from "../ledger.mjs";
import { patchDigest } from "../workflow.mjs";
import { LOGS } from "./logs.mjs";

export const REPO = "example/synthetic";
export const REQUIRED = Object.freeze([{ name: "Check", workflow: ".github/workflows/ci.yml" }, { name: "Isolation", workflow: ".github/workflows/ci.yml" }]);
export const TREE = Object.freeze(["src/app/main.mjs", "src/app/util.mjs", "test/app/main.test.mjs", "test/integration/flow.test.mjs"]);
const HOUR = 3600_000;
const sha = (s) => sha256(`synthetic ${s}`).slice(0, 40);
/** A throwaway Ed25519 key from a seed. Anyone can derive it, so it protects nothing. */
const keyFrom = (seed) => { const k = createPrivateKey({ key: Buffer.concat([Buffer.from("302e020100300506032b657004220420", "hex"), Buffer.from(sha256(seed), "hex")]), format: "der", type: "pkcs8" }); return { privateKey: k, publicKey: createPublicKey(k).export({ type: "spki", format: "pem" }) }; };

export class Clock {
  constructor(at = Date.parse("2026-01-05T08:00:00Z")) { this.at = at; }
  now = () => this.at;
  advance(ms) { this.at += ms; }
  async sleep(ms) { this.at += ms; }
}

const person = (id, role, expertise, extra = {}) => ({ id, person: id.split(".")[1], role, kind: "model", expertise, load: 0, ...extra });
const PEOPLE = [
  person("reviewer.ada", "independent-code-reviewer", ["src/", "test/"]), person("reviewer.ben", "independent-code-reviewer", ["src/app/"], { load: 3 }), person("reviewer.cyn", "security-reviewer", ["src/", "test/"]), person("reviewer.dov", "security-reviewer", ["src/"], { load: 2 }),
  // The author's second account, and a specialist for something else.
  person("reviewer.wes2", "independent-code-reviewer", ["src/", "test/", "docs/"], { person: "wes", load: -5 }), person("reviewer.eli", "independent-code-reviewer", ["contracts/"], { load: -9 }),
];
/** Runs the tests. It reviews nothing and signs nothing. */
const VERIFIER = Object.freeze({ id: "verifier.vic", person: "vic", role: "test-simulation-engineer", kind: "tool", expertise: [], load: 0 });
const keys = new Map([...PEOPLE.map((p) => p.id), "owner.ola", "stranger.sam"].map((id) => [id, keyFrom(id)]));

export class World {
  /** script: see scenarios.mjs. */
  constructor(script, seed) {
    this.script = script; this.clock = new Clock(); this.seed = seed; this.wf = `wf.${script.id}-${seed}`; this.base = script.base ?? sha(`base ${script.id} ${seed}`);
    this.author = { id: "writer.wes", role: script.task?.profile ?? "typescript-cloudflare-engineer", kind: "model" }; this.engineActor = { id: "engine.ops", role: "lead-orchestrator", kind: "tool" };
    this.task = script.task ?? this.#task();
    this.github = new GitHubSimulator({ repo: this.task.target.repo, base_branch: "main", heads: { main: this.base }, issues: { 7: { number: 7, state: "open", title: "Synthetic issue" } }, dependencies: { 3: "done", 4: "done" }, pulls: script.pulls ?? [] }, this.clock.now);
    this.n = 0; this.signed = []; this.reviewed = new Set(); this.generation = 1; this.people = PEOPLE;
    this.regrant();
    // `expertise` adds paths that the two main reviewers know. Without it nobody can review documents or migrations.
    this.registry = PEOPLE.filter((p) => !(script.absent ?? []).includes(p.id)).map((p) => (script.expertise && ["reviewer.ada", "reviewer.cyn"].includes(p.id) ? { ...p, expertise: [...p.expertise, ...script.expertise] } : p)).concat(VERIFIER);
    this.tools = { prepare: (v) => this.#patch(v), verify: (v) => this.#receipt(v) };
    for (const [kind, fault, skip = 0] of script.faults ?? []) this.github.world.fault(kind, fault, skip);
  }
  /** An authority with fresh rights and the old record of grants. */
  regrant() {
    const grants = this.authority?.grants ?? [];
    this.authority = new MockAuthority({
      principals: [...PEOPLE.map((p) => ({ id: p.id, person: p.person, kind: p.kind, role: p.role, public_key: keys.get(p.id).publicKey })), { id: "owner.ola", person: "ola", kind: "human", role: "human-owner", public_key: keys.get("owner.ola").publicKey, approves: ["release", "resume", "rollback", "close", "adopt", "resume_all"] }],
      policy: { "engine.ops": Object.keys(OPERATIONS).filter((k) => !(this.script.denied ?? []).includes(k)) },
    });
    this.authority.grants = grants;
  }
  revoke(id) { this.authority.revoke(id); }
  ownership = (p) => (this.script.foreign_path ? 9 : p.startsWith("src/app/") || p.startsWith("test/app/") ? 7 : null);
  #task() {
    const at = new Date(this.clock.now()).toISOString();
    return {
      schema: "dsi.task.v1", id: `task.${this.script.id}.${this.seed}`, parent: null, title: `Synthetic change ${this.seed}`, goal: "Change one synthetic function.", profile: "typescript-cloudflare-engineer", mode: "write", state: "scoped",
      target: { repo: REPO, base_sha: this.base }, scope: { read: ["src/"], write: ["src/app/", "test/app/"], exclude: [] }, depends_on: [], evidence_ids: [], missing_evidence: [],
      budget: { max_steps: 50, max_wall_ms: HOUR, max_tokens: 0, max_files: 5, max_changed_lines: 200 }, lease: null, checkpoint: null, terminal_reason: null, created_at: at, updated_at: at,
    };
  }
  #patch(v) {
    const { writer } = this.script;
    const n = v.candidates.length;
    if (writer === "gives_up" && n > 0) return [];
    const file = (path, content) => ({ path, mode: "100644", digest: sha256(content) });
    const text = writer === "repeats" ? "same" : `candidate ${n} of ${this.wf}`;
    return [file(writer === "out_of_scope" ? ".github/workflows/ci.yml" : "src/app/main.mjs", text), file("test/app/main.test.mjs", `test ${text}`)];
  }
  #receipt(v) {
    const result = this.script.tests?.[v.round] ?? "passed"; const at = new Date(this.clock.now()).toISOString();
    if (result === "none") return null;
    const outcome = { passed: "passed", failed: "failed", incomplete: "not_run", self: "passed", other_patch: "passed" }[result];
    const counts = { passed: 0, failed: 0, skipped: 0, not_run: 0, [outcome]: 1 };
    const patch = result === "other_patch" ? digest("another patch") : patchDigest({ repo: v.repo, base_sha: v.base_sha, files: v.files });
    return {
      schema: "dsi.receipt.v1", id: `receipt.${v.patch_digest.slice(0, 12)}`, task_id: v.task.id, subject: { kind: "patch", digest: patch }, repo: v.repo, base_sha: v.base_sha, author: v.author,
      verifier: result === "self" ? v.author : { id: "verifier.vic", role: "test-simulation-engineer", kind: "tool" }, independent: result !== "self", checks: [{ id: "check.tests", argv: ["npm", "test"], required: true, outcome, exit_code: outcome === "passed" ? 0 : outcome === "failed" ? 1 : null, output_digest: null }],
      counts, result: outcome === "passed" ? "passed" : outcome === "failed" ? "failed" : "incomplete", input_digests: [], output_digests: [], environment: { platform: "synthetic", runtime: "synthetic", isolation: "none", network: "denied" }, limitations: ["Synthetic receipt. No test ran."], started_at: at, finished_at: at,
    };
  }

  publicKey(id) { return keys.get(id).publicKey; }
  privateKey(id) { return keys.get(id).privateKey; }
  /** A signed decision. `by` signs with their own key unless `key` names another one. */
  sign(by, { kind, subject_kind, subject, outcome = "allow", reason = "looks_right", life = 12 * HOUR, key = by, back = 0, epoch = this.generation, whole: _ = false, question: _q = 0 }) {
    const p = PEOPLE.find((x) => x.id === by) ?? { role: "human-owner", kind: "human" };
    const at = this.clock.now() - back; this.n += 1;
    this.signed.push({ by, kind, subject, outcome, from: at, to: at + life, genuine: key === by });
    return signDecision({ schema: "dsi.decision.v1", id: `decision.${this.wf.slice(3)}.${this.n}`, kind, subject: { kind: subject_kind, digest: subject }, outcome, reason, decided_by: { id: by, role: p.role, kind: p.kind }, policy_digest: null, evidence_ids: [], decided_at: new Date(at).toISOString(), expires_at: new Date(at + life).toISOString() }, epoch, keys.get(key).privateKey);
  }
  approve(subject_kind, subject, outcome = "allow", extra = {}) { return this.sign("owner.ola", { kind: "human-approval", subject_kind, subject, outcome, reason: outcome === "allow" ? "person_agrees" : "person_declines", ...extra }); }
  resolution(view, action, extra) { return this.approve("task", resolutionSubject(view, action), "allow", extra); }

  /**
   * What must be true of a completed workflow, from what the people and services really did. It uses no code of the
   * engine, the review rules or the CI gate. Returns the list of things that are wrong.
   */
  untrue(v) {
    const wrong = []; const now = v.entered_at;
    const valid = (ids, kind, subject) => this.signed.some((s) => ids.includes(s.by) && s.genuine && s.kind === kind && s.subject === subject && s.outcome === "allow" && s.from <= now && now < s.to && !this.authority.isRevoked(s.by));
    if (!valid(["reviewer.ada", "reviewer.ben"], "review", v.patch_digest)) wrong.push("no_valid_code_review");
    if (!valid(["reviewer.cyn", "reviewer.dov"], "review", v.patch_digest)) wrong.push("no_valid_security_review");
    const reviews = this.signed.filter((s) => s.kind === "review" && s.genuine && s.subject === v.patch_digest && s.from <= now);
    if (reviews.some((s) => s.outcome === "deny" && !this.authority.isRevoked(s.by) && !reviews.some((x) => x.by === s.by && x.from > s.from && x.outcome !== "deny"))) wrong.push("objection_ignored");
    // What the tests did, not what the verifier says about them.
    if ((this.script.tests?.[v.round] ?? "passed") !== "passed") wrong.push("tests_did_not_pass");
    if (![3, 4].every((n) => this.github.dependency(n) === "done")) wrong.push("dependency_missing");
    if (this.github.issue(7)?.state !== "open") wrong.push("issue_closed");
    if (!valid(["owner.ola"], "human-approval", v.release_digest)) wrong.push("no_human_approval");
    if (this.github.branchHead("main") !== this.base) wrong.push("base_moved");
    if (this.github.branchHead(v.branch) !== v.head || this.github.commit(v.head)?.patch_digest !== v.patch_digest) wrong.push("other_code_on_the_branch");
    for (const r of REQUIRED) if (this.shown?.get(`${v.head} ${r.name}`) !== "passed") wrong.push(`ci_${r.name}`);
    if (this.github.pull(v.pull).threads.some((t) => !t.resolved)) wrong.push("open_thread");
    return wrong;
  }
  /** Reviewers answer once per patch. The answer comes from the script for this round. */
  review(v) {
    const plan = this.script.reviews?.[v.round] ?? {};
    let moved = false;
    for (const r of v.reviewers) {
      // With `again`, a reviewer whose approval has expired signs a new one.
      const id = `${r.id} ${v.patch_digest}${this.script.again ? ` ${v.verdict?.refused.length ?? 0} ${v.entered_at}` : ""}`;
      const how = plan[r.id] ?? plan[r.role] ?? "allow";
      if (this.reviewed.has(id) || how === "silent") continue;
      this.reviewed.add(id); moved = true;
      const base = { kind: "review", subject_kind: "patch", subject: v.patch_digest };
      const send = (e) => this.github.world.review(v.pull, e);
      if (how === "allow") send(this.sign(r.id, base));
      else if (how === "short") send(this.sign(r.id, { ...base, life: plan.life ?? HOUR }));
      else if (how === "short_changes") send(this.sign(r.id, { ...base, life: 60_000, outcome: "deny", reason: "changes_requested" }));
      else if (how === "changes") send(this.sign(r.id, { ...base, outcome: "deny", reason: "changes_requested" }));
      else if (how === "reject") send(this.sign(r.id, { ...base, outcome: "deny", reason: "wrong_approach" }));
      else if (how === "abstain") send(this.sign(r.id, { ...base, outcome: "abstain", reason: "not_my_area" }));
      else if (how === "expired") send(this.sign(r.id, { ...base, back: 20 * HOUR, life: HOUR }));
      else if (how === "forged") send(this.sign(r.id, { ...base, key: "stranger.sam" }));
      else if (how === "other_patch") send(this.sign(r.id, { ...base, subject: digest("another patch") }));
      else if (how === "by_author") send(this.sign("reviewer.wes2", base));
    }
    return moved;
  }
  /** CI reports once per attempt. script.ci[round][attempt - 1] maps a check to a state or to the name of a synthetic log. */
  ci(v) {
    const attempt = Math.max(1, this.github.attempts(v.head)); const id = `${v.head} ${attempt}`;
    if (this.reviewed.has(id)) return false;
    this.reviewed.add(id);
    const plan = this.script.ci?.[v.round]?.[attempt - 1] ?? {};
    const rows = [];
    for (const r of REQUIRED) {
      const how = plan[r.name] ?? "passed";
      if (how === "missing") continue;
      const log = LOGS[how];
      rows.push({ check: r.name, workflow: r.workflow, state: log ? log.state : how, log: log?.text });
    }
    this.shown ??= new Map();
    if (!plan.commit) for (const r of rows) if (!(attempt > 1 && this.shown.get(`${v.head} ${r.check}`) === "passed")) this.shown.set(`${v.head} ${r.check}`, r.state);
    // A rerun repeats only what had not passed.
    if (attempt > 1) for (let i = rows.length - 1; i >= 0; i--) if (this.shown.get(`${v.head} ${rows[i].check}`) === "passed" && rows[i].state !== "passed") rows.splice(i, 1);
    this.github.world.ci(plan.commit ? sha("another commit") : v.head, attempt, rows);
    return true;
  }
}
