// Turns one verified decision into at most one effect, and remembers it.
//
// The records live in the broker's anchor file, for three reasons: they commit
// in the same transaction as the halt, the epoch and the revocations; a backup
// never contains them, so a restore cannot make a used decision fresh; and
// there is no second store that could disagree.
//
//   begin   verify, consume, record 'started'          one transaction
//   check   immediately before the effect              still allowed?
//   effect  outside any transaction
//   finish  record 'done', 'not_done' or 'unknown'     one transaction
//
// A crash after begin leaves 'started'. Nothing repeats the effect: somebody
// finds out what happened (reconcile), or a person states it (resolve).
import { randomBytes } from 'node:crypto';
import { AuthorityError } from '../../policy/capabilities/authority.mjs';
import { loadPolicy } from '../../policy/capabilities/policy.mjs';
import { isCount } from '../../policy/capabilities/shapes.mjs';
import { digest, sha256 } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { checkDecision, isRequest, operationKey } from './decision.mjs';
import { loadTrustPolicy } from './trust-policy.mjs';

const DDL = [
  'CREATE TABLE anchor.trust (id INTEGER PRIMARY KEY CHECK (id = 1), epoch INTEGER NOT NULL, digest TEXT NOT NULL)',
  `CREATE TABLE anchor.operations (op_key TEXT NOT NULL, attempt INTEGER NOT NULL, decision_id TEXT NOT NULL UNIQUE, envelope_digest TEXT NOT NULL, operation TEXT NOT NULL, actor TEXT NOT NULL, reviewer TEXT NOT NULL,
    keyid TEXT NOT NULL, assurance TEXT NOT NULL, epoch INTEGER NOT NULL, ends INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('started','done','not_done','unknown')), token_hash TEXT NOT NULL, started_at INTEGER NOT NULL,
    deadline INTEGER NOT NULL, finished_at INTEGER, result_digest TEXT, code TEXT, conflict INTEGER NOT NULL DEFAULT 0, begin_audit TEXT NOT NULL, end_audit TEXT, PRIMARY KEY (op_key, attempt))`,
];
class Refusal extends Error { constructor(code) { super(code); this.code = code; } }
const refuse = (code) => { throw new Refusal(code); };
const utc = (ms) => new Date(ms).toISOString();
const safeDigest = (v) => { try { return digest(v ?? null); } catch { return null; } };
const codeOf = (e) => (e instanceof DsiError && /^[a-z][a-z0-9_]{0,79}$/.test(e.code) ? e.code : 'effect_failed');

/** The code of a record whose service has not asked who decided. */
const UNASKED = 'authentication_missing';

export class Ledger {
  #a; #trust; #backward = loadPolicy().policy.clock.max_backward_ms;

  /** The first policy of a new authority is host configuration. Every later one needs adoptPolicy(). */
  static install({ authority, policy }) {
    const trust = loadTrustPolicy(policy);
    authority.tx((now) => {
      if (authority.get("SELECT 1 x FROM anchor.sqlite_master WHERE name = 'trust'")) throw new AuthorityError('trust_policy_exists');
      for (const sql of DDL) authority.run(sql);
      authority.run('INSERT INTO anchor.trust VALUES (1, ?, ?)', trust.epoch, trust.digest);
      authority.audit({ at: now, event: 'trust.install', policy: trust.digest, trust_epoch: trust.epoch, code: 'done' });
    });
    return new Ledger({ authority, policy });
  }

  constructor({ authority, policy }) {
    this.#a = authority; this.#trust = loadTrustPolicy(policy);
    if (!authority.get("SELECT 1 x FROM anchor.sqlite_master WHERE name = 'trust'")) throw new AuthorityError('trust_policy_missing');
    if (!this.#current()) throw new DsiError('drift', 'trust_policy_not_current');
  }

  get trust() { return this.#trust; }
  get authority() { return this.#a; }
  // Another process can adopt a new policy at any time.
  #current() { const t = this.#a.get('SELECT * FROM anchor.trust'); return t?.digest === this.#trust.digest && t.epoch === this.#trust.epoch; }
  #context(now, meta) { return { trust: this.#trust, authorityEpoch: meta.epoch, now, revoked: (kind, id) => this.#a.isRevoked(kind, id) }; }

  /** One transaction. A refusal rolls back, then is audited by itself. The clock never runs backwards for a decision. */
  #tx(event, fields, fn) {
    try {
      return this.#a.tx((raw, meta) => {
        if (!isCount(raw) || raw < meta.last_seen_ms - this.#backward) refuse('clock_invalid');
        this.#a.observeTime(raw);
        return fn(Math.max(raw, meta.last_seen_ms), meta);
      });
    } catch (e) {
      const code = e instanceof Refusal || ['halted', 'authority_busy'].includes(e?.code) ? e.code : 'authority_unavailable'; let audit_id = null;
      try {
        audit_id = this.#a.tx((raw, meta) => {
          const good = code !== 'clock_invalid' && isCount(raw);
          if (good) this.#a.observeTime(raw);
          return this.#a.audit({ at: Math.max(meta.last_seen_ms, good ? raw : 0), event, ...fields, code });
        });
      } catch (x) { if (code === 'halted' || x?.code === 'halted') this.#a.noteRefusal({ event, ...fields, code }); /* else nothing can be recorded: still a refusal */ }
      return { status: 'refused', code, audit_id };
    }
  }
  // Only registered names and digests reach the audit.
  #fields(r) { return isRequest(r) ? { operation: r.operation, op: operationKey(r), task: sha256(r.task_id) } : { operation: null, op: null, task: null }; }
  #last(op) { return this.#a.get('SELECT * FROM anchor.operations WHERE op_key = ? ORDER BY attempt DESC LIMIT 1', op); }

  /** Who wrote for this task according to the broker, on top of what the caller says. */
  #authors(request) { return [...new Set([...request.authors, ...this.#a.all("SELECT actor FROM duties WHERE task_id = ? AND duty = 'write'", request.task_id).map((d) => d.actor)])]; }

  #begin(envelope, request, now, meta) {
    if (meta.halted) refuse('halted');
    if (!this.#current()) refuse('trust_policy_changed');
    if (!isRequest(request)) refuse('request_malformed');
    const v = checkDecision(envelope, { ...request, authors: this.#authors(request) }, this.#context(now, meta));
    const op_key = operationKey(request); const envelope_digest = v.code === null ? digest(envelope) : null;
    if (v.code !== null) refuse(v.code);
    const { decision: d } = v.statement;
    const last = this.#last(op_key);
    // A second delivery learns the state. It never runs the effect.
    if (last?.state === 'done') return { status: 'already_done', op_key, result_digest: last.result_digest };
    if (last && last.state !== 'not_done') return { status: last.state === 'unknown' ? 'unknown' : 'in_progress', op_key };
    if (this.#a.get('SELECT 1 x FROM anchor.operations WHERE decision_id = ?', d.id) || this.#a.get('SELECT 1 x FROM approvals_used WHERE approval_id = ?', d.id)) refuse('decision_used');
    const token = randomBytes(32).toString('hex'); const attempt = (last?.attempt ?? 0) + 1; const ends = Date.parse(d.expires_at);
    const deadline = Math.min(now + this.#trust.policy.operations[request.operation].max_run_ms, ends);
    const audit = this.#a.audit({ at: now, event: 'operation.begin', ...this.#fields(request), attempt, actor: request.actor, reviewer: d.decided_by.id, decision: sha256(d.id), envelope: envelope_digest, assurance: v.assurance, code: 'allowed' });
    this.#a.run("INSERT INTO anchor.operations (op_key, attempt, decision_id, envelope_digest, operation, actor, reviewer, keyid, assurance, epoch, ends, state, token_hash, started_at, deadline, begin_audit) VALUES (?,?,?,?,?,?,?,?,?,?,?,'started',?,?,?,?)",
      op_key, attempt, d.id, envelope_digest, request.operation, request.actor, d.decided_by.id, v.keyid, v.assurance, meta.epoch, ends, sha256(token), now, deadline, audit);
    return { status: 'started', ticket: Object.freeze({ op_key, attempt, token, deadline }), decision: d, assurance: v.assurance };
  }

  /** Verifies and consumes. Only the status 'started' carries a ticket, and one decision gives at most one. */
  begin(envelope, request) { return this.#tx('operation.begin', this.#fields(request), (now, meta) => this.#begin(envelope, request, now, meta)); }

  #row(t) {
    const r = this.#a.get('SELECT * FROM anchor.operations WHERE op_key = ? AND attempt = ?', String(t?.op_key), isCount(t?.attempt) ? t.attempt : -1);
    return r && typeof t.token === 'string' && r.token_hash === sha256(t.token) ? r : null;
  }
  // Why a started operation may no longer have its effect, or null.
  #lost(r, now, meta) {
    if (meta.halted) return 'halted';
    if (r.state !== 'started') return 'operation_not_started';
    if (r.epoch !== meta.epoch) return 'authority_epoch_changed';
    if (!this.#current()) return 'trust_policy_changed';
    if (now >= r.deadline) return 'operation_deadline';
    return this.#withdrawn(r) ?? (this.#trust.aliasesOf(r.actor).some((id) => this.#a.isRevoked('actor', id)) ? 'actor_withdrawn' : null);
  }
  // Whether the signature behind a record has been withdrawn, by revocation or by a newer trust policy.
  #withdrawn(r) {
    const key = this.#trust.keyOf(r.keyid);
    if (key?.status !== 'active' || this.#a.isRevoked('signing-key', r.keyid) || this.#a.isRevoked('actor', key.issuer)) return 'key_withdrawn';
    if (this.#trust.principal(r.reviewer)?.status !== 'active' || this.#trust.aliasesOf(r.reviewer).some((id) => this.#a.isRevoked('actor', id))) return 'reviewer_withdrawn';
    return this.#a.isRevoked('approval', r.decision_id) ? 'decision_revoked' : null;
  }
  /**
   * For a decision that others rely on later, such as a rights grant: null while it is recorded as done and nobody has
   * withdrawn it. Uses nothing up. The executor who recorded it does not matter any more.
   */
  standing(request) {
    if (this.#a.stopping()) return 'halted';
    return this.#a.read(() => {
      const r = isRequest(request) ? this.#last(operationKey(request)) : null; const meta = this.#a.meta(); const floor = this.#a.floor();
      if (meta.generation !== floor.generation || meta.epoch !== floor.epoch) return 'authority_unavailable';
      if (meta.halted) return 'halted';
      if (!this.#current()) return 'trust_policy_changed';
      return r?.state !== 'done' || r.conflict ? 'not_recorded' : this.#withdrawn(r);
    });
  }
  /** Null while the effect may still happen, else a code. Call it immediately before the point of no return. */
  check(ticket) {
    const out = this.#tx('operation.check', {}, (now, meta) => { const r = this.#row(ticket) ?? refuse('operation_unknown'); const why = this.#lost(r, now, meta); if (why) refuse(why); return null; });
    return out?.code ?? null;
  }

  // Recording what happened needs no authority: it works while halted and with a wrong clock.
  #record(r, state, { result_digest = null, code = null, by, found = false }, raw, meta) {
    const at = Math.max(isCount(raw) ? raw : 0, meta.last_seen_ms);
    const cur = this.#a.get('SELECT * FROM anchor.operations WHERE op_key = ? AND attempt = ?', r.op_key, r.attempt);
    if (cur.state === 'done' || cur.state === state) return cur.state;
    // The service has not asked who decided, or nobody knows that it did. Even if the effect is there, it must never count as
    // signed. Somebody has to remove it and record "not_done". The mark stays then, for a service that stores something late.
    const unasked = cur.code === UNASKED;
    if (unasked && state === 'done') state = 'unknown';
    if (cur.state === state) return state;
    // Before the deadline the executor may still be about to act, so nobody else may say that it did not.
    if (found && state === 'not_done' && cur.state === 'started' && at < cur.deadline) return 'in_progress';
    // The effect did happen although somebody had recorded that it did not.
    const conflict = cur.state === 'not_done' ? 1 : 0;
    const audit = this.#a.audit({ at, event: conflict ? 'operation.conflict' : 'operation.end', op: r.op_key, attempt: r.attempt, state, by, result: result_digest, code: unasked && state === 'unknown' ? UNASKED : code ?? state });
    this.#a.run('UPDATE anchor.operations SET state = ?, finished_at = ?, result_digest = ?, code = ?, conflict = MAX(conflict, ?), end_audit = ? WHERE op_key = ? AND attempt = ?', state, at, result_digest, unasked ? UNASKED : code, conflict, audit, r.op_key, r.attempt);
    return state;
  }
  /** Returns the recorded state. Throws when it cannot be written; the record then still says 'started'. */
  finish(ticket, state, { result = null, code = null } = {}) {
    if (!['done', 'not_done', 'unknown'].includes(state)) throw new DsiError('usage', 'operation_state');
    const r = this.#row(ticket);
    if (!r) throw new DsiError('refused', 'operation_unknown');
    if (state !== 'done' && r.state !== 'started') return r.state;
    const what = { result_digest: state === 'done' ? safeDigest(result) : null, code, by: 'executor' };
    return this.#a.tx((now, meta) => this.#record(r, state, what, now, meta), { whileStopping: true });
  }

  /**
   * The whole flow. effect: { scope: 'local'|'simulated', perform({ check, idempotency_key, signal, decision }), probe? }
   * probe() → 'done' | 'not_done' | anything else for unknown. It runs only after perform() has failed.
   * Real external effects are refused before the decision is used.
   */
  async run(envelope, request, effect, { faults = () => {} } = {}) {
    // effect.asks: the service has to check the decision itself. Until perform() calls confirm(), the record says that it did not.
    if (!['local', 'simulated'].includes(effect?.scope)) return { status: 'refused', code: 'real_effect_not_authorized', audit_id: null };
    const b = this.#tx('operation.begin', this.#fields(request), (now, meta) => {
      const x = this.#begin(envelope, request, now, meta);
      if (x.status === 'started' && effect.asks) this.#a.run('UPDATE anchor.operations SET code = ? WHERE op_key = ? AND attempt = ?', UNASKED, x.ticket.op_key, x.ticket.attempt);
      return x;
    });
    if (b.status !== 'started') return b;
    const { ticket: t, decision, assurance } = b; const base = { op_key: t.op_key, assurance, scope: effect.scope, qualified: false };
    faults('begun');
    const why = this.check(t);
    if (why) { this.finish(t, 'not_done', { code: why }); return { status: 'not_done', code: why, ...base }; }
    let state; let result = null; let code = null; const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), Math.max(0, t.deadline - this.#a.meta().last_seen_ms)); timer.unref();
    try { result = await effect.perform({ check: () => this.check(t), idempotency_key: t.op_key, signal: stop.signal, decision, confirm: () => this.#confirm(t) }); state = 'done'; } catch (e) {
      code = codeOf(e);
      try { state = await effect.probe?.(); } catch { state = 'unknown'; }
      if (!['done', 'not_done'].includes(state)) state = 'unknown';
    } finally { clearTimeout(timer); }
    faults('performed');
    try { const recorded = this.finish(t, state, { result, code }); if (state === 'done' && recorded === 'unknown') { state = recorded; code = UNASKED; } } catch { return { status: 'unknown', code: 'outcome_not_recorded', ...base }; }
    return { status: state, code, ...(state === 'done' ? { result } : {}), ...base };
  }

  // Once somebody has recorded how it ended, the service is too late and must not store anything.
  #confirm(ticket) { this.#a.tx(() => { const r = this.#row(ticket); if (r?.state !== 'started') throw new DsiError('refused', 'operation_not_started'); this.#a.run('UPDATE anchor.operations SET code = NULL WHERE op_key = ? AND attempt = ?', r.op_key, r.attempt); }, { whileStopping: true }); }

  /** After a crash or a lost reply: ask the target what happened. Never repeats the effect. */
  async reconcile(op_key, probe, { by }) {
    const r = this.#last(String(op_key));
    if (!r) return { status: 'refused', code: 'operation_unknown' };
    if (!['started', 'unknown'].includes(r.state)) return { status: r.state };
    let found; try { found = await probe(); } catch { found = 'unknown'; }
    if (!['done', 'not_done'].includes(found)) return { status: r.state, code: 'outcome_still_unknown' };
    return { status: this.#a.tx((now, meta) => this.#record(r, found, { code: 'reconciled', by: sha256(String(by)), found: true }, now, meta), { whileStopping: true }) };
  }

  /** What a person signs to state the outcome of an operation that nobody can probe. It names the attempt: a later one can have ended differently. */
  resolution(op_key, state, context) {
    const attempt = this.#last(String(op_key))?.attempt ?? 0; const input_digest = digest({ schema: 'dsi.operation-resolution.v2', op_key, attempt, state });
    return { operation: 'operation_resolve', audience: 'authority', ...context, input_digest, patch_digest: null, subject: { kind: 'receipt', digest: input_digest } };
  }
  /** Both records change in one transaction, so a crash leaves no half-used statement. */
  resolve(op_key, state, envelope, context) {
    const request = this.resolution(op_key, state, context);
    return this.#tx('operation.resolve', this.#fields(request), (now, meta) => {
      const r = this.#last(String(op_key));
      // Another attempt can have begun since the request was built.
      if (this.resolution(op_key, state, context).input_digest !== request.input_digest) refuse('operation_not_open');
      if (!r || !['done', 'not_done'].includes(state) || !['started', 'unknown'].includes(r.state)) refuse('operation_not_open');
      // Whoever ran the operation does not also certify how it ended.
      const b = this.#begin(envelope, { ...request, authors: [...new Set([...request.authors, r.actor])] }, now, meta);
      if (b.status !== 'started') return b;
      const recorded = this.#record(r, state, { code: 'resolved_by_person', by: b.decision.decided_by.id, found: true }, now, meta);
      if (recorded === 'in_progress') refuse('operation_still_running');
      if (recorded !== state) refuse('authentication_missing');
      this.#record(b.ticket, 'done', { by: 'ledger' }, now, meta);
      return { status: recorded };
    });
  }

  /** The request that a person signs under the policy in force to replace it. */
  policyUpdate(next, context) { const d = loadTrustPolicy(next).digest; return { operation: 'trust_policy_update', audience: 'authority', ...context, input_digest: d, patch_digest: null, subject: { kind: 'contract', digest: d } }; }
  /** Adding trust needs a signature. Removing it does not: broker.revoke() works at once. */
  adoptPolicy(next, envelope, context) {
    const trust = loadTrustPolicy(next); const request = this.policyUpdate(next, context);
    const out = this.#tx('trust.update', { policy: trust.digest }, (now, meta) => {
      if (trust.epoch !== this.#trust.epoch + 1) refuse('trust_epoch_not_next');
      const b = this.#begin(envelope, request, now, meta);
      if (b.status !== 'started') return b;
      this.#a.run('UPDATE anchor.trust SET epoch = ?, digest = ?', trust.epoch, trust.digest);
      this.#a.audit({ at: now, event: 'trust.update', policy: trust.digest, trust_epoch: trust.epoch, reviewer: b.decision.decided_by.id, code: 'done' });
      this.#record(b.ticket, 'done', { by: 'ledger' }, now, meta);
      return { status: 'done' };
    });
    if (out.status === 'done') this.#trust = trust;
    return out;
  }

  /**
   * The `approvals` port of the capability broker. The broker then accepts the same envelope as the ledger, but only
   * for an operation that the ledger has started, so one signature covers both and neither can be used alone.
   * resume: the request fields for a restart or a clock reset. The ledger is halted then, so the decision is checked directly and
   * the new epoch makes it single use.
   */
  brokerApprovals({ resume = null } = {}) {
    const statement = (e) => JSON.parse(Buffer.from(e.payload, 'base64').toString('utf8'));
    return Object.freeze({
      decision: (e) => statement(e).decision,
      problem: (e, { expected, permission = null, epoch, now }) => {
        if (e === null || e === undefined) return 'approval_required';
        if (['authority_resume', 'clock_reset'].includes(expected.operation)) {
          if (!resume || !this.#current()) return 'approver_not_authorized';
          const request = { audience: 'authority', ...resume, operation: expected.operation, input_digest: expected.binding, patch_digest: null, subject: { kind: 'permission', digest: expected.binding } };
          return checkDecision(e, request, this.#context(now, { epoch })).code === null ? null : 'approval_mismatch';
        }
        if (safeDigest(e) === null || permission === null) return 'approval_malformed';
        const r = this.#a.get('SELECT * FROM anchor.operations WHERE envelope_digest = ?', digest(e));
        if (!r) return 'approval_mismatch';
        const why = this.#lost(r, now, { epoch, halted: 0 });
        if (why) return why === 'operation_deadline' ? 'approval_expired' : 'approval_mismatch';
        const s = statement(e);
        return s.operation === expected.operation && s.actor === expected.actor && s.task_id === permission.task_id && s.purpose === permission.purpose && s.decision.subject.kind === expected.subject_kind && s.decision.subject.digest === expected.binding ? null : 'approval_mismatch';
      },
    });
  }

  /** What is recorded for a request, without using a decision. For a caller that lost the first reply. */
  outcome(request) { const r = isRequest(request) ? this.#last(operationKey(request)) : null; return r ? { status: r.state, op_key: r.op_key, attempt: r.attempt } : { status: 'none' }; }

  /** For an operator. Digests, codes and registered names only. */
  report() { const seen = this.#a.read(() => this.#report()); return { ...seen, stopping: this.#a.stopping(), audit: this.verifyAudit(), qualified: false }; }
  #report() {
    const meta = this.#a.meta();
    const rows = this.#a.all('SELECT * FROM anchor.operations ORDER BY started_at, op_key, attempt');
    const counts = { started: 0, done: 0, not_done: 0, unknown: 0 };
    for (const r of rows) counts[r.state] += 1;
    const open = rows.filter((r) => ['started', 'unknown'].includes(r.state) || r.conflict).map((r) => ({
      op_key: r.op_key, operation: r.operation, state: r.conflict ? 'conflict' : r.state, reviewer: r.reviewer, assurance: r.assurance, started_at: utc(r.started_at),
      next: r.conflict ? 'incident' : r.state === 'started' && meta.last_seen_ms < r.deadline ? 'wait' : 'reconcile_or_resolve',
    }));
    // Decisions that a key or a reviewer made before being withdrawn. A person has to look at these effects.
    const doubtful = rows.filter((r) => r.state !== 'not_done' && (this.#a.isRevoked('signing-key', r.keyid) || this.#trust.aliasesOf(r.reviewer).some((id) => this.#a.isRevoked('actor', id)))).map((r) => r.op_key);
    return { trust_epoch: this.#trust.epoch, trust_digest: this.#trust.digest, trust_current: this.#current(), environment: this.#trust.policy.environment, halted: meta.halted === 1, epoch: meta.epoch, counts, open, doubtful };
  }

  /** Every record has its audit entries, and every audited start or end has its record. */
  verifyAudit() {
    const missing = []; const lost = []; const seen = new Map();
    const compare = () => {
      const inGap = (id) => { const n = Number(id.split('-')[1]); return gaps.some((g) => n > g.after && n <= g.after + g.lost); };
      const used = new Set();
      for (const r of this.#a.all('SELECT * FROM anchor.operations')) {
        for (const id of [r.begin_audit, r.end_audit]) {
          if (id === null) { if (r.state !== 'started') missing.push(r.op_key); continue; }
          const b = seen.get(id);
          if (!b) (inGap(id) ? lost : missing).push(r.op_key); else if (b.op !== r.op_key || b.attempt !== r.attempt) missing.push(r.op_key);
          used.add(`${r.op_key}:${r.attempt}`);
        }
      }
      for (const b of seen.values()) if (!used.has(`${b.op}:${b.attempt}`)) missing.push(b.op);
    };
    const gaps = [];
    const chain = this.#a.verifyAudit({
      row: (r) => {
        const b = JSON.parse(r.body);
        if (b.event === 'recovered') gaps.push({ after: r.seq - b.lost_audit_entries - 1, lost: b.lost_audit_entries });
        if (typeof b.attempt === 'number') seen.set(`audit-${r.seq}-${r.hash.slice(0, 12)}`, { op: b.op, attempt: b.attempt });
      },
      last: compare,
    });
    if (!chain.ok) return { ok: false, chain, missing: [], lost: [] };
    return { ok: missing.length === 0, chain, missing: [...new Set(missing)], lost: [...new Set(lost)] };
  }
}
