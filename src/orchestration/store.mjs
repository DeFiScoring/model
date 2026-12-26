// Durable task state. Every change is one SQLite transaction, so a crash leaves the state before or after it.
// The store decides who may write and when. It runs no task, model or command.
import { randomUUID } from "node:crypto";
import { closeSync, fsyncSync, openSync, readFileSync, renameSync, writeSync } from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { canonical, digest } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";
import { TERMINAL_STATES, assertContract, decisionAllows, inScope, problems, utcMillis } from "../contracts/index.mjs";
import { PROFILES, mayReview } from "./profiles.mjs";

const SCHEMA = `
CREATE TABLE IF NOT EXISTS meta (one INTEGER PRIMARY KEY CHECK (one = 1), store TEXT NOT NULL, generation INTEGER NOT NULL, fence_floor INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, doc TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, not_before INTEGER NOT NULL DEFAULT 0, started_ms INTEGER, runner TEXT, candidate TEXT, candidate_body TEXT, context TEXT, comparison TEXT) STRICT;
CREATE TABLE IF NOT EXISTS fences (worktree TEXT PRIMARY KEY, token INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS locks (task_id TEXT PRIMARY KEY, worktree TEXT NOT NULL UNIQUE) STRICT;
CREATE TABLE IF NOT EXISTS waiters (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL UNIQUE, worktree TEXT NOT NULL, until INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS authors (task_id TEXT NOT NULL, actor TEXT NOT NULL, PRIMARY KEY (task_id, actor)) STRICT;
CREATE TABLE IF NOT EXISTS effects (task_id TEXT NOT NULL, key TEXT NOT NULL, input TEXT NOT NULL, token INTEGER NOT NULL, result TEXT, PRIMARY KEY (task_id, key)) STRICT;
CREATE TABLE IF NOT EXISTS reviews (task_id TEXT NOT NULL, kind TEXT NOT NULL, reviewer TEXT NOT NULL, outcome TEXT NOT NULL, decision TEXT NOT NULL, receipt TEXT, authenticated INTEGER NOT NULL, PRIMARY KEY (task_id, kind)) STRICT;
CREATE TABLE IF NOT EXISTS decisions (task_id TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY (digest, task_id)) STRICT;
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, type TEXT NOT NULL, detail TEXT NOT NULL) STRICT;
`;
const DEFAULTS = Object.freeze({ maxAttempts: 3, backoffMs: 1000, maxChildren: 4, maxRunning: 4, maxTokens: 200000, maxWaiting: 64, reviewMs: 86400000 });
const steers = (actor) => actor.kind !== "model" && ["lead-orchestrator", "human-owner"].includes(actor.role);
const same = (a, b) => a.toLowerCase() === b.toLowerCase();
// "src/a" can be a file or a directory, so for two writers it covers everything below it as well.
const covers = (a, b) => a === b || b.startsWith(a.endsWith("/") ? a : `${a}/`) || `${b}/` === a;
const overlaps = (a, b) => covers(a, b) || covers(b, a);
/** What a person signs to return a stopped task. With unfinished writes it includes what happened to each of them. */
export const returnSubject = (task, effects = {}) => (Object.keys(effects).length ? { task, effects } : task);
const period = (n) => { if (!Number.isSafeInteger(n) || n <= 0 || n > 86400000) fail("usage", "invalid_period"); };
const ms = (now) => { const n = utcMillis(now); return Number.isNaN(n) ? fail("usage", "invalid_time") : n; };

/** The anchor names a store and the newest state that it reached: { store, generation }. */
function readAnchor(file) {
  let text;
  try { text = readFileSync(file, "utf8"); } catch (e) { if (e.code === "ENOENT") return null; throw e; }
  try { const a = JSON.parse(text); if (typeof a.store === "string" && Number.isSafeInteger(a.generation) && a.generation >= 0) return a; } catch { /* refused below */ }
  return fail("drift", "anchor_damaged");
}
function writeAnchor(file, value) {
  const tmp = `${file}.${process.pid}.tmp`;
  const fd = openSync(tmp, "w", 0o600);
  try { writeSync(fd, canonical(value)); fsyncSync(fd); } finally { closeSync(fd); }
  renameSync(tmp, file);
}

export class TaskStore {
  #db;
  #limits;
  #anchor;
  #authenticate;
  #digestOf;
  /**
   * @param anchor file outside the backup of the database. It shows when the database is older than what was
   *   already done, so that a restored copy cannot bring back a lease or a canceled task.
   * @param authenticate (envelope, { purpose, now }) → decision | receipt, or throws. `purpose` is review,
   *   receipt or human-approval. Without it, reviews are accepted as given and marked as not authenticated, and
   *   nothing that needs a person's approval is accepted.
   * @param digestOf digest of a candidate, when the verifier names it in another way than `digest()`.
   */
  constructor(file, { anchor, authenticate = null, digestOf = digest, ...limits } = {}) {
    if (typeof anchor !== "string" || !anchor) fail("usage", "anchor_required");
    // Next to the database, any backup of that directory would hold both.
    if (!path.relative(path.dirname(path.resolve(file)), path.resolve(anchor)).startsWith("..")) fail("refused", "anchor_beside_database");
    this.#anchor = anchor;
    this.#authenticate = authenticate;
    this.#digestOf = digestOf;
    this.#limits = { ...DEFAULTS, ...limits };
    this.#db = new DatabaseSync(file);
    this.#db.exec("PRAGMA busy_timeout = 10000; PRAGMA synchronous = FULL; PRAGMA foreign_keys = ON;");
    this.#locked(() => {
      this.#db.exec(SCHEMA);
      if (!this.#meta() && !readAnchor(anchor)) this.#run("INSERT INTO meta VALUES (1, ?, 0, 0)", randomUUID());
    });
  }
  close() { this.#db.close(); }

  #meta() { return this.#one("SELECT store, generation, fence_floor FROM meta"); }
  #locked(fn) { return this.#within("BEGIN IMMEDIATE", fn); }
  /** Takes the write lock now or says that it is busy. SQLite itself sleeps up to 100 ms between tries, in no order. */
  #atOnce(fn) {
    const patient = () => this.#db.exec("PRAGMA busy_timeout = 10000");
    this.#db.exec("PRAGMA busy_timeout = 0");
    try { return this.#locked(() => { patient(); return fn(); }); } catch (e) { if (e.errcode === 5) fail("unavailable", "store_is_busy"); throw e; } finally { patient(); }
  }
  /** Reads from one moment. Without this, two reads can see the state before and after a change of another process. */
  #look(fn) { return this.#within("BEGIN DEFERRED", fn); }
  #within(begin, fn) {
    this.#db.exec(begin);
    try { const out = fn(); this.#db.exec("COMMIT"); return out; } catch (e) { if (this.#db.isTransaction) this.#db.exec("ROLLBACK"); throw e; }
  }
  /** Compares database and anchor under the write lock, and moves the anchor up to what is committed. */
  #current() {
    const m = this.#meta();
    const a = readAnchor(this.#anchor);
    if (!m || (a && (a.store !== m.store || a.generation > m.generation))) fail("drift", "store_rolled_back", "a person must adopt it");
    if (!a && m.generation > 0) fail("drift", "anchor_missing");
    if (!a || a.generation < m.generation) writeAnchor(this.#anchor, { store: m.store, generation: m.generation });
    return m;
  }
  #tx(fn) {
    const out = this.#locked(() => {
      this.#current();
      const r = fn();
      this.#run("UPDATE meta SET generation = generation + 1");
      return r;
    });
    this.#locked(() => this.#current());
    // A refusal that must also change state commits first and is raised here.
    if (out instanceof DsiError) throw out;
    return out;
  }
  #trusted(envelope, purpose, now, id = null) {
    if (!this.#authenticate || envelope === null) return envelope;
    const doc = id === null ? null : this.#row(id).doc;
    // The digest of a patch does not name its task. The check can compare what was signed with this.
    return this.#authenticate(envelope, { purpose, now, task: doc && { id: doc.id, repo: doc.target.repo, base_sha: doc.target.base_sha } });
  }
  /**
   * The same patch can belong to two tasks. A decision made for one piece of work says nothing about another.
   * It compares what was decided, not the envelope, because an envelope can be written in more than one way.
   * A database from before this table holds the envelopes of its reviews, so those are compared too.
   */
  #once(row, decision, envelope) {
    const about = (d) => canonical([d.target, d.scope, d.title, d.goal]), d = digest(decision);
    const used = row.doc.mode === "write" ? this.#all("SELECT t.doc FROM decisions x JOIN tasks t ON t.id = x.task_id WHERE x.digest = ? AND x.task_id <> ? UNION ALL SELECT t.doc FROM reviews x JOIN tasks t ON t.id = x.task_id WHERE x.decision = ? AND x.task_id <> ?", d, row.id, canonical(envelope), row.id) : [];
    if (used.some((r) => about(JSON.parse(r.doc)) !== about(row.doc))) fail("refused", "decision_of_another_task");
    this.#run("INSERT OR IGNORE INTO decisions VALUES (?, ?)", row.id, d);
  }

  /** An approval that nobody checked must not pass for a person's decision. */
  #person(envelope, now, id = null) {
    if (!this.#authenticate) fail("refused", "authenticator_required");
    return this.#trusted(envelope, "human-approval", now, id);
  }

  /** What a person approves to take a restored database into use. Null when nothing was rolled back. */
  rollback() {
    // The anchor first: it never names more than what is committed, so another writer in between looks like no rollback.
    const a = readAnchor(this.#anchor);
    const m = this.#meta() ?? { store: null, generation: 0 };
    return a && (a.store !== m.store || a.generation > m.generation) ? { restored: { store: m.store, generation: m.generation }, anchor: a } : null;
  }
  /**
   * Takes a restored database into use. All unfinished work goes to a person, because it can have ended since the
   * backup. Later fencing tokens are above every token that was ever given out.
   */
  adoptRestored(envelope, now) {
    const decision = this.#person(envelope, now);
    this.#locked(() => {
      const subject = this.rollback() ?? fail("refused", "nothing_was_restored");
      const v = decisionAllows(decision, { kind: "human-approval", subjectKind: "evidence", subject, at: now });
      if (!v.ok) fail("refused", v.reason);
      if (subject.restored.store !== subject.anchor.store) fail("refused", "another_store");
      // Each grant was one generation, so no token can be higher than the anchor. The next commit is unknown to it.
      const floor = subject.anchor.generation + 1;
      this.#run("UPDATE meta SET generation = ?, fence_floor = MAX(fence_floor, ?)", floor, floor);
      this.#run("DELETE FROM locks");
      this.#run("DELETE FROM waiters");
      for (const { id } of this.#all("SELECT id FROM tasks")) {
        const row = this.#row(id);
        if (!TERMINAL_STATES.includes(row.doc.state)) this.#toHuman(row, now, "restored_from_backup", decision.decided_by.id);
      }
    });
    this.#locked(() => this.#current());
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
    if (TERMINAL_STATES.includes(row.doc.state)) { this.#run("DELETE FROM locks WHERE task_id = ?", row.id); this.#run("DELETE FROM waiters WHERE task_id = ?", row.id); }
    this.#event(row.id, now, actor, type, { state: row.doc.state, ...detail });
    return row.doc;
  }
  #end(row, now, state, reason, actor, detail = {}) { return this.#save(row, now, { state, terminal_reason: reason, lease: null }, actor, reason, detail); }
  #toHuman(row, now, reason, actor, detail = {}) { return this.#save(row, now, { state: "awaiting_human", lease: null }, actor, reason, detail); }
  #required(doc) { return doc.mode === "write" ? ["verification", "security"] : ["verification"]; }

  get(id) { return this.#row(id).doc; }
  list() { return this.#all("SELECT doc FROM tasks ORDER BY id").map((r) => JSON.parse(r.doc)); }
  events(id) { return this.#all("SELECT seq, at, actor, type, detail FROM events WHERE task_id = ? ORDER BY seq", id).map((e) => ({ ...e, detail: JSON.parse(e.detail) })); }
  reviews(id) { return this.#all("SELECT kind, reviewer, outcome, decision, receipt, authenticated FROM reviews WHERE task_id = ? ORDER BY kind", id).map((r) => ({ ...r, decision: JSON.parse(r.decision), receipt: r.receipt && JSON.parse(r.receipt), authenticated: r.authenticated === 1 })); }
  /** A fresh copy of the sealed candidate. Changing it changes nothing here. */
  candidate(id) { const r = this.#row(id); return r.candidate && { digest: r.candidate, body: JSON.parse(r.candidate_body), context: JSON.parse(r.context) }; }

  /** Only the orchestrator adds tasks, and a child cannot have children. So an agent cannot create agents. */
  propose(task, actor, now, options) { return this.#tx(() => this.#propose(task, actor, now, options)); }
  #propose(task, actor, now, { comparison = null } = {}) {
    assertContract("task", task);
    if (actor.role !== "lead-orchestrator" || actor.kind === "model") fail("refused", "only_the_orchestrator_adds_tasks");
    if (task.state !== "proposed" || task.lease || task.checkpoint) fail("usage", "task_not_new");
    if (!Object.hasOwn(PROFILES, task.profile)) fail("refused", "not_an_agent_profile");
    if (task.mode === "write" && !PROFILES[task.profile].may_write) fail("refused", "profile_cannot_write");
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
  }

  /** Two to four read-only hypotheses for one stated question. Without a comparison there is no reason to fan out. */
  fanOut(tasks, comparison, actor, now) {
    if (typeof comparison !== "string" || !comparison.trim()) fail("refused", "comparison_required");
    if (tasks.length < 2 || !tasks[0].parent || tasks.some((t) => t.parent !== tasks[0].parent || t.mode !== "read-only")) fail("refused", "bad_fan_out");
    // All of them or none.
    return this.#tx(() => tasks.map((t) => this.#propose(t, actor, now, { comparison })));
  }

  accept(id, actor, now) {
    if (!steers(actor)) fail("refused", "only_the_orchestrator_accepts_tasks");
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.state !== "proposed") fail("refused", "wrong_state", row.doc.state);
      return this.#save(row, now, { state: "scoped" }, actor.id, "scoped");
    });
  }

  #ready(row, now, looking = false) {
    if (row.doc.state !== "scoped") fail("refused", "wrong_state", row.doc.state);
    if (ms(now) < row.not_before) fail("refused", "retry_too_soon");
    for (const d of row.doc.depends_on) {
      const s = this.#row(d).doc.state;
      if (s !== "verified") fail("refused", TERMINAL_STATES.includes(s) ? "dependency_failed" : "dependency_not_finished", d);
    }
    if (row.doc.parent && TERMINAL_STATES.includes(this.#row(row.doc.parent).doc.state)) fail("refused", "parent_is_finished");
    const active = this.#held().filter((r) => !(looking && this.#due(r, now))).map((r) => r.doc);
    if (active.length >= this.#limits.maxRunning) fail("unavailable", "no_free_slot");
    if (active.reduce((n, t) => n + t.budget.max_tokens, row.doc.budget.max_tokens) > this.#limits.maxTokens) fail("unavailable", "token_reserve_exhausted");
  }
  #attempt(row, now) {
    const attempts = row.attempts + 1;
    this.#run("UPDATE tasks SET attempts = ?, not_before = ? WHERE id = ?", attempts, ms(now) + this.#limits.backoffMs * 2 ** (attempts - 1), row.id);
  }

  #held() { return this.#all("SELECT * FROM tasks WHERE json_extract(doc, '$.state') IN ('leased', 'running') ORDER BY id").map((r) => ({ ...r, doc: JSON.parse(r.doc) })); }
  /** Why a held task ends or goes back to the queue at this time, or null. A sealed candidate waits for its reviews, but not for ever. */
  #due(row, now) {
    if (row.candidate) return ms(now) - ms(this.#one("SELECT at FROM events WHERE task_id = ? AND type = 'candidate_sealed'", row.id).at) > this.#limits.reviewMs ? "review" : null;
    if (row.doc.state === "running" && ms(now) - row.started_ms > row.doc.budget.max_wall_ms) return "wall";
    return row.doc.mode === "write" && ms(now) >= ms(row.doc.lease.expires_at) ? "lease" : null;
  }
  /**
   * Refuses when the task cannot have the worktree now. It only reads, so a waiter can ask without the write lock.
   * looking: work that the next sweep would end counts as ended. The grant itself never assumes that.
   */
  #free(row, worktree, actor, now, ticket, looking = false) {
    if (row.doc.mode !== "write") fail("refused", "read_only_task_has_no_lease");
    if (actor.role !== row.doc.profile) fail("refused", "wrong_profile");
    this.#ready(row, now, looking);
    if (this.#one("SELECT 1 FROM waiters WHERE worktree = ? AND until > ? AND seq < ? AND task_id <> ?", worktree, ms(now), ticket ?? Number.MAX_SAFE_INTEGER, row.id)) fail("refused", "worktree_is_awaited");
    for (const lock of this.#all("SELECT task_id, worktree FROM locks")) {
      const other = this.#row(lock.task_id);
      if (looking && this.#due(other, now)) continue;
      if (lock.worktree === worktree) fail("refused", "worktree_is_leased");
      if (same(other.doc.target.repo, row.doc.target.repo) && other.doc.scope.write.some((a) => row.doc.scope.write.some((b) => overlaps(a, b)))) fail("refused", "scope_has_a_writer");
    }
  }

  /**
   * Leases a worktree to one writer. Each grant has a higher fencing token, so an older holder can be recognized.
   * Tasks that wait in the queue of the worktree go first. leaseWhenFree() in queue.mjs waits there.
   */
  lease(id, { worktree, actor, ttlMs, ticket = null }, now) {
    period(ttlMs);
    this.sweep(now);
    return this.#tx(() => {
      const row = this.#row(id);
      this.#free(row, worktree, actor, now, ticket);
      const token = Math.max(this.#one("SELECT token FROM fences WHERE worktree = ?", worktree)?.token ?? 0, this.#meta().fence_floor) + 1;
      this.#run("INSERT INTO fences VALUES (?, ?) ON CONFLICT (worktree) DO UPDATE SET token = excluded.token", worktree, token);
      this.#run("INSERT INTO locks VALUES (?, ?)", id, worktree);
      this.#run("DELETE FROM waiters WHERE task_id = ?", id);
      this.#run("INSERT OR IGNORE INTO authors VALUES (?, ?)", id, actor.id.toLowerCase());
      this.#attempt(row, now);
      const lease = { worktree, holder: actor.id, fencing_token: token, expires_at: new Date(ms(now) + ttlMs).toISOString() };
      this.#save(row, now, { state: "leased", lease }, actor.id, "leased", { token, worktree });
      return lease;
    });
  }

  /**
   * A place in the queue of a worktree, valid until `until`. A place is no permission: it only decides who goes first.
   * It is not part of the protected history, so it costs one commit and no new generation.
   */
  enqueue(id, { worktree, actor, holdMs }, now) {
    period(holdMs);
    return this.#atOnce(() => {
      this.#current();
      const row = this.#row(id);
      if (row.doc.mode !== "write") fail("refused", "read_only_task_has_no_lease");
      if (actor.role !== row.doc.profile) fail("refused", "wrong_profile");
      if (row.doc.state !== "scoped") fail("refused", "wrong_state", row.doc.state);
      this.#run("DELETE FROM waiters WHERE until <= ?", ms(now));
      if (this.#one("SELECT 1 FROM waiters WHERE task_id = ?", id)) fail("refused", "task_is_waiting");
      if (this.#one("SELECT COUNT(*) AS n FROM waiters WHERE worktree = ?", worktree).n >= this.#limits.maxWaiting) fail("unavailable", "queue_is_full");
      return Number(this.#run("INSERT INTO waiters (task_id, worktree, until) VALUES (?, ?, ?)", id, worktree, ms(now) + holdMs).lastInsertRowid);
    });
  }
  /** Keeps a place. False when it ran out and somebody removed it. */
  stay(ticket, holdMs, now) { return this.#locked(() => Number(this.#run("UPDATE waiters SET until = ? WHERE seq = ?", ms(now) + holdMs, ticket).changes) === 1); }
  leave(ticket) { this.#locked(() => this.#run("DELETE FROM waiters WHERE seq = ?", ticket)); }
  /** Looks without the write lock. ahead: how many go first. refusal: the reason why lease() would refuse now, or null. */
  turn(id, { worktree, actor, ticket }, now) {
    return this.#look(() => {
      const { n: ahead } = this.#one("SELECT COUNT(*) AS n FROM waiters WHERE worktree = ? AND until > ? AND seq < ?", worktree, ms(now), ticket);
      try { this.#free(this.#row(id), worktree, actor, now, ticket, true); return { ahead, refusal: null }; } catch (e) { if (!(e instanceof DsiError)) throw e; return { ahead, refusal: e }; }
    });
  }

  start(id, actor, now, token = null) {
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.mode === "write") { if (row.doc.state !== "leased") fail("refused", "wrong_state", row.doc.state); this.#holds(row, actor, token, now); } else {
        if (actor.role !== row.doc.profile) fail("refused", "wrong_profile");
        this.#ready(row, now);
        // One actor that answers twice confirms nothing.
        if (row.comparison !== null && this.#one("SELECT 1 FROM tasks t JOIN authors a ON a.task_id = t.id WHERE t.id <> ? AND t.comparison = ? AND json_extract(t.doc, '$.parent') = ? AND a.actor = ?", id, row.comparison, row.doc.parent, actor.id.toLowerCase())) fail("refused", "hypotheses_need_separate_actors");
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
    this.#forward(row, now);
    return row;
  }
  /** Announced writes and sealing leave the task as it is, so the last event shows how late it was already. */
  #forward(row, now) { if (ms(now) < Math.max(ms(row.doc.updated_at), ms(this.#one("SELECT at FROM events WHERE task_id = ? ORDER BY seq DESC LIMIT 1", row.id).at))) fail("drift", "clock_moved_back"); }
  /** Wall time counts from the first start, across restarts. */
  #overBudget(row, now, actor) {
    if (ms(now) - row.started_ms <= row.doc.budget.max_wall_ms) return null;
    this.#end(row, now, "expired", "wall_budget_exhausted", actor.id);
    return new DsiError("refused", "wall_budget_exhausted");
  }

  renew(id, actor, token, ttlMs, now) {
    period(ttlMs);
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
    // The key stays in the history and is printed.
    if (typeof key !== "string" || !key || /\p{Cc}/u.test(key) || sanitize(key, 200).text !== key) fail("usage", "invalid_effect_key");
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

  /** A candidate that lists files stays inside the scope and the budget of its task. Of any other form the store knows nothing. */
  #inside({ mode, scope, budget }, body) {
    const paths = Array.isArray(body?.files) ? body.files.flatMap((f) => (typeof f === "string" ? [f] : [f?.path, ...((f?.previous_path ?? null) === null ? [] : [f.previous_path])])) : [];
    // The two known forms are a list of files and no list at all. A list in another form could hide what it changes.
    if (mode === "write" && (body?.changes !== undefined || (body?.files !== undefined && !Array.isArray(body.files)))) fail("refused", "candidate_path_unclear");
    if (mode !== "write" || !paths.length) return;
    // One entry that names its file in another way could hide a change.
    if (paths.some((p) => typeof p !== "string" || p.includes("\\") || p.split("/").some((x) => ["", ".", ".."].includes(x)))) fail("refused", "candidate_path_unclear");
    if (new Set(paths).size > budget.max_files) fail("refused", "candidate_too_large");
    if (paths.some((p) => !inScope(p, scope.write) || scope.exclude.some((x) => covers(x, p)))) fail("refused", "candidate_outside_scope");
  }

  /**
   * Seals the result. From here the author can change nothing, and reviewers judge these exact bytes.
   * The digest covers the candidate only. `context` says how it was made and is not what reviewers sign.
   */
  submit(id, actor, token, body, now, context = {}) {
    return this.#tx(() => {
      const row = this.#running(id, actor, token, now);
      const over = this.#overBudget(row, now, actor);
      if (over) return over;
      if (this.#one("SELECT 1 FROM effects WHERE task_id = ? AND result IS NULL", id)) fail("refused", "effect_not_closed");
      this.#inside(row.doc, body);
      const text = canonical(body);
      const d = this.#digestOf(JSON.parse(text));
      if (!/^[0-9a-f]{64}$/.test(d)) fail("internal", "bad_candidate_digest");
      this.#run("UPDATE tasks SET candidate = ?, candidate_body = ?, context = ? WHERE id = ?", d, text, canonical(context), id);
      this.#event(id, now, actor.id, "candidate_sealed", { digest: d });
      return d;
    });
  }

  /** Records one review. A second one of the same kind, or by an author or the other reviewer, is refused. */
  review(id, kind, given, now) {
    const decision = this.#trusted(given.decision, "review", now, id);
    const receipt = this.#trusted(given.receipt ?? null, "receipt", now, id);
    return this.#tx(() => {
      const row = this.#row(id);
      const need = this.#required(row.doc);
      if (row.doc.state !== "running" || !row.candidate) fail("refused", "nothing_to_review");
      this.#forward(row, now);
      if (this.#due(row, now) === "review") { this.#end(row, now, "expired", "review_overdue", "store"); return new DsiError("refused", "review_overdue"); }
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
      this.#once(row, decision, given.decision);
      this.#run("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?, ?)", id, kind, who.id, decision.outcome, canonical(given.decision), given.receipt ? canonical(given.receipt) : null, this.#authenticate ? 1 : 0);
      this.#event(id, now, who.id, "reviewed", { kind, outcome: decision.outcome });
      const all = this.#all("SELECT kind, outcome FROM reviews WHERE task_id = ?", id);
      if (all.length < need.length) return row.doc;
      const research = this.#compare(id);
      if (all.every((r) => r.outcome === "allow") && research && !research.agreed) return this.#toHuman(row, now, research.reason, "store", { answers: research.answers });
      if (all.every((r) => r.outcome === "allow")) return this.#end(row, now, "verified", this.#authenticate ? "reviews_passed" : "unsigned_reviews_passed", "store");
      if (all.every((r) => r.outcome === "deny")) return this.#end(row, now, "rejected", "reviews_denied", "store");
      return this.#toHuman(row, now, "reviews_disagree", "store", { outcomes: Object.fromEntries(all.map((r) => [r.kind, r.outcome])) });
    });
  }
  #receipt(row, r, who) {
    if (!r || problems("receipt", r).length) fail("refused", "receipt_required");
    const { doc } = row;
    if (r.task_id !== doc.id || r.subject.digest !== row.candidate || r.repo !== doc.target.repo || r.base_sha !== doc.target.base_sha) fail("drift", "receipt_for_another_candidate");
    if (!r.independent || !same(r.verifier.id, who.id)) fail("refused", "receipt_not_independent");
    if (!this.#all("SELECT actor FROM authors WHERE task_id = ?", doc.id).some((a) => same(a.actor, r.author.id))) fail("refused", "receipt_names_another_author");
    if (r.result !== "passed") fail("refused", "receipt_not_passed");
  }

  /**
   * A person resolves a stopped task. For a sealed candidate a person can settle a disagreement, but cannot
   * replace a missing review or a failed verification. Otherwise approval returns the task to the queue, and
   * the person states what happened to each uncertain write.
   */
  resolve(id, envelope, now, { effects = {} } = {}) {
    const decision = this.#person(envelope, now, id);
    return this.#tx(() => {
      const row = this.#row(id);
      if (row.doc.state !== "awaiting_human") fail("refused", "wrong_state", row.doc.state);
      const who = decision?.decided_by?.id ?? "unknown";
      const open = row.candidate ? [] : this.#all("SELECT key FROM effects WHERE task_id = ? AND result IS NULL", id).map((x) => x.key);
      const missing = decision?.outcome === "allow" && open.find((k) => typeof (Object.hasOwn(effects, k) ? effects[k] : null)?.done !== "boolean");
      if (missing) fail("refused", "effect_outcome_required", missing);
      const stated = decision?.outcome === "allow" ? Object.fromEntries(open.map((k) => [k, effects[k]])) : {};
      const subject = row.candidate ? { kind: row.doc.mode === "write" ? "patch" : "evidence", digest: row.candidate } : { kind: "task", digest: digest(returnSubject(row.doc, stated)) };
      if (!problems("decision", decision).length && (decision.subject.kind !== subject.kind || decision.subject.digest !== subject.digest)) fail("refused", "subject_changed");
      const denied = decision?.outcome === "deny";
      // The digest was compared above. The shared check covers kind, person, outcome and time.
      const v = decisionAllows({ ...decision, outcome: denied ? "allow" : decision?.outcome, subject: { kind: subject.kind, digest: digest(subject) } }, { kind: "human-approval", subjectKind: subject.kind, subject, at: now });
      if (!v.ok) fail("refused", v.reason);
      if (this.#all("SELECT actor AS id FROM authors WHERE task_id = ? UNION SELECT reviewer FROM reviews WHERE task_id = ?", id, id).some((a) => same(a.id, who))) fail("refused", "not_independent");
      this.#once(row, decision, envelope);
      if (denied) return this.#end(row, now, "rejected", "human_denied", who);
      if (row.candidate) {
        const reviews = this.#all("SELECT kind, outcome FROM reviews WHERE task_id = ?", id);
        if (reviews.length < this.#required(row.doc).length) fail("refused", "review_missing");
        if (reviews.find((r) => r.kind === "verification").outcome !== "allow") fail("refused", "verification_did_not_pass");
        return this.#end(row, now, "verified", "human_approved", who);
      }
      for (const { key } of this.#all("SELECT key FROM effects WHERE task_id = ? AND result IS NULL", id)) {
        if (effects[key]?.done === true) this.#run("UPDATE effects SET result = ? WHERE task_id = ? AND key = ?", canonical(effects[key].result ?? null), id, key);
        else this.#run("DELETE FROM effects WHERE task_id = ? AND key = ?", id, key);
      }
      this.#run("DELETE FROM locks WHERE task_id = ?", id);
      this.#run("UPDATE tasks SET attempts = 0, not_before = 0, runner = NULL, started_ms = NULL WHERE id = ?", id);
      return this.#save(row, now, { state: "scoped" }, who, "human_returned");
    });
  }

  /** Cancels a task and its unfinished subtasks. Their holders lose the right to write at once. */
  cancel(id, actor, now) {
    if (!steers(actor)) fail("refused", "not_allowed_to_cancel");
    return this.#tx(() => {
      const row = this.#row(id);
      if (TERMINAL_STATES.includes(row.doc.state)) return row.doc;
      this.#forward(row, now);
      for (const c of this.#all("SELECT id FROM tasks WHERE json_extract(doc, '$.parent') = ?", id)) {
        const child = this.#row(c.id);
        if (!TERMINAL_STATES.includes(child.doc.state)) this.#end(child, now, "expired", "parent_cancelled", actor.id);
      }
      return this.#end(row, now, "expired", "cancelled", actor.id);
    });
  }

  /**
   * Ends tasks past their wall budget and reclaims expired leases. The task keeps its checkpoint. After the last
   * attempt a person decides. When nothing is due it only reads, so waiting tasks do not hold up the others.
   */
  sweep(now) {
    if (this.rollback()) fail("drift", "store_rolled_back", "a person must adopt it");
    if (!this.#look(() => this.#held().some((r) => this.#due(r, now)))) return [];
    return this.#tx(() => {
      const out = [];
      for (const row of this.#held()) {
        const why = this.#due(row, now);
        if (!why) continue;
        out.push(row.id);
        if (why === "review") { this.#end(row, now, "expired", "review_overdue", "store"); continue; }
        if (why === "wall") { this.#end(row, now, "expired", "wall_budget_exhausted", "store"); continue; }
        this.#run("DELETE FROM locks WHERE task_id = ?", row.id);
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

  /** The research of a task, or null when it has none. Every question needs one answer that all its hypotheses gave. */
  #compare(parentId) {
    const kids = this.#all("SELECT id, candidate_body, comparison, doc FROM tasks WHERE json_extract(doc, '$.parent') = ? AND comparison IS NOT NULL ORDER BY id", parentId).map((k) => ({ ...k, state: JSON.parse(k.doc).state }));
    if (kids.length < 2) return null;
    const good = kids.filter((k) => k.state === "verified").map((k) => ({ id: k.id, question: k.comparison, answer: JSON.parse(k.candidate_body).answer ?? null }));
    const by = [...new Set(kids.map((k) => k.comparison))].map((q) => new Set(good.filter((g) => g.question === q).map((g) => canonical(g.answer))));
    const conflict = by.some((a) => a.size > 1), agreed = good.length === kids.length && !conflict && good.every((g) => g.answer !== null);
    return { agreed, finished: kids.every((k) => TERMINAL_STATES.includes(k.state)), reason: conflict ? "conflicting_research" : "incomplete_research", answers: good, questions: by.length };
  }
  /**
   * Compares verified subtasks that answered one question. Different answers go to a person with both sides. With several
   * questions, `answer` maps each one to its answer. A parent cannot become verified while this comparison fails.
   */
  reconcile(parentId, now) {
    return this.#tx(() => {
      const parent = this.#row(parentId);
      const r = this.#compare(parentId) ?? fail("refused", "nothing_to_compare"), from = r.answers.map((g) => g.id);
      if (!r.finished) fail("refused", "subtasks_not_finished");
      if (r.agreed) return { agreed: true, answer: r.questions === 1 ? r.answers[0].answer : Object.fromEntries(r.answers.map((g) => [g.question, g.answer])), from };
      if (!TERMINAL_STATES.includes(parent.doc.state) && parent.doc.state !== "awaiting_human") {
        this.#run("DELETE FROM locks WHERE task_id = ?", parentId);
        this.#toHuman(parent, now, r.reason, "store", { answers: r.answers });
      }
      return { agreed: false, answer: null, from };
    });
  }
}
