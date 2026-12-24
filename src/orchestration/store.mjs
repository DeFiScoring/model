// Durable task state. Every change is one SQLite transaction, so a crash leaves the state before or after it.
// The store decides who may write and when. It runs no task, model or command.
import { DatabaseSync } from "node:sqlite";
import { canonical, digest, sha256 } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { TERMINAL_STATES, assertContract, decisionAllows, inScope, problems, utcMillis } from "../contracts/index.mjs";
import { PROFILES, mayReview } from "./profiles.mjs";

const SCHEMA = `
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, doc TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, not_before INTEGER NOT NULL DEFAULT 0, started_ms INTEGER, runner TEXT, candidate TEXT, candidate_body TEXT, comparison TEXT) STRICT;
CREATE TABLE IF NOT EXISTS fences (worktree TEXT PRIMARY KEY, token INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS locks (task_id TEXT PRIMARY KEY, worktree TEXT NOT NULL UNIQUE) STRICT;
CREATE TABLE IF NOT EXISTS authors (task_id TEXT NOT NULL, actor TEXT NOT NULL, PRIMARY KEY (task_id, actor)) STRICT;
CREATE TABLE IF NOT EXISTS effects (task_id TEXT NOT NULL, key TEXT NOT NULL, input TEXT NOT NULL, token INTEGER NOT NULL, result TEXT, PRIMARY KEY (task_id, key)) STRICT;
CREATE TABLE IF NOT EXISTS reviews (task_id TEXT NOT NULL, kind TEXT NOT NULL, reviewer TEXT NOT NULL, outcome TEXT NOT NULL, decision TEXT NOT NULL, receipt TEXT, PRIMARY KEY (task_id, kind)) STRICT;
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, type TEXT NOT NULL, detail TEXT NOT NULL) STRICT;
`;
const DEFAULTS = Object.freeze({ maxAttempts: 3, backoffMs: 1000, maxChildren: 4, maxRunning: 4, maxTokens: 200000 });
const same = (a, b) => a.toLowerCase() === b.toLowerCase();
const overlaps = (a, b) => inScope(a, [b]) || inScope(b, [a]);
const ms = (now) => { const n = utcMillis(now); return Number.isNaN(n) ? fail("usage", "invalid_time") : n; };

export class TaskStore {
  #db;
  #limits;
  constructor(file, limits = {}) {
    this.#limits = { ...DEFAULTS, ...limits };
    this.#db = new DatabaseSync(file);
    this.#db.exec("PRAGMA busy_timeout = 10000; PRAGMA synchronous = FULL; PRAGMA foreign_keys = ON;");
    this.#db.exec(SCHEMA);
  }
  close() { this.#db.close(); }

  #tx(fn) {
    this.#db.exec("BEGIN IMMEDIATE");
    let out;
    try { out = fn(); this.#db.exec("COMMIT"); } catch (e) { if (this.#db.isTransaction) this.#db.exec("ROLLBACK"); throw e; }
    // A refusal that must also change state commits first and is raised here.
    if (out instanceof DsiError) throw out;
    return out;
  }
  #all(sql, ...args) { return this.#db.prepare(sql).all(...args); }
  #one(sql, ...args) { return this.#db.prepare(sql).get(...args); }
  #run(sql, ...args) { return this.#db.prepare(sql).run(...args); }
  #event(id, now, actor, type, detail = {}) { this.#run("INSERT INTO events (task_id, at, actor, type, detail) VALUES (?, ?, ?, ?, ?)", id, now, actor, type, canonical(detail)); }
  #row(id) { const r = this.#one("SELECT * FROM tasks WHERE id = ?", id) ?? fail("usage", "unknown_task"); return { ...r, doc: JSON.parse(r.doc) }; }
  #save(row, now, change, actor, type, detail) {
    if (ms(now) < ms(row.doc.updated_at)) fail("drift", "clock_moved_back");
    row.doc = assertContract("task", { ...row.doc, ...change, updated_at: now });
    this.#run("UPDATE tasks SET doc = ? WHERE id = ?", canonical(row.doc), row.id);
    if (TERMINAL_STATES.includes(row.doc.state)) this.#run("DELETE FROM locks WHERE task_id = ?", row.id);
    this.#event(row.id, now, actor, type, { state: row.doc.state, ...detail });
    return row.doc;
  }
  #end(row, now, state, reason, actor, detail = {}) { return this.#save(row, now, { state, terminal_reason: reason, lease: null }, actor, reason, detail); }
  #toHuman(row, now, reason, actor, detail = {}) { return this.#save(row, now, { state: "awaiting_human", lease: null }, actor, reason, detail); }
  #required(doc) { return doc.mode === "write" ? ["verification", "security"] : ["verification"]; }

  get(id) { return this.#row(id).doc; }
  list() { return this.#all("SELECT doc FROM tasks ORDER BY id").map((r) => JSON.parse(r.doc)); }
  events(id) { return this.#all("SELECT seq, at, actor, type, detail FROM events WHERE task_id = ? ORDER BY seq", id).map((e) => ({ ...e, detail: JSON.parse(e.detail) })); }
  reviews(id) { return this.#all("SELECT kind, reviewer, outcome, decision, receipt FROM reviews WHERE task_id = ? ORDER BY kind", id).map((r) => ({ ...r, decision: JSON.parse(r.decision), receipt: r.receipt && JSON.parse(r.receipt) })); }
  /** A fresh copy of the sealed candidate. Changing it changes nothing here. */
  candidate(id) { const r = this.#row(id); return r.candidate && { digest: r.candidate, body: JSON.parse(r.candidate_body) }; }

  /** Only the orchestrator adds tasks, and a child cannot have children. So an agent cannot create agents. */
  propose(task, actor, now, { comparison = null } = {}) {
    assertContract("task", task);
    if (actor.role !== "lead-orchestrator" || actor.kind === "model") fail("refused", "only_the_orchestrator_adds_tasks");
    if (task.state !== "proposed" || task.lease || task.checkpoint) fail("usage", "task_not_new");
    if (!Object.hasOwn(PROFILES, task.profile)) fail("refused", "not_an_agent_profile");
    if (task.mode === "write" && !PROFILES[task.profile].may_write) fail("refused", "profile_cannot_write");
    return this.#tx(() => {
      if (this.#one("SELECT 1 FROM tasks WHERE id = ?", task.id)) fail("refused", "task_exists");
      if (task.parent) {
        const parent = this.#row(task.parent).doc;
        if (parent.parent) fail("refused", "no_nested_subtasks");
        if (TERMINAL_STATES.includes(parent.state)) fail("refused", "parent_is_finished");
        if (task.mode === "write") fail("refused", "subtasks_are_read_only");
        if (this.#one("SELECT COUNT(*) AS n FROM tasks WHERE json_extract(doc, '$.parent') = ?", task.parent).n >= this.#limits.maxChildren) fail("refused", "too_many_subtasks");
      }
      // A dependency must exist already, so a cycle cannot be formed.
      for (const d of task.depends_on) this.#row(d);
      this.#run("INSERT INTO tasks (id, doc, comparison) VALUES (?, ?, ?)", task.id, canonical(task), comparison);
      this.#event(task.id, now, actor.id, "proposed", { digest: digest(task) });
      return task;
    });
  }

  /** Two to four read-only hypotheses for one stated question. Without a comparison there is no reason to fan out. */
  fanOut(tasks, comparison, actor, now) {
    if (typeof comparison !== "string" || !comparison.trim()) fail("refused", "comparison_required");
    if (tasks.length < 2 || !tasks[0].parent || tasks.some((t) => t.parent !== tasks[0].parent || t.mode !== "read-only")) fail("refused", "bad_fan_out");
    return tasks.map((t) => this.propose(t, actor, now, { comparison }));
  }

  accept(id, actor, now) {
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.state !== "proposed") fail("refused", "wrong_state", row.doc.state);
      return this.#save(row, now, { state: "scoped" }, actor.id, "scoped");
    });
  }

  #ready(row, now) {
    if (row.doc.state !== "scoped") fail("refused", "wrong_state", row.doc.state);
    if (ms(now) < row.not_before) fail("refused", "retry_too_soon");
    for (const d of row.doc.depends_on) {
      const s = this.#row(d).doc.state;
      if (s !== "verified") fail("refused", TERMINAL_STATES.includes(s) ? "dependency_failed" : "dependency_not_finished", d);
    }
    if (row.doc.parent && TERMINAL_STATES.includes(this.#row(row.doc.parent).doc.state)) fail("refused", "parent_is_finished");
    const active = this.#all("SELECT doc FROM tasks").map((r) => JSON.parse(r.doc)).filter((t) => ["leased", "running"].includes(t.state));
    if (active.length >= this.#limits.maxRunning) fail("unavailable", "no_free_slot");
    if (active.reduce((n, t) => n + t.budget.max_tokens, row.doc.budget.max_tokens) > this.#limits.maxTokens) fail("unavailable", "token_reserve_exhausted");
  }
  #attempt(row, now) {
    const attempts = row.attempts + 1;
    this.#run("UPDATE tasks SET attempts = ?, not_before = ? WHERE id = ?", attempts, ms(now) + this.#limits.backoffMs * 2 ** (attempts - 1), row.id);
  }

  /** Leases a worktree to one writer. Each grant has a higher fencing token, so an older holder can be recognized. */
  lease(id, { worktree, actor, ttlMs }, now) {
    this.sweep(now);
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.mode !== "write") fail("refused", "read_only_task_has_no_lease");
      if (actor.role !== row.doc.profile) fail("refused", "wrong_profile");
      this.#ready(row, now);
      for (const lock of this.#all("SELECT task_id, worktree FROM locks")) {
        if (lock.worktree === worktree) fail("refused", "worktree_is_leased");
        const other = this.#row(lock.task_id).doc;
        if (other.target.repo === row.doc.target.repo && other.scope.write.some((a) => row.doc.scope.write.some((b) => overlaps(a, b)))) fail("refused", "scope_has_a_writer");
      }
      const token = (this.#one("SELECT token FROM fences WHERE worktree = ?", worktree)?.token ?? 0) + 1;
      this.#run("INSERT INTO fences VALUES (?, ?) ON CONFLICT (worktree) DO UPDATE SET token = excluded.token", worktree, token);
      this.#run("INSERT INTO locks VALUES (?, ?)", id, worktree);
      this.#run("INSERT OR IGNORE INTO authors VALUES (?, ?)", id, actor.id.toLowerCase());
      this.#attempt(row, now);
      const lease = { worktree, holder: actor.id, fencing_token: token, expires_at: new Date(ms(now) + ttlMs).toISOString() };
      this.#save(row, now, { state: "leased", lease }, actor.id, "leased", { token, worktree });
      return lease;
    });
  }

  start(id, actor, now, token = null) {
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.mode === "write") { if (row.doc.state !== "leased") fail("refused", "wrong_state", row.doc.state); this.#holds(row, actor, token, now); } else {
        if (actor.role !== row.doc.profile) fail("refused", "wrong_profile");
        this.#ready(row, now);
        this.#attempt(row, now);
        this.#run("INSERT OR IGNORE INTO authors VALUES (?, ?)", id, actor.id.toLowerCase());
      }
      this.#run("UPDATE tasks SET runner = ?, started_ms = COALESCE(started_ms, ?) WHERE id = ?", actor.id, ms(now), id);
      return this.#save(row, now, { state: "running" }, actor.id, "started");
    });
  }

  /** Refuses a caller that does not hold the task now. A late worker with an old token stops here. */
  #holds(row, actor, token, now) {
    const { doc } = row;
    if (doc.mode === "write") {
      const l = doc.lease;
      if (!l || l.holder !== actor.id || l.fencing_token !== token || ms(now) >= ms(l.expires_at)) fail("drift", "lease_lost");
    } else if (row.runner !== actor.id) fail("drift", "lease_lost");
  }
  #running(id, actor, token, now) {
    const row = this.#row(id);
    if (row.doc.state !== "running") fail("refused", "wrong_state", row.doc.state);
    this.#holds(row, actor, token, now);
    if (row.candidate) fail("refused", "candidate_is_sealed");
    return row;
  }
  /** Wall time counts from the first start, across restarts. */
  #overBudget(row, now, actor) {
    if (ms(now) - row.started_ms <= row.doc.budget.max_wall_ms) return null;
    this.#end(row, now, "expired", "wall_budget_exhausted", actor.id);
    return new DsiError("refused", "wall_budget_exhausted");
  }

  renew(id, actor, token, ttlMs, now) {
    return this.#tx(() => {
      const row = this.#running(id, actor, token, now);
      const over = this.#overBudget(row, now, actor);
      if (over || row.doc.mode !== "write") return over ?? null;
      return this.#save(row, now, { lease: { ...row.doc.lease, expires_at: new Date(ms(now) + ttlMs).toISOString() } }, actor.id, "renewed").lease;
    });
  }

  checkpoint(id, actor, token, { step, state_digest }, now) {
    return this.#tx(() => {
      const row = this.#running(id, actor, token, now);
      const over = this.#overBudget(row, now, actor);
      if (over) return over;
      if (step !== (row.doc.checkpoint?.step ?? 0) + 1) fail("drift", "checkpoint_out_of_order");
      if (step > row.doc.budget.max_steps) { this.#end(row, now, "expired", "step_budget_exhausted", actor.id); return new DsiError("refused", "step_budget_exhausted"); }
      return this.#save(row, now, { checkpoint: { step, state_digest, at: now } }, actor.id, "checkpoint", { step });
    });
  }

  /**
   * Announces a write before it happens. Returns { run: true } once. After a crash the same key returns the
   * recorded result, or, when no result was recorded, stops for a person: the write may or may not have happened.
   */
  beginEffect(id, actor, token, key, input, now) {
    return this.#tx(() => {
      const row = this.#running(id, actor, token, now);
      if (row.doc.mode !== "write") fail("refused", "read_only_task_cannot_write");
      const over = this.#overBudget(row, now, actor);
      if (over) return over;
      const old = this.#one("SELECT * FROM effects WHERE task_id = ? AND key = ?", id, key);
      const inputDigest = digest(input);
      if (!old) {
        this.#run("INSERT INTO effects (task_id, key, input, token) VALUES (?, ?, ?, ?)", id, key, inputDigest, token);
        this.#event(id, now, actor.id, "effect_begun", { key });
        return { run: true, result: null };
      }
      if (old.input !== inputDigest) fail("refused", "effect_key_reused");
      if (old.result !== null) return { run: false, result: JSON.parse(old.result) };
      this.#toHuman(row, now, "effect_uncertain", actor.id, { key });
      return new DsiError("refused", "effect_uncertain");
    });
  }
  completeEffect(id, actor, token, key, result, now) {
    return this.#tx(() => {
      this.#running(id, actor, token, now);
      const n = this.#run("UPDATE effects SET result = ? WHERE task_id = ? AND key = ? AND token = ? AND result IS NULL", canonical(result), id, key, token).changes;
      if (Number(n) !== 1) fail("refused", "effect_not_open");
      this.#event(id, now, actor.id, "effect_done", { key });
      return result;
    });
  }

  /** Seals the result. From here the author can change nothing, and reviewers judge these exact bytes. */
  submit(id, actor, token, body, now) {
    return this.#tx(() => {
      const row = this.#running(id, actor, token, now);
      const over = this.#overBudget(row, now, actor);
      if (over) return over;
      if (this.#one("SELECT 1 FROM effects WHERE task_id = ? AND result IS NULL", id)) fail("refused", "effect_not_closed");
      const text = canonical(body);
      const d = sha256(text);
      this.#run("UPDATE tasks SET candidate = ?, candidate_body = ? WHERE id = ?", d, text, id);
      this.#event(id, now, actor.id, "candidate_sealed", { digest: d });
      return d;
    });
  }

  /** Records one review. A second one of the same kind, or by an author or the other reviewer, is refused. */
  review(id, kind, { decision, receipt = null }, now) {
    return this.#tx(() => {
      const row = this.#row(id);
      const need = this.#required(row.doc);
      if (row.doc.state !== "running" || !row.candidate) fail("refused", "nothing_to_review");
      if (!need.includes(kind)) fail("refused", "review_not_required");
      if (problems("decision", decision).length || decision.kind !== "review") fail("usage", "invalid_decision");
      const who = decision.decided_by;
      if (!mayReview(who.role, kind)) fail("refused", "role_cannot_review");
      if (this.#all("SELECT actor FROM authors WHERE task_id = ?", id).some((a) => same(a.actor, who.id))) fail("refused", "author_cannot_review");
      const others = this.#all("SELECT kind, reviewer FROM reviews WHERE task_id = ?", id);
      if (others.some((r) => r.kind === kind)) fail("refused", "already_reviewed");
      if (others.some((r) => same(r.reviewer, who.id))) fail("refused", "reviewer_identity_reused");
      if (decision.subject.kind !== (row.doc.mode === "write" ? "patch" : "evidence") || decision.subject.digest !== row.candidate) fail("drift", "review_of_another_candidate");
      if (ms(now) < ms(decision.decided_at) || ms(now) >= ms(decision.expires_at)) fail("drift", "review_not_current");
      if (kind === "verification" && decision.outcome === "allow") this.#receipt(row, receipt, who);
      this.#run("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?)", id, kind, who.id, decision.outcome, canonical(decision), receipt && canonical(receipt));
      this.#event(id, now, who.id, "reviewed", { kind, outcome: decision.outcome });
      const all = this.#all("SELECT kind, outcome FROM reviews WHERE task_id = ?", id);
      if (all.length < need.length) return row.doc;
      if (all.every((r) => r.outcome === "allow")) return this.#end(row, now, "verified", "reviews_passed", "store");
      if (all.every((r) => r.outcome === "deny")) return this.#end(row, now, "rejected", "reviews_denied", "store");
      return this.#toHuman(row, now, "reviews_disagree", "store", { outcomes: Object.fromEntries(all.map((r) => [r.kind, r.outcome])) });
    });
  }
  #receipt(row, r, who) {
    if (!r || problems("receipt", r).length) fail("refused", "receipt_required");
    const { doc } = row;
    if (r.task_id !== doc.id || r.subject.digest !== row.candidate || r.repo !== doc.target.repo || r.base_sha !== doc.target.base_sha) fail("drift", "receipt_for_another_candidate");
    if (!r.independent || !same(r.verifier.id, who.id)) fail("refused", "receipt_not_independent");
    if (r.result !== "passed") fail("refused", "receipt_not_passed");
  }

  /**
   * A person resolves a stopped task. For a sealed candidate a person can settle a disagreement, but cannot
   * replace a missing review or a failed verification. Otherwise approval returns the task to the queue, and
   * the person states what happened to each uncertain write.
   */
  resolve(id, decision, now, { effects = {} } = {}) {
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.state !== "awaiting_human") fail("refused", "wrong_state", row.doc.state);
      const subject = row.candidate ? { kind: row.doc.mode === "write" ? "patch" : "evidence", body: JSON.parse(row.candidate_body) } : { kind: "task", body: row.doc };
      const who = decision?.decided_by?.id ?? "unknown";
      if (decision?.outcome === "deny" && !problems("decision", decision).length && decision.kind === "human-approval" && decision.subject.kind === subject.kind && decision.subject.digest === digest(subject.body)) return this.#end(row, now, "rejected", "human_denied", who);
      const v = decisionAllows(decision, { kind: "human-approval", subjectKind: subject.kind, subject: subject.body, at: now });
      if (!v.ok) fail("refused", v.reason);
      if (row.candidate) {
        const reviews = this.#all("SELECT kind, outcome FROM reviews WHERE task_id = ?", id);
        if (reviews.length < this.#required(row.doc).length) fail("refused", "review_missing");
        if (reviews.find((r) => r.kind === "verification").outcome !== "allow") fail("refused", "verification_did_not_pass");
        return this.#end(row, now, "verified", "human_approved", who);
      }
      for (const { key } of this.#all("SELECT key FROM effects WHERE task_id = ? AND result IS NULL", id)) {
        if (effects[key]?.done === true) this.#run("UPDATE effects SET result = ? WHERE task_id = ? AND key = ?", canonical(effects[key].result ?? null), id, key);
        else if (effects[key]?.done === false) this.#run("DELETE FROM effects WHERE task_id = ? AND key = ?", id, key);
        else fail("refused", "effect_outcome_required", key);
      }
      this.#run("DELETE FROM locks WHERE task_id = ?", id);
      this.#run("UPDATE tasks SET attempts = 0, not_before = 0, runner = NULL WHERE id = ?", id);
      return this.#save(row, now, { state: "scoped" }, who, "human_returned");
    });
  }

  /** Cancels a task and its unfinished subtasks. Their holders lose the right to write at once. */
  cancel(id, actor, now) {
    return this.#tx(() => {
      const row = this.#row(id);
      if (TERMINAL_STATES.includes(row.doc.state)) return row.doc;
      for (const c of this.#all("SELECT id FROM tasks WHERE json_extract(doc, '$.parent') = ?", id)) {
        const child = this.#row(c.id);
        if (!TERMINAL_STATES.includes(child.doc.state)) this.#end(child, now, "expired", "parent_cancelled", actor.id);
      }
      return this.#end(row, now, "expired", "cancelled", actor.id);
    });
  }

  /** Ends tasks past their wall budget and reclaims expired leases. The task keeps its checkpoint. After the last attempt a person decides. */
  sweep(now) {
    return this.#tx(() => {
      const out = [];
      for (const { id } of this.#all("SELECT id FROM tasks")) {
        const row = this.#row(id);
        if (row.doc.state === "running" && !row.candidate && ms(now) - row.started_ms > row.doc.budget.max_wall_ms) { this.#end(row, now, "expired", "wall_budget_exhausted", "store"); out.push(id); continue; }
        if (row.doc.mode !== "write" || row.candidate || !["leased", "running"].includes(row.doc.state) || ms(now) < ms(row.doc.lease.expires_at)) continue;
        out.push(id);
        this.#run("DELETE FROM locks WHERE task_id = ?", id);
        if (row.attempts >= this.#limits.maxAttempts) this.#toHuman(row, now, "retries_exhausted", "store");
        else this.#save(row, now, { state: "scoped", lease: null }, "store", "lease_expired");
      }
      return out;
    });
  }

  /** Gives up a held task after a failure, under the same retry limit as a lost lease. */
  release(id, actor, token, now) {
    return this.#tx(() => {
      const row = this.#running(id, actor, token, now);
      this.#run("DELETE FROM locks WHERE task_id = ?", id);
      return row.attempts >= this.#limits.maxAttempts ? this.#toHuman(row, now, "retries_exhausted", actor.id) : this.#save(row, now, { state: "scoped", lease: null }, actor.id, "released");
    });
  }

  /** Compares verified subtasks that answered one question. Different answers go to a person with both sides. */
  reconcile(parentId, now) {
    return this.#tx(() => {
      const parent = this.#row(parentId);
      const kids = this.#all("SELECT id, candidate, comparison FROM tasks WHERE json_extract(doc, '$.parent') = ? AND comparison IS NOT NULL ORDER BY id", parentId).map((k) => ({ ...k, state: this.#row(k.id).doc.state }));
      if (kids.length < 2) fail("refused", "nothing_to_compare");
      if (kids.some((k) => !TERMINAL_STATES.includes(k.state))) fail("refused", "subtasks_not_finished");
      const good = kids.filter((k) => k.state === "verified").map((k) => ({ id: k.id, answer: JSON.parse(this.#row(k.id).candidate_body).answer }));
      const answers = new Set(good.map((g) => canonical(g.answer ?? null)));
      if (good.length === kids.length && answers.size === 1 && (good[0].answer ?? null) !== null) return { agreed: true, answer: good[0].answer, from: good.map((g) => g.id) };
      if (!TERMINAL_STATES.includes(parent.doc.state) && parent.doc.state !== "awaiting_human") {
        this.#run("DELETE FROM locks WHERE task_id = ?", parentId);
        this.#toHuman(parent, now, answers.size > 1 ? "conflicting_research" : "incomplete_research", "store", { answers: good });
      }
      return { agreed: false, answer: null, from: good.map((g) => g.id) };
    });
  }
}
