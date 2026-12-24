// Deny-by-default capability broker (#3).
//
// The host opens a session for an authenticated actor and keeps the returned
// token. Every operation then needs authorize() → grant → redeem(), and long
// work calls check() until it ends. Each step re-reads durable state, so a
// halt, a revocation, an expiry or a lost lease takes effect on the next call,
// in every process that shares the authority.
//
// The broker decides; it does not enforce by itself. An operation is only
// bounded if the code that performs it is reachable solely through redeem().
import { randomBytes } from 'node:crypto';
import { canonicalJson, DIGEST, digestOf, hasExactKeys, ID, isCount, REVISION, sha256 } from './canonical.mjs';
import { approvalProblem } from './approval.mjs';
import { AuthorityError, REVOCABLE } from './authority.mjs';
import { checkRelativePath } from './paths.mjs';
import { LIMIT_KEYS, loadPolicy, NEVER_CLASSES, NEVER_OPERATIONS } from './policy.mjs';

export const REQUEST_FIELDS = Object.freeze(['schema', 'request_id', 'session', 'actor', 'role', 'purpose', 'operation', 'tool', 'paths', 'destination', 'payload', 'cost', 'lease', 'approval', 'expires_at']);

export const CODES = Object.freeze([
  'allowed',
  // request and session
  'request-malformed', 'session-unknown', 'session-expired', 'session-revoked', 'session-stale-epoch', 'session-mismatch', 'request-expired', 'request-lifetime',
  // role
  'role-unknown', 'role-not-held', 'purpose-not-allowed', 'separation-of-duties',
  // operation and tool
  'operation-forbidden', 'operation-unknown', 'operation-not-allowed', 'tool-not-allowed', 'tool-unpinned', 'tool-mismatch', 'tool-revoked',
  // data
  'path-required', 'path-invalid', 'path-escape', 'path-credential', 'workspace-not-allowed', 'mode-not-allowed', 'data-class-forbidden', 'data-class-exceeds-clearance',
  // outbound
  'destination-required', 'destination-not-allowed', 'destination-disabled', 'payload-required', 'payload-exceeds-destination', 'session-tainted',
  // lease
  'lease-required', 'lease-not-current',
  // budget
  'budget-exhausted',
  // approval
  'approval-required', 'approval-unexpected', 'approval-malformed', 'approver-not-authorized', 'approver-is-actor', 'approval-signature', 'approval-mismatch', 'approval-stale-epoch', 'approval-lifetime', 'approval-not-yet-valid', 'approval-expired', 'approval-reused', 'approval-revoked',
  // grant
  'grant-unknown', 'grant-not-issued', 'grant-not-active', 'grant-expired', 'grant-mismatch', 'grant-stale-epoch', 'grant-revoked',
  // system
  'halted', 'actor-unknown', 'actor-revoked', 'clock-invalid', 'authority-unavailable',
]);

const zero = () => Object.fromEntries(LIMIT_KEYS.map((k) => [k, 0]));
const add = (a, b, sign = 1) => Object.fromEntries(LIMIT_KEYS.map((k) => [k, a[k] + sign * b[k]]));
const isLimits = (v) => hasExactKeys(v, LIMIT_KEYS) && Object.values(v).every(isCount);
class Deny extends Error { constructor(code) { super(code); this.code = code; } }
const deny = (code) => { throw new Deny(code); };

/** What an approval signs: everything that defines the effect of the request. */
export function requestBinding(r) {
  const { actor, role, purpose, operation, tool, paths, destination, payload } = r;
  return digestOf({ actor, role, purpose, operation, tool, paths, destination, payload });
}

function wellFormed(r) {
  if (!hasExactKeys(r, REQUEST_FIELDS) || r.schema !== 'dsi.capability-request.v1') return false;
  if (![r.request_id, r.actor, r.role, r.purpose, r.operation].every((x) => typeof x === 'string' && ID.test(x))) return false;
  if (typeof r.session !== 'string' || !/^[0-9a-f]{64}$/.test(r.session)) return false;
  if (!hasExactKeys(r.tool, ['id', 'version', 'digest']) || !ID.test(r.tool.id) || typeof r.tool.version !== 'string' || !DIGEST.test(r.tool.digest)) return false;
  if (!Array.isArray(r.paths) || r.paths.length > 256 || !Array.from(r.paths).every((p) => hasExactKeys(p, ['workspace', 'path', 'mode']) && Object.values(p).every((x) => typeof x === 'string'))) return false;
  if (r.destination !== null && typeof r.destination !== 'string') return false;
  if (r.payload !== null && !(hasExactKeys(r.payload, ['bytes', 'data_class', 'digest']) && isCount(r.payload.bytes) && typeof r.payload.data_class === 'string' && DIGEST.test(r.payload.digest))) return false;
  if (r.lease !== null && !(hasExactKeys(r.lease, ['worktree_id', 'fencing_token']) && ID.test(r.lease.worktree_id) && isCount(r.lease.fencing_token))) return false;
  if (r.approval !== null && (typeof r.approval !== 'object' || Array.isArray(r.approval))) return false;
  return isLimits(r.cost) && r.cost.calls === 1 && isCount(r.expires_at);
}

export class Broker {
  #a; #p; #principals; #tools; #listeners = new Set();
  /**
   * principals: { [actor]: { kind: 'agent'|'service'|'human', roles: [], approves?: [], public_key? } }
   * tools:      { [id]: { version, digest } }  pinned by the host
   */
  constructor({ authority, principals, tools, policy = loadPolicy() }) {
    this.#a = authority; this.#p = policy.policy; this.policyDigest = policy.digest;
    this.#principals = structuredClone(principals); this.#tools = structuredClone(tools);
    for (const p of Object.values(this.#principals)) {
      // A human approves; it never also runs as an agent identity.
      if (p.kind === 'human' ? (p.roles ?? []).length : (p.approves ?? []).length) throw new Error('principal-mixes-approval-and-roles');
    }
  }

  // Caller-supplied names are written to the audit only when registered.
  #known(map, k) { return typeof k === 'string' && Object.hasOwn(map, k) ? k : 'unrecognised'; }

  // Runs fn in one transaction. A denial rolls back what fn did, then is
  // audited in its own transaction, so a refusal never consumes an approval.
  #decide(event, fields, fn) {
    const base = { event, ...fields };
    try {
      return this.#a.tx((now, meta) => {
        const seen = meta.last_seen_ms;
        if (!isCount(now) || now < seen - this.#p.clock.max_backward_ms) deny('clock-invalid');
        this.#a.observeTime(now);
        const out = fn(Math.max(now, seen), meta);
        return { decision: 'allow', code: 'allowed', audit_id: this.#a.audit({ at: Math.max(now, seen), ...base, ...out.audit, code: 'allowed' }), ...out.result };
      });
    } catch (e) {
      const code = e instanceof Deny ? e.code : 'authority-unavailable';
      let audit_id = null;
      try {
        audit_id = this.#a.tx((now, meta) => {
          // The refused call's rollback also undid its time observation. Keep
          // it: otherwise turning the clock back revives what just expired.
          if (code !== 'clock-invalid' && isCount(now)) this.#a.observeTime(now);
          return this.#a.audit({ at: Math.max(meta.last_seen_ms, code !== 'clock-invalid' && isCount(now) ? now : 0), ...base, code });
        });
      } catch { /* the authority is unusable: still a denial */ }
      return { decision: 'deny', code, audit_id };
    }
  }

  #actorOk(actor) {
    const p = Object.hasOwn(this.#principals, actor) ? this.#principals[actor] : null;
    if (!p) deny('actor-unknown');
    if (this.#a.isRevoked('actor', actor)) deny('actor-revoked');
    return p;
  }

  /** Host only. The caller has already authenticated `actor`. */
  openSession({ actor, role, purpose, task_id, ttl_ms }) {
    const ids = [actor, role, purpose, task_id];
    const known = ids.every((x) => typeof x === 'string' && ID.test(x));
    return this.#decide('session.open', { actor: this.#known(this.#principals, actor), role: this.#known(this.#p.roles, role), task: known ? sha256(task_id) : null }, (now, meta) => {
      if (!known || !isCount(ttl_ms) || ttl_ms === 0 || ttl_ms > this.#p.session.max_ttl_ms) deny('request-malformed');
      if (meta.halted) deny('halted');
      const who = this.#actorOk(actor);
      const r = Object.hasOwn(this.#p.roles, role) ? this.#p.roles[role] : deny('role-unknown');
      if (!who.roles?.includes(role)) deny('role-not-held');
      if (!r.purposes.includes(purpose)) deny('purpose-not-allowed');
      const held = this.#a.all('SELECT duty FROM duties WHERE task_id = ? AND actor = ?', task_id, actor).map((d) => d.duty);
      if (this.#p.conflicting_duties.some((pair) => pair.includes(r.duty) && held.some((h) => h !== r.duty && pair.includes(h)))) deny('separation-of-duties');
      this.#a.run('INSERT OR IGNORE INTO duties VALUES (?, ?, ?)', task_id, actor, r.duty);
      const token = randomBytes(32).toString('hex');
      const ref = `s-${randomBytes(8).toString('hex')}`;
      this.#a.run('INSERT INTO sessions (token_hash, session_ref, actor, role, duty, purpose, task_id, epoch, expires_at, limits, used, reserved) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        sha256(token), ref, actor, role, r.duty, purpose, task_id, meta.epoch, now + ttl_ms, canonicalJson(r.limits), canonicalJson(zero()), canonicalJson(zero()));
      return { audit: { session: ref }, result: { session: token, session_ref: ref, epoch: meta.epoch } };
    });
  }

  #session(token, now, meta) {
    if (meta.halted) deny('halted');
    const s = this.#a.get('SELECT * FROM sessions WHERE token_hash = ?', sha256(token)) ?? deny('session-unknown');
    if (s.revoked) deny('session-revoked');
    if (s.epoch !== meta.epoch) deny('session-stale-epoch');
    if (now >= s.expires_at) deny('session-expired');
    this.#actorOk(s.actor);
    return s;
  }

  #leaseCurrent(worktree, token, sessionRef, now, epoch) {
    const l = this.#a.get('SELECT * FROM leases WHERE worktree_id = ?', worktree);
    return Boolean(l && l.state === 'active' && l.fencing_token === token && l.session_ref === sessionRef && l.epoch === epoch && now < l.expires_at);
  }

  authorize(request) {
    const good = wellFormed(request);
    // Only registered names and digests reach the audit; never a path.
    const seen = good ? {
      request: sha256(request.request_id), binding: requestBinding(request),
      actor: this.#known(this.#principals, request.actor), role: this.#known(this.#p.roles, request.role), operation: this.#known(this.#p.operations, request.operation),
    } : {};
    return this.#decide('authorize', seen, (now, meta) => {
      if (!good) deny('request-malformed');
      const r = request; const P = this.#p;
      const s = this.#session(r.session, now, meta);
      if (s.actor !== r.actor || s.role !== r.role || s.purpose !== r.purpose) deny('session-mismatch');
      if (now >= r.expires_at) deny('request-expired');
      if (r.expires_at - now > P.grant.max_ttl_ms) deny('request-lifetime');
      const role = Object.hasOwn(P.roles, r.role) ? P.roles[r.role] : deny('role-unknown');
      if (!this.#principals[r.actor].roles?.includes(r.role)) deny('role-not-held');

      if (NEVER_OPERATIONS.includes(r.operation)) deny('operation-forbidden');
      const op = Object.hasOwn(P.operations, r.operation) ? P.operations[r.operation] : deny('operation-unknown');
      if (!role.operations.includes(r.operation)) deny('operation-not-allowed');

      if (!op.tools.includes(r.tool.id)) deny('tool-not-allowed');
      const pin = Object.hasOwn(this.#tools, r.tool.id) ? this.#tools[r.tool.id] : deny('tool-unpinned');
      if (pin.version !== r.tool.version || pin.digest !== r.tool.digest) deny('tool-mismatch');
      if (this.#a.isRevoked('tool-digest', r.tool.digest)) deny('tool-revoked');

      const rank = (c) => P.data_classes.indexOf(c);
      let taint = s.taint;
      if (op.modes.length && !r.paths.length) deny('path-required');
      let needsLease = false;
      for (const p of r.paths) {
        const bad = checkRelativePath(p.path);
        if (bad) deny(bad);
        if (!op.workspaces.includes(p.workspace) || !Object.hasOwn(role.workspaces, p.workspace)) deny('workspace-not-allowed');
        const w = P.workspaces[p.workspace];
        if (!op.modes.includes(p.mode) || !role.workspaces[p.workspace].includes(p.mode) || !w.modes.includes(p.mode)) deny('mode-not-allowed');
        if (rank(w.data_class) > rank(role.clearance)) deny('data-class-exceeds-clearance');
        if (p.mode === 'read') taint = Math.max(taint, rank(w.data_class));
        // A session that read internal data must not write it to a lower class.
        else if (p.mode === 'write' && s.taint > rank(w.data_class) && !w.lease) deny('session-tainted');
        needsLease ||= w.lease;
      }

      if (r.payload) {
        if (NEVER_CLASSES.includes(r.payload.data_class) || rank(r.payload.data_class) < 0) deny('data-class-forbidden');
        if (rank(r.payload.data_class) > rank(role.clearance)) deny('data-class-exceeds-clearance');
        if (r.payload.bytes > r.cost.bytes) deny('request-malformed');
      }
      let needsApproval = false;
      if (op.destinations) {
        if (r.destination === null) deny('destination-required');
        if (!op.destinations.includes(r.destination)) deny('destination-not-allowed');
        const d = P.destinations[r.destination];
        if (!d.enabled) deny('destination-disabled');
        if (!r.payload) deny('payload-required');
        if (rank(r.payload.data_class) > rank(d.clearance)) deny('payload-exceeds-destination');
        // The declared class is a claim; what the session has read is a fact.
        if (s.taint > rank(d.clearance)) deny('session-tainted');
        needsApproval = d.approval;
      } else if (r.destination !== null) deny('destination-not-allowed');

      if (needsLease) {
        if (!r.lease) deny('lease-required');
        if (!this.#leaseCurrent(r.lease.worktree_id, r.lease.fencing_token, s.session_ref, now, meta.epoch)) deny('lease-not-current');
      } else if (r.lease) deny('request-malformed');

      const reserved = add(JSON.parse(s.reserved), r.cost);
      const total = add(JSON.parse(s.used), reserved);
      const limits = JSON.parse(s.limits);
      if (LIMIT_KEYS.some((k) => total[k] > limits[k])) deny('budget-exhausted');

      const binding = requestBinding(r);
      if (needsApproval) {
        const why = approvalProblem(r.approval, {
          principals: this.#principals, epoch: meta.epoch, now, maxAgeMs: P.approval.max_age_ms,
          expected: { actor: r.actor, operation: r.operation, destination: r.destination, binding },
        });
        if (why) deny(why);
        if (this.#a.isRevoked('actor', r.approval.approver)) deny('approver-not-authorized');
        if (this.#a.isRevoked('approval', r.approval.approval_id)) deny('approval-revoked');
        if (this.#a.get('SELECT 1 x FROM approvals_used WHERE approval_id = ?', r.approval.approval_id)) deny('approval-reused');
        this.#a.run('INSERT INTO approvals_used VALUES (?, ?, ?)', r.approval.approval_id, binding, now);
      } else if (r.approval) deny('approval-unexpected');

      const grant_id = `g-${randomBytes(16).toString('hex')}`;
      // A grant never outlives the approval or session behind it.
      const expires_at = Math.min(r.expires_at, s.expires_at, r.approval?.expires_at ?? Infinity);
      this.#a.run("INSERT INTO grants VALUES (?, ?, ?, ?, ?, ?, ?, 'issued', ?, ?, ?)", grant_id, s.session_ref, r.operation, r.tool.digest, binding, meta.epoch, expires_at,
        canonicalJson(r.cost), r.lease?.worktree_id ?? null, r.lease?.fencing_token ?? null);
      this.#a.run('UPDATE sessions SET reserved = ?, taint = ? WHERE session_ref = ?', canonicalJson(reserved), taint, s.session_ref);
      return { audit: { session: s.session_ref, grant: sha256(grant_id) }, result: { grant: { grant_id, operation: r.operation, binding, expires_at, epoch: meta.epoch } } };
    });
  }

  #liveGrant(id, state, now, meta) {
    if (meta.halted) deny('halted');
    const g = (typeof id === 'string' && this.#a.get('SELECT * FROM grants WHERE grant_id = ?', id)) || deny('grant-unknown');
    if (g.state === 'revoked') deny('grant-revoked');
    if (g.state !== state) deny(state === 'issued' ? 'grant-not-issued' : 'grant-not-active');
    if (g.epoch !== meta.epoch) deny('grant-stale-epoch');
    if (now >= g.expires_at) deny('grant-expired');
    if (this.#a.isRevoked('tool-digest', g.tool_digest)) deny('tool-revoked');
    const s = this.#a.get('SELECT * FROM sessions WHERE session_ref = ?', g.session_ref);
    if (!s || s.revoked) deny('session-revoked');
    if (now >= s.expires_at) deny('session-expired');
    this.#actorOk(s.actor);
    if (g.lease_worktree !== null && !this.#leaseCurrent(g.lease_worktree, g.lease_token, g.session_ref, now, meta.epoch)) deny('lease-not-current');
    return g;
  }

  /**
   * Called by the code that performs the operation, immediately before it.
   * `request` is what is about to be done; it must hash to what was allowed.
   */
  redeem(grantId, request) {
    return this.#decide('redeem', { grant: typeof grantId === 'string' ? sha256(grantId) : null }, (now, meta) => {
      const g = this.#liveGrant(grantId, 'issued', now, meta);
      if (!wellFormed(request) || g.binding !== requestBinding(request)) deny('grant-mismatch');
      this.#a.run("UPDATE grants SET state = 'redeemed' WHERE grant_id = ?", grantId);
      return { audit: {}, result: { operation: g.operation } };
    });
  }

  /** Cheap read-only poll for running work; no audit entry. */
  check(grantId, now = Date.now()) {
    try {
      const meta = this.#a.meta(); const f = this.#a.floor();
      if (meta.generation !== f.generation || meta.epoch !== f.epoch) return { ok: false, code: 'authority-unavailable' };
      if (now < meta.last_seen_ms - this.#p.clock.max_backward_ms) return { ok: false, code: 'clock-invalid' };
      this.#liveGrant(grantId, 'redeemed', Math.max(now, meta.last_seen_ms), meta);
      return { ok: true, code: 'allowed' };
    } catch (e) { return { ok: false, code: e instanceof Deny ? e.code : 'authority-unavailable' }; }
  }

  /**
   * Replace the reservation with what was used. Works after a halt or expiry,
   * because spent resources stay spent. Idempotent: the second call is refused.
   * A grant that is never settled keeps its full reservation charged.
   */
  settle(grantId, actual) {
    return this.#decide('settle', { grant: typeof grantId === 'string' ? sha256(grantId) : null }, () => {
      if (!isLimits(actual)) deny('request-malformed');
      const g = (typeof grantId === 'string' && this.#a.get('SELECT * FROM grants WHERE grant_id = ?', grantId)) || deny('grant-unknown');
      if (g.state === 'settled') deny('grant-not-active');
      const s = this.#a.get('SELECT * FROM sessions WHERE session_ref = ?', g.session_ref);
      const used = add(JSON.parse(s.used), actual);
      this.#a.run('UPDATE sessions SET used = ?, reserved = ? WHERE session_ref = ?', canonicalJson(used), canonicalJson(add(JSON.parse(s.reserved), JSON.parse(g.cost), -1)), s.session_ref);
      this.#a.run("UPDATE grants SET state = 'settled' WHERE grant_id = ?", grantId);
      return { audit: { used: actual }, result: { used } };
    });
  }

  // ------------------------------------------------------------ revocation
  onRevoke(fn) { this.#listeners.add(fn); return () => this.#listeners.delete(fn); }
  #notify(e) { for (const fn of this.#listeners) { try { fn(e); } catch { /* one listener cannot stop the others */ } } }

  /** Emergency stop. Needs no approval: stopping is always allowed. */
  halt({ by, reason }) {
    const r = this.#admin('halt', { by, reason: sha256(String(reason)) }, () => {
      this.#a.run('UPDATE meta SET halted = 1');
      this.#a.bumpEpoch();
      this.#a.run("UPDATE grants SET state = 'revoked' WHERE state IN ('issued','redeemed')");
      this.#a.run("UPDATE leases SET state = 'released' WHERE state = 'active'");
      this.#a.run('UPDATE sessions SET revoked = 1');
    });
    this.#notify({ kind: 'halt' });
    return r;
  }

  revoke({ kind, id, reason, by }) {
    if (!REVOCABLE.includes(kind) || typeof id !== 'string' || !id || id.length > 256) throw new AuthorityError('revocation-invalid');
    const r = this.#admin('revoke', { by, kind, id: sha256(id), reason: sha256(String(reason)) }, (now) => {
      this.#a.run('INSERT OR IGNORE INTO anchor.revoked VALUES (?, ?, ?, ?)', kind, id, String(reason).slice(0, 64), now);
    });
    this.#notify({ kind, id });
    return r;
  }

  revokeSession({ session_ref, by }) {
    const r = this.#admin('session.revoke', { by, session: sha256(String(session_ref)) }, () => {
      this.#a.run('UPDATE sessions SET revoked = 1 WHERE session_ref = ?', session_ref);
      this.#a.run("UPDATE grants SET state = 'revoked' WHERE session_ref = ? AND state IN ('issued','redeemed')", session_ref);
      this.#a.run("UPDATE leases SET state = 'released' WHERE session_ref = ?", session_ref);
    });
    this.#notify({ kind: 'session', id: session_ref });
    return r;
  }

  // Stopping must work with a bad clock, so no clock check here.
  #admin(event, fields, fn) {
    return this.#a.tx((now, meta) => {
      const at = Math.max(isCount(now) ? now : 0, meta.last_seen_ms);
      fn(at);
      return { audit_id: this.#a.audit({ at, event, ...fields, by: String(fields.by).slice(0, 128), code: 'done' }) };
    });
  }

  /** What a human signs to resume: bound to this epoch, so usable once. */
  resumeBinding() {
    const m = this.#a.meta();
    return { operation: 'authority.resume', destination: null, actor: 'authority', epoch: m.epoch, binding: digestOf({ resume_epoch: m.epoch, policy: this.policyDigest }) };
  }

  resume(approval) {
    return this.#decide('resume', {}, (now, meta) => {
      const e = this.resumeBinding();
      const why = approvalProblem(approval, { principals: this.#principals, epoch: meta.epoch, now, maxAgeMs: this.#p.approval.max_age_ms, expected: e });
      if (why) deny(why);
      if (this.#a.isRevoked('actor', approval.approver)) deny('approver-not-authorized');
      if (!meta.halted || this.#a.get('SELECT 1 x FROM approvals_used WHERE approval_id = ?', approval.approval_id)) deny('approval-reused');
      this.#a.run('INSERT INTO approvals_used VALUES (?, ?, ?)', approval.approval_id, e.binding, now);
      this.#a.run('UPDATE meta SET halted = 0');
      this.#a.bumpEpoch();
      return { audit: { approver: approval.approver }, result: {} };
    });
  }

  // ---------------------------------------------------------------- leases
  /** One active writer per worktree. An expired lease may be taken over; its token is then dead. */
  acquireLease({ session, worktree_id, base_sha, ttl_ms }) {
    const ok = typeof session === 'string' && ID.test(worktree_id ?? '') && REVISION.test(base_sha ?? '') && isCount(ttl_ms) && ttl_ms > 0;
    return this.#decide('lease.acquire', { worktree: ok ? sha256(worktree_id) : null }, (now, meta) => {
      if (!ok || ttl_ms > this.#p.grant.max_ttl_ms) deny('request-malformed');
      const s = this.#session(session, now, meta);
      if (s.duty !== 'write') deny('operation-not-allowed');
      const cur = this.#a.get('SELECT * FROM leases WHERE worktree_id = ?', worktree_id);
      if (cur && cur.state === 'active' && cur.epoch === meta.epoch && now < cur.expires_at) deny('lease-not-current');
      const fencing_token = this.#a.nextFence();
      const expires_at = Math.min(now + ttl_ms, s.expires_at);
      this.#a.run("INSERT OR REPLACE INTO leases VALUES (?, ?, ?, ?, ?, ?, ?, 'active')", worktree_id, s.actor, s.session_ref, base_sha, fencing_token, meta.epoch, expires_at);
      return { audit: { session: s.session_ref, fencing_token }, result: { lease: { schema: 'dsi.lease.v1', worktree_id, holder: s.actor, base_sha, fencing_token, epoch: meta.epoch, expires_at } } };
    });
  }

  #leaseOp(event, { session, worktree_id, fencing_token }, fn) {
    return this.#decide(event, {}, (now, meta) => {
      if (typeof session !== 'string') deny('request-malformed');
      const s = this.#session(session, now, meta);
      if (!this.#leaseCurrent(String(worktree_id), fencing_token, s.session_ref, now, meta.epoch)) deny('lease-not-current');
      return { audit: { session: s.session_ref, fencing_token }, result: fn(now, s) ?? {} };
    });
  }
  renewLease({ ttl_ms, ...l }) {
    return this.#leaseOp('lease.renew', l, (now, s) => {
      if (!isCount(ttl_ms) || ttl_ms === 0 || ttl_ms > this.#p.grant.max_ttl_ms) deny('request-malformed');
      const expires_at = Math.min(now + ttl_ms, s.expires_at);
      this.#a.run('UPDATE leases SET expires_at = ? WHERE worktree_id = ?', expires_at, l.worktree_id);
      return { expires_at };
    });
  }
  releaseLease(l) {
    return this.#leaseOp('lease.release', l, () => { this.#a.run("UPDATE leases SET state = 'released' WHERE worktree_id = ?", l.worktree_id); });
  }
  /** Fencing check at the moment output is accepted; `accept` runs inside the transaction. */
  acceptOutput(l, accept) { return this.#leaseOp('lease.accept', l, () => ({ accepted: accept() })); }
}
