// An in-memory GitHub for one repository. It opens no connection and has no code that could.
//
// It is as unhelpful as the real service: it knows no idempotency keys, so a repeated comment is a second comment,
// a lost reply looks like a timeout, and a request that timed out can still arrive later. It counts every change in
// `effects`, including the ones that the caller never hears about. The audit compares that list with the ledger.
import { fail } from "../lib/errors.mjs";
import { digest } from "../lib/canonical.mjs";
import { OPERATIONS } from "./operations.mjs";

/** definite: the change certainly did not happen. Otherwise nobody knows. */
export class TransportError extends Error {
  constructor(code, { definite, retry = false }) { super(code); this.name = "TransportError"; this.code = code; this.definite = definite; this.retry = retry; }
}
const no = (code) => { throw new TransportError(code, { definite: true }); };
export const FAULTS = Object.freeze(["server_error", "rate_limited", "forbidden", "timeout_lost", "timeout_done", "timeout_late"]);
export const LATE_MS = 90_000;

export class GitHubSimulator {
  kind = "simulation"; effects = []; repeats = []; refused = []; reads = 0;
  #now; #refs; #protected; #late = []; #faults = []; #pulls = []; #releases = []; #commits = new Map(); #runs = []; #logs = new Map(); #deps; #issues; #reviews = []; #ids = 0;
  /** snapshot: a recorded or synthetic state { repo, base_branch, heads, issues, dependencies, pulls }. */
  constructor(snapshot, now) {
    const s = structuredClone(snapshot);
    this.repo = s.repo; this.base_branch = s.base_branch; this.#now = now;
    this.#refs = new Map(Object.entries(s.heads)); this.#protected = new Set(Object.keys(s.heads));
    this.#issues = s.issues; this.#deps = s.dependencies ?? {}; this.#pulls = (s.pulls ?? []).map((p) => ({ by: "someone.else", state: "open", comments: [], threads: [], reviewers: [], ...p }));
  }

  // --- what the lifecycle may read
  #read(fn) { this.#deliver(); this.reads += 1; return structuredClone(fn()); }
  branchHead(b) { return this.#read(() => this.#refs.get(b) ?? null); }
  issue(n) { return this.#read(() => this.#issues[n] ?? null); }
  dependency(n) { return this.#read(() => this.#deps[n] ?? "missing"); }
  commit(sha) { return this.#read(() => this.#commits.get(sha) ?? null); }
  pull(n) { return this.#read(() => this.#pulls.find((p) => p.number === n) ?? null); }
  openPulls() { return this.#read(() => this.#pulls.filter((p) => p.state === "open")); }
  pullsByBranch(b) { return this.#read(() => this.#pulls.filter((p) => p.branch === b)); }
  releases() { return this.#read(() => this.#releases); }
  reviews(n) { return this.#read(() => this.#reviews.filter((r) => r.pull === n).map((r) => r.envelope)); }
  log(sha, workflow, check, attempt) { return this.#read(() => this.#logs.get(`${sha} ${workflow} ${check} ${attempt}`) ?? null); }
  attempts(sha) { return this.#read(() => this.#runs.filter((r) => r.sha === sha).reduce((m, r) => Math.max(m, r.attempt), 0)); }
  /** The verdict shape of the GitHub connector (#38). */
  checks(sha, required) {
    return this.#read(() => {
      const mine = this.#runs.filter((r) => r.sha === sha);
      const last = mine.reduce((m, r) => Math.max(m, r.attempt), 0);
      const checks = required.map(({ name, workflow }) => {
        const hits = mine.filter((r) => r.check === name && r.workflow === workflow).sort((a, b) => b.attempt - a.attempt);
        const h = hits[0];
        // A check that passed is carried over by a rerun of the failed ones. Anything else must come from the latest attempt.
        if (!h || (h.attempt < last && h.state !== "passed")) return { name, workflow, state: "missing", run_id: null, attempt: null, reason: "no_run", rerun: last > 1 };
        return { name, workflow, state: h.state, run_id: 1, attempt: h.attempt, reason: h.state, rerun: last > 1 };
      });
      const states = checks.map((c) => c.state);
      const mixed = [...new Set(mine.filter((a) => a.state === "failed" && mine.some((b) => b.check === a.check && b.workflow === a.workflow && b.state === "passed")).map((a) => a.check))].sort();
      return { sha, event: "pull_request", result: states.includes("failed") ? "failed" : states.length && states.every((x) => x === "passed") ? "passed" : "incomplete", checks, attempts: mine.map((r) => ({ workflow: r.workflow, event: "pull_request", run_id: 1, run_number: 1, attempt: r.attempt, check: r.check, state: r.state })), mixed_outcomes: mixed, gaps: [] };
    });
  }
  /** Every live object of this account whose text or name says that this workflow made it. A marker alone can be copied. */
  traces(workflow, prefix, by) {
    return this.#read(() => {
      const has = (x) => x.by === by && typeof x.body === "string" && x.body.includes(`dsi-operation: ${workflow} `);
      return {
        branches: [...this.#refs.keys()].filter((b) => b.startsWith(prefix)), pulls: this.#pulls.filter((p) => p.state === "open" && (has(p) || (p.by === by && p.branch.startsWith(prefix)))).map((p) => p.number),
        releases: this.#releases.filter((r) => has(r)).map((r) => r.id), comments: this.#pulls.flatMap((p) => p.comments.filter((c) => has(c)).map((c) => c.id)),
      };
    });
  }

  // --- the only way to change anything
  /** request: { kind, args, by, key, workflow }. `key` is for the record of effects. It does not stop a repeat. */
  async send(request) {
    this.#deliver();
    const { kind, args } = structuredClone(request);
    const at = this.#now();
    if (!Object.hasOwn(OPERATIONS, kind)) { this.refused.push({ kind: String(kind).slice(0, 64), at }); no("operation_disabled"); }
    const i = this.#faults.findIndex((f) => f.kind === kind && f.skip-- <= 0);
    const fault = i < 0 ? null : this.#faults.splice(i, 1)[0].fault;
    const land = () => {
      const { changed = true, ...result } = this[`_${kind}`](args, request);
      // Only a change is an effect. A repeat that changed nothing is listed apart.
      const list = changed ? this.effects : this.repeats;
      list.push({ n: list.length + 1, kind, key: request.key ?? null, workflow: request.workflow ?? null, by: request.by ?? null, sent_at: at, at: this.#now(), target: result.target });
      return structuredClone(result);
    };
    if (fault === "server_error") throw new TransportError("server_error", { definite: true, retry: true });
    if (fault === "rate_limited") throw new TransportError("rate_limited", { definite: true, retry: true });
    if (fault === "forbidden") no("forbidden");
    if (fault === "timeout_lost") throw new TransportError("timeout", { definite: false });
    if (fault === "timeout_late") { this.#late.push({ due: at + LATE_MS, land }); throw new TransportError("timeout", { definite: false }); }
    const out = land();
    if (fault === "timeout_done") throw new TransportError("connection_lost", { definite: false });
    return out;
  }
  #deliver() {
    const due = this.#late.filter((l) => l.due <= this.#now());
    this.#late = this.#late.filter((l) => l.due > this.#now());
    for (const l of due) try { l.land(); } catch (e) { if (!(e instanceof TransportError)) throw e; }
  }

  _create_branch({ branch, sha }) {
    if (this.#refs.has(branch)) no("reference_exists");
    if (sha !== this.#refs.get(this.base_branch)) no("unknown_commit");
    this.#refs.set(branch, sha); return { target: `branch:${branch}` };
  }
  _push_commit({ branch, expected_head, sha, patch_digest, files }, { workflow }) {
    if (this.#protected.has(branch)) no("protected_branch");
    if (!this.#refs.has(branch)) no("unknown_branch");
    // No force: the new commit must sit directly on the head that the caller saw.
    if (this.#refs.get(branch) !== expected_head) no("non_fast_forward");
    this.#commits.set(sha, { sha, parent: expected_head, patch_digest, files, workflow }); this.#refs.set(branch, sha);
    return { target: `commit:${sha}` };
  }
  _create_draft_pull({ branch, base, title, body }, { by }) {
    if (!this.#refs.has(branch)) no("unknown_branch");
    if (this.#pulls.some((p) => p.branch === branch && p.state === "open")) no("pull_request_exists");
    const number = this.#pulls.reduce((m, p) => Math.max(m, p.number), 100) + 1;
    this.#pulls.push({ number, by, branch, base, title, body, draft: true, state: "open", reviewers: [], comments: [], threads: [], paths: [] });
    return { target: `pull:${number}`, number };
  }
  #open(n) { return this.#pulls.find((p) => p.number === n && p.state === "open") ?? no("pull_request_not_open"); }
  _request_reviewers({ pull, reviewers }) { const p = this.#open(pull); const changed = !reviewers.every((r) => p.reviewers.includes(r)); p.reviewers = [...new Set([...p.reviewers, ...reviewers])]; return { target: `reviewers:${pull}`, changed }; }
  _create_comment({ pull, body }, { by }) { const p = this.#open(pull); const id = ++this.#ids; p.comments.push({ id, by, body }); return { target: `comment:${id}` }; }
  _rerun_checks({ sha }) {
    const mine = this.#runs.filter((r) => r.sha === sha);
    if (!mine.length) no("nothing_to_rerun");
    if (mine.some((r) => r.state === "pending")) no("already_running");
    const attempt = mine.reduce((m, r) => Math.max(m, r.attempt), 0) + 1;
    for (const r of [...mine]) if (r.attempt === attempt - 1 && r.state !== "passed") this.#runs.push({ ...r, attempt, state: "pending" });
    return { target: `rerun:${sha}:${attempt}`, attempt };
  }
  _create_draft_release({ tag, sha, body }, { by }) { const id = ++this.#ids; this.#releases.push({ id, by, tag, sha, body, draft: true }); return { target: `release:${id}`, id }; }
  _delete_draft_release({ release }) { const changed = this.#releases.some((r) => r.id === release); this.#releases = this.#releases.filter((r) => r.id !== release); return { target: `release:${release}`, changed }; }
  _close_pull({ pull }) { const p = this.#pulls.find((x) => x.number === pull) ?? no("unknown_pull_request"); const changed = p.state === "open"; p.state = "closed"; return { target: `pull:${pull}`, changed }; }
  _delete_branch({ branch, expected_head }) {
    if (this.#protected.has(branch)) no("protected_branch");
    if (!this.#refs.has(branch)) no("unknown_branch");
    if (this.#refs.get(branch) !== expected_head) no("non_fast_forward");
    this.#refs.delete(branch); return { target: `branch:${branch}` };
  }

  // --- what the world does. The lifecycle has no reference to these.
  world = Object.freeze({
    fault: (kind, fault, skip = 0) => { if (!FAULTS.includes(fault)) fail("usage", "unknown_fault"); this.#faults.push({ kind, fault, skip }); },
    unusedFaults: () => this.#faults.length,
    move: (branch, sha) => this.#refs.set(branch, sha),
    remove: (branch) => this.#refs.delete(branch),
    setIssue: (n, v) => { this.#issues[n] = v; },
    setDependency: (n, v) => { if (v === null) delete this.#deps[n]; else this.#deps[n] = v; },
    addPull: (p) => this.#pulls.push({ by: "someone.else", state: "open", comments: [], threads: [], reviewers: [], body: "", ...p }),
    review: (pull, envelope) => this.#reviews.push({ pull, envelope: structuredClone(envelope) }),
    thread: (pull, id, resolved) => { const p = this.#pulls.find((x) => x.number === pull); const t = p.threads.find((x) => x.id === id); if (t) t.resolved = resolved; else p.threads.push({ id, resolved }); },
    /** results: [{ check, workflow, state, log }] for one attempt of one commit. */
    ci: (sha, attempt, results) => { for (const r of results) { this.#runs = this.#runs.filter((x) => !(x.sha === sha && x.attempt === attempt && x.check === r.check && x.workflow === r.workflow)); this.#runs.push({ sha, attempt, check: r.check, workflow: r.workflow, state: r.state }); if (r.log) this.#logs.set(`${sha} ${r.workflow} ${r.check} ${attempt}`, r.log); } },
    release: (r) => this.#releases.push({ id: ++this.#ids, by: "someone.else", draft: true, ...r }),
    digest: () => digest({ refs: Object.fromEntries(this.#refs), pulls: this.#pulls, releases: this.#releases }),
  });
}
