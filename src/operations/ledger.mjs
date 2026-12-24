// The append-only operation ledger. Workflow state is only ever derived from it, so there is no second copy to disagree with.
//
// Each event carries the hash of the one before it. The last hash is also kept in a second file, the anchor, that is
// committed in the same transaction and must not share a backup with the ledger. A ledger that is behind its anchor
// was restored from an old copy: it refuses every change until a person adopts it.
import { DatabaseSync } from "node:sqlite";
import { chmodSync, existsSync, mkdirSync } from "node:fs";
import path from "node:path";
import { canonical, compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { problems } from "../contracts/index.mjs";
import { check, LIMITS, STATES } from "./states.mjs";
import { OPERATIONS } from "./operations.mjs";

const ZERO = "0".repeat(64);
const GLOBAL = "@ledger";
const DDL = `
CREATE TABLE events (seq INTEGER PRIMARY KEY, wf TEXT NOT NULL, type TEXT NOT NULL, ref TEXT, at INTEGER NOT NULL, body TEXT NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL) STRICT;
CREATE INDEX events_wf ON events (wf, seq);
CREATE UNIQUE INDEX events_ref ON events (ref) WHERE ref IS NOT NULL;
CREATE TRIGGER events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'append_only'); END;
CREATE TRIGGER events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'append_only'); END;`;
const hashOf = (e) => sha256(canonical({ seq: e.seq, wf: e.wf, type: e.type, ref: e.ref, at: e.at, body: e.body, prev: e.prev }));

/** Folds one event into a workflow view. */
function apply(v, { seq, type, at, body: b }) {
  v.seq = seq; v.updated_at = at;
  if (type === "created") Object.assign(v, b, { state: "task_proposed", entered_at: at, created_at: at });
  else if (type === "lease") v.lease = b;
  else if (type === "intent") {
    const o = v.ops[b.key] ??= { key: b.key, kind: b.kind, args: b.args, attempts: 0, tries: 0, ambiguous: false, result: null };
    Object.assign(o, { state: "pending", attempts: o.attempts + 1, tries: o.tries + 1, grant: b.grant });
  } else if (type === "outcome") {
    const o = v.ops[b.key];
    Object.assign(o, { state: b.state, result: b.result, code: b.code, via: b.via, ambiguous: o.ambiguous || b.ambiguous });
    if (b.state === "confirmed") {
      const spec = OPERATIONS[o.kind];
      if (spec.reversed_by) v.live.push({ key: o.key, kind: o.kind, target: b.result.target });
      if (spec.reverses) v.live = v.live.filter((x) => !(spec.reverses.includes(x.kind) && x.target === b.result.target));
      if (spec.residue) v.residue.push({ key: o.key, kind: o.kind });
    }
  } else if (type === "rollback") v.rolling_back = b;
  else if (type === "observed") v.observed.push(b);
  else if (type === "transition") {
    const f = b.facts;
    if (b.event === "escalate") { v.escalated_from = v.state; v.reason = f.reason; v.escalations += 1; v.escalated_seq = seq; }
    if (b.event === "propose_branch") { v.branch = f.branch; v.head = v.base_sha; }
    if (b.event === "prepare_commit" || b.event === "revise") {
      Object.assign(v, { head: f.head, patch_digest: f.patch_digest, files: f.files, reruns: 0, failure: null, release_digest: null, receipt: null, asked_at: null, reopened: 0 });
      v.candidates.push(f.patch_digest); if (b.event === "revise") v.round += 1;
    }
    if (b.event === "pass_tests" || b.event === "fail_tests") v.receipt = f.receipt;
    if (b.event === "open_draft") v.pull = f.pull;
    if (b.event === "request_review" || b.event === "replace_reviewers") v.reviewers = f.reviewers;
    if (b.event === "accept_review" || b.event === "request_changes" || b.event === "reopen_review") v.verdict = f.verdict;
    if (b.event === "fail_ci") { v.failure = f.analysis.kind; v.analysis = f.analysis; }
    if (b.event === "rerun_ci") v.reruns += 1;
    if (b.event === "prepare_release") { v.release = f.release; v.release_digest = f.release.release_digest; v.releases += 1; }
    // The wait for a person counts from the first request for this candidate, also when a review is renewed meanwhile.
    if (b.event === "await_decision") v.asked_at ??= at;
    if (b.event === "resume") { v.reason = null; v.asked_at = null; v.reopened = 0; for (const o of Object.values(v.ops)) o.tries = 0; }
    if (b.event === "reopen_review") v.reopened += 1;
    if (b.event === "abort") v.reason = f.reason;
    v.state = b.to; v.entered_at = at;
  }
  return v;
}
const blank = (id) => ({ id, seq: 0, state: null, ops: {}, live: [], residue: [], observed: [], candidates: [], round: 0, reruns: 0, reopened: 0, releases: 0, escalations: 0, reviewers: [], lease: null, rolling_back: null, escalated_from: null, escalated_seq: null, reason: null, failure: null, analysis: null, branch: null, head: null, patch_digest: null, files: [], pull: null, receipt: null, verdict: null, release: null, release_digest: null, asked_at: null });

export class Ledger {
  #db; #views = new Map(); #authority;
  /** dir and anchorDir must be separate and must not be backed up together. Without an authority nothing can be approved. */
  constructor({ dir, anchorDir, authority = null }) {
    this.#authority = authority;
    if (path.resolve(dir) === path.resolve(anchorDir)) fail("usage", "anchor_not_separate");
    const [file, anchor] = [path.join(dir, "operations.sqlite"), path.join(anchorDir, "operations-anchor.sqlite")];
    const fresh = !existsSync(file);
    if (fresh !== !existsSync(anchor)) fail(fresh ? "drift" : "unavailable", fresh ? "ledger_missing" : "anchor_missing");
    for (const d of [dir, anchorDir]) { mkdirSync(d, { recursive: true, mode: 0o700 }); chmodSync(d, 0o700); }
    const db = this.#db = new DatabaseSync(file);
    try {
      // Rollback-journal mode: SQLite commits two attached files together only in this mode.
      db.exec("PRAGMA busy_timeout = 10000; PRAGMA journal_mode = DELETE; PRAGMA synchronous = FULL; PRAGMA trusted_schema = OFF;");
      db.prepare("ATTACH DATABASE ? AS anchor").run(anchor);
      db.exec("PRAGMA anchor.journal_mode = DELETE; PRAGMA anchor.synchronous = FULL;");
      if (!db.prepare("SELECT 1 FROM sqlite_schema WHERE name = 'events'").get()) {
        db.exec("BEGIN IMMEDIATE");
        if (!db.prepare("SELECT 1 FROM sqlite_schema WHERE name = 'events'").get()) {
          db.exec(DDL);
          db.exec("CREATE TABLE anchor.floor (id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL, hash TEXT NOT NULL) STRICT");
          db.prepare("INSERT INTO anchor.floor VALUES (1, 0, ?)").run(ZERO);
        }
        db.exec("COMMIT");
      }
      db.prepare("SELECT seq, hash FROM anchor.floor").get();
    } catch (e) { db.close(); if (e?.name === "DsiError") throw e; fail("unavailable", "ledger_unreadable"); }
  }
  close() { this.#db.close(); }

  #floor() { return this.#db.prepare("SELECT seq, hash FROM anchor.floor").get(); }
  #last() { return this.#db.prepare("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1").get() ?? { seq: 0, hash: ZERO }; }
  /** True when this file is not the one that the anchor saw last. */
  restored() { const [f, l] = [this.#floor(), this.#last()]; return f.seq !== l.seq || f.hash !== l.hash; }

  #tx(fn, { allowRestored = false } = {}) {
    try { this.#db.exec("BEGIN IMMEDIATE"); } catch { fail("unavailable", "ledger_busy"); }
    try {
      if (!allowRestored && this.restored()) fail("drift", "history_was_restored");
      const out = fn();
      this.#db.exec("COMMIT");
      return out;
    } catch (e) {
      this.#db.exec("ROLLBACK"); this.#views.clear();
      if (e?.code === "ERR_SQLITE_ERROR") fail(/UNIQUE/.test(e.message) ? "refused" : "unavailable", /UNIQUE/.test(e.message) ? "already_recorded" : "ledger_write_failed");
      throw e;
    }
  }
  #append(wf, type, at, body, ref = null) {
    if (!Number.isSafeInteger(at)) fail("usage", "invalid_time");
    const last = this.#last();
    const e = { seq: last.seq + 1, wf, type, ref, at, body: canonical(body), prev: last.hash };
    const hash = hashOf(e);
    this.#db.prepare("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)").run(e.seq, wf, type, ref, at, e.body, e.prev, hash);
    this.#db.prepare("UPDATE anchor.floor SET seq = ?, hash = ?").run(e.seq, hash);
    return e.seq;
  }

  events(wf, after = 0) { return this.#db.prepare("SELECT seq, wf, type, ref, at, body FROM events WHERE wf = ? AND seq > ? ORDER BY seq").all(wf, after).map((e) => ({ ...e, body: JSON.parse(e.body) })); }
  workflows() { return this.#db.prepare("SELECT DISTINCT wf FROM events WHERE type = 'created' ORDER BY wf").all().map((r) => r.wf); }
  #view(wf) {
    const v = this.#views.get(wf) ?? blank(wf);
    for (const e of this.events(wf, v.seq)) apply(v, e);
    if (!v.state) fail("usage", "unknown_workflow");
    this.#views.set(wf, v);
    return v;
  }
  /** A copy: changing it changes nothing. */
  view(wf) { return structuredClone(this.#view(wf)); }

  /** halted: nobody may start an effect. generation: approvals given before the last adoption are void. */
  status() {
    let halted = false; let generation = 1;
    for (const { type } of this.#db.prepare("SELECT type FROM events WHERE wf = ? ORDER BY seq").all(GLOBAL)) { if (type === "halted" || type === "adopted") halted = true; if (type === "resumed") halted = false; if (type === "adopted") generation += 1; }
    return { halted, generation };
  }
  #running() { if (this.status().halted) fail("refused", "emergency_stop"); }
  #held(v, fence, now) { if (!v.lease || v.lease.fence !== fence) fail("drift", "lease_lost"); if (now >= v.lease.expires_at) fail("drift", "lease_expired"); }

  create(wf, body, now) {
    if (!/^wf\.[a-z0-9-]{1,80}$/.test(wf)) fail("usage", "invalid_workflow_id");
    if (problems("task", body.task).length) fail("usage", "invalid_task");
    return this.#tx(() => { this.#running(); return this.#append(wf, "created", now, body, `workflow:${wf}`); });
  }
  /** One worker per workflow. The fence only rises, so a worker that was replaced can write nothing more. */
  acquire(wf, holder, ttl, now) {
    return this.#tx(() => {
      const v = this.#view(wf);
      if (v.lease && v.lease.holder !== holder && now < v.lease.expires_at) fail("refused", "workflow_is_leased");
      const fence = (v.lease?.fence ?? 0) + 1;
      this.#append(wf, "lease", now, { holder, fence, expires_at: now + ttl });
      return fence;
    });
  }
  /**
   * Tries a transition. A denial changes nothing and is thrown with its reason.
   * signed: { envelope, action } for a transition that a person decides.
   */
  transition(wf, fence, event, given, now, { signed = null } = {}) {
    return this.#tx(() => {
      const v = this.#view(wf);
      this.#held(v, fence, now);
      if (this.status().halted && !["escalate"].includes(event)) fail("refused", "emergency_stop");
      if (given.approval !== undefined) fail("refused", "approval_claimed");
      if (signed && ({ complete: "release", escalate: "release", resume: "resume" })[event] !== signed.action) fail("refused", "approval_for_something_else");
      const s = signed && this.#signed(signed.envelope, signed.action, v, now);
      const approval = s?.approval ?? (event === "roll_back" ? v.rolling_back?.approval : undefined);
      const facts = approval ? { ...given, approval } : given;
      const c = check(v, event, facts);
      if (!c.ok) fail("refused", c.reason, event);
      this.#append(wf, "transition", now, { event, from: v.state, to: c.to, facts }, s?.ref ?? null);
      return c.to;
    });
  }
  /** Announces an effect before it is sent. Returns the attempt number. */
  intend(wf, fence, { key, kind, args, grant }, now) {
    return this.#tx(() => {
      const v = this.#view(wf);
      this.#running(); this.#held(v, fence, now);
      const spec = OPERATIONS[kind] ?? fail("refused", "operation_disabled");
      if (STATES[v.state] === "terminal") fail("refused", "workflow_is_finished");
      if (v.state === "escalated" && !(v.rolling_back && spec.reverses)) fail("refused", "workflow_is_escalated");
      const o = v.ops[key];
      if (o && o.state !== "rejected" && o.state !== "absent") fail("refused", `operation_${o.state}`);
      // An undo is tried a few times per request of a person. A limit here would make a failed rollback final.
      if (!spec.reverses && (o?.tries ?? 0) >= LIMITS.attempts) fail("refused", "attempts_exhausted");
      if (!spec.reverses && Object.keys(v.ops).length >= LIMITS.operations) fail("refused", "operation_budget_exhausted");
      const attempt = (o?.attempts ?? 0) + 1;
      this.#append(wf, "intent", now, { key, kind, args, grant, attempt }, `intent:${key}:${attempt}`);
      return attempt;
    });
  }
  /**
   * Records what happened to an announced effect. It needs no lease and works during a stop, because hiding an effect is worse.
   * confirmed: it happened. rejected: it certainly did not. absent: it is not there and may be sent again. unknown: a person must look.
   */
  settle(wf, key, { state, result = null, code = null, via, ambiguous = false }, now) {
    if (!["confirmed", "rejected", "absent", "unknown"].includes(state)) fail("usage", "invalid_outcome");
    return this.#tx(() => {
      const o = this.#view(wf).ops[key] ?? fail("usage", "outcome_without_intent");
      if (!["pending", "unknown"].includes(o.state)) { if (o.state === state) return null; fail("refused", "outcome_already_recorded"); }
      return this.#append(wf, "outcome", now, { key, state, result, code, via, ambiguous });
    });
  }
  /** Records an inbound delivery once. False for a repeat; the same id with other content is refused. */
  observe(wf, { delivery, type, payload_digest }, now) {
    return this.#tx(() => {
      const old = this.#db.prepare("SELECT body FROM events WHERE ref = ?").get(`delivery:${delivery}`);
      if (old) { if (JSON.parse(old.body).payload_digest !== payload_digest) fail("refused", "delivery_id_reused"); return false; }
      this.#view(wf);
      this.#append(wf, "observed", now, { delivery, type, payload_digest }, `delivery:${delivery}`);
      return true;
    });
  }
  /**
   * Checks a signed approval. The ledger works out itself what must have been signed, so no caller can claim an approval
   * or choose its subject. Each one is used once: its id is unique in the ledger.
   */
  #signed(envelope, action, v, now) {
    if (!this.#authority) fail("refused", "no_authority");
    const st = this.status();
    const subject = action === "release" ? v.release_digest : action === "adopt" ? adoptionSubject(this) : action === "resume_all" ? stopSubject(this) : resolutionSubject(v, action);
    const code = this.#authority.verify(envelope, { kind: "human-approval", subject_kind: action === "release" ? "release" : "task", subject, action, epoch: st.generation, now });
    if (code) fail("refused", `approval_${code}`);
    const d = envelope.decision;
    return { ref: `approval:${d.id}`, approval: { verified: true, by: d.decided_by.id, by_kind: d.decided_by.kind, outcome: d.outcome, digest: digest(envelope), simulated: this.#authority.kind === "mock" } };
  }
  #allowed(envelope, action, v, now) { const s = this.#signed(envelope, action, v, now); if (s.approval.outcome !== "allow") fail("refused", "person_allowed_it"); return s; }

  startRollback(wf, fence, envelope, now) {
    return this.#tx(() => {
      const v = this.#view(wf);
      this.#running(); this.#held(v, fence, now);
      if (v.state !== "escalated") fail("refused", "transition_not_allowed");
      if (v.rolling_back) fail("refused", "rollback_in_progress");
      const { approval, ref } = this.#allowed(envelope, "rollback", v, now);
      return this.#append(wf, "rollback", now, { approval }, ref);
    });
  }
  /** Stopping needs no approval. Repeating it is harmless. */
  halt({ by, reason }, now) { return this.#tx(() => (this.status().halted ? null : this.#append(GLOBAL, "halted", now, { by, reason })), { allowRestored: true }); }
  resumeAll(envelope, now) {
    return this.#tx(() => { if (!this.status().halted) fail("refused", "not_stopped"); const { approval, ref } = this.#allowed(envelope, "resume_all", null, now); return this.#append(GLOBAL, "resumed", now, { approval }, ref); });
  }
  /**
   * Accepts a restored copy. Its later history is lost, so every unfinished workflow goes to a person, every announced
   * effect becomes unknown, approvals of the old generation are void and the ledger stays stopped until a person resumes it.
   */
  adopt(envelope, now) {
    return this.#tx(() => {
      if (!this.restored()) fail("refused", "history_is_current");
      if (this.#verifyChain()) fail("refused", "ledger_damaged");
      const { approval, ref } = this.#allowed(envelope, "adopt", null, now);
      const floor = this.#floor();
      this.#append(GLOBAL, "adopted", now, { approval, lost_after: this.#last().seq, anchor_seq: floor.seq, anchor_hash: floor.hash }, ref);
      const open = this.workflows().filter((w) => STATES[this.#view(w).state] !== "terminal");
      for (const w of open) {
        const v = this.#view(w);
        for (const o of Object.values(v.ops)) if (o.state === "pending") this.#append(w, "outcome", now, { key: o.key, state: "unknown", result: null, code: "history_was_restored", via: "adoption", ambiguous: true });
        // Whoever held the lease acted on history that no longer exists.
        this.#append(w, "lease", now, { holder: "@adoption", fence: (v.lease?.fence ?? 0) + 1_000_000, expires_at: now });
        if (v.state !== "escalated") this.#append(w, "transition", now, { event: "escalate", from: v.state, to: "escalated", facts: { reason: "history_was_restored" } });
      }
      return open;
    }, { allowRestored: true });
  }
  #verifyChain() {
    let prev = ZERO; let seq = 0;
    for (const e of this.#db.prepare("SELECT * FROM events ORDER BY seq").iterate()) {
      if (e.seq !== seq + 1 || e.prev !== prev || hashOf(e) !== e.hash) return { at: e.seq };
      prev = e.hash; seq = e.seq;
    }
    return null;
  }
  verify() { const broken = this.#verifyChain(); const last = this.#last(); return { ok: !broken && !this.restored(), events: last.seq, head: last.hash, broken_at: broken?.at ?? null, restored: this.restored(), floor: this.#floor().hash }; }
}
/** What a person signs to adopt a restored copy: exactly this state of both files. */
export const adoptionSubject = (l) => { const { events, head, floor } = l.verify(); return digest({ schema: "dsi.adoption.v1", events, head, floor }); };
/** What a person signs to end a stop: this ledger as it is now. Anything recorded meanwhile needs a new look. */
export const stopSubject = (l) => { const { events, head } = l.verify(); return digest({ schema: "dsi.resume-all.v1", events, head }); };
/** What a person signs to move a stopped workflow: this action in exactly this state. */
export const resolutionSubject = (v, action) => {
  const unclear = Object.values(v.ops).filter((o) => o.state === "unknown" || o.state === "pending").map((o) => o.key).sort(compare);
  return digest({ schema: "dsi.resolution.v1", workflow: v.id, action, seq: v.escalated_seq, reason: v.reason, live: v.live.map((l) => l.target).sort(compare), unclear });
};
