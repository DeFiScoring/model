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
import { problems, utcMillis } from '../../src/contracts/index.mjs';
import { canonical, digest, sha256 } from '../../src/lib/canonical.mjs';
import { approvalDigest, approvalProblem } from './approval.mjs';
import { AuthorityError, REVOCABLE } from './authority.mjs';
import { checkRelativePath } from './paths.mjs';
import { LIMIT_KEYS, loadPolicy, NEVER_OPERATIONS } from './policy.mjs';
import { hasExactKeys, isCount, isId, REVISION } from './shapes.mjs';

export const CODES = Object.freeze([
  'not_halted', 'clock_not_ahead', 'clock_not_confirmed', 'audit_broken',
  'allowed',
  // request and session
  'request_malformed', 'session_unknown', 'session_expired', 'session_revoked', 'session_stale_epoch', 'session_mismatch', 'request_expired', 'request_not_yet_valid', 'request_lifetime',
  // role
  'role_unknown', 'role_not_held', 'purpose_not_allowed', 'separation_of_duties',
  // operation and tool
  'operation_forbidden', 'operation_unknown', 'operation_not_allowed', 'tool_not_allowed', 'tool_unpinned', 'tool_mismatch', 'tool_revoked',
  // data
  'path_required', 'path_invalid', 'path_escape', 'path_credential', 'workspace_not_allowed', 'mode_not_allowed', 'data_class_exceeds_clearance',
  // outbound
  'destination_required', 'destination_not_allowed', 'destination_disabled', 'payload_required', 'payload_exceeds_destination', 'session_tainted',
  // lease
  'lease_required', 'lease_not_current',
  // budget
  'budget_exhausted',
  // approval
  'approval_required', 'approval_unexpected', 'approval_malformed', 'approver_not_authorized', 'approver_is_actor', 'approval_signature', 'approval_mismatch', 'approval_stale_epoch', 'approval_lifetime', 'approval_not_yet_valid', 'approval_expired', 'approval_reused', 'approval_revoked',
  // grant
  'grant_unknown', 'grant_not_issued', 'grant_not_active', 'grant_expired', 'grant_mismatch', 'grant_stale_epoch', 'grant_revoked',
  // system
  'halted', 'actor_unknown', 'actor_revoked', 'clock_invalid', 'authority_unavailable',
]);

const zero = () => Object.fromEntries(LIMIT_KEYS.map((k) => [k, 0]));
const add = (a, b, sign = 1) => Object.fromEntries(LIMIT_KEYS.map((k) => [k, a[k] + sign * b[k]]));
const isLimits = (v) => hasExactKeys(v, LIMIT_KEYS) && Object.values(v).every(isCount);
class Deny extends Error { constructor(code) { super(code); this.code = code; } }
const deny = (code) => { throw new Deny(code); };
/** A signed clock reset names a time. The clock of this host has to agree with it by then. */
const CLOCK_AGREES_MS = 300_000;

/** What an approval signs: every field that defines the effect of a permission request. */
export function requestBinding(permission) {
  const { id: _id, approval_digest: _a, requested_at: _r, expires_at: _e, ...effect } = permission;
  return digest(effect);
}

// The envelope: a shared dsi.permission.v1 plus what only the host may attach.
function wellFormed(r) {
  return hasExactKeys(r, ['permission', 'session', 'lease', 'approval']) && problems('permission', r.permission).length === 0
    && typeof r.session === 'string' && /^[0-9a-f]{64}$/.test(r.session)
    && (r.lease === null || (hasExactKeys(r.lease, ['worktree_id', 'fencing_token']) && isId(r.lease.worktree_id) && isCount(r.lease.fencing_token)));
}
const costOf = (p) => ({ calls: p.budget.max_steps, bytes: p.max_bytes, tokens: p.budget.max_tokens, wall_ms: p.budget.max_wall_ms });

export class Broker {
  #a; #p; #principals; #tools; #approvals; #listeners = new Set();
  /**
   * principals: { [actor]: { kind: 'model'|'tool'|'human', roles: [], approves?: [], public_key?, names?: [] } }
   *             names: every registered name of the same person or model. A withdrawal and a duty cover all of them.
   * tools:      { [name]: { version, digest } }  pinned by the host
   * approvals:  optional { problem(approval, context), decision(approval) }. The authority module (#47) gives one, and
   *             then its envelope is the only accepted approval. Without it, dsi.signed-decision.v1 is used.
   */
  constructor({ authority, principals, tools, policy = loadPolicy(), approvals = null }) {
    this.#approvals = approvals ?? { decision: (a) => a.decision, problem: (a, { expected, epoch, now }) => approvalProblem(a, { principals: this.#principals, expected, epoch, now, maxAgeMs: this.#p.approval.max_age_ms, policyDigest: this.policyDigest }) };
    this.#a = authority; this.#p = policy.policy; this.policyDigest = policy.digest;
    this.#principals = structuredClone(principals); this.#tools = structuredClone(tools);
    for (const p of Object.values(this.#principals)) {
      // A human approves; it never also runs as an agent identity.
      if (p.kind === 'human' ? (p.roles ?? []).length : (p.approves ?? []).length) throw new Error('principal_mixes_approval_and_roles');
    }
  }

  /** Every name of whoever is called `actor`. */
  #names(actor) { return [...new Set([actor, ...((Object.hasOwn(this.#principals, actor) ? this.#principals[actor].names : null) ?? [])])]; }
  /** True when this person or model was withdrawn under any name, or the key that they signed with. */
  withdrawn(actor, key_id = null) { return this.#names(actor).some((n) => this.#a.isRevoked('actor', n)) || (key_id !== null && this.#a.isRevoked('signing-key', key_id)); }
  /** Who held the duty to write for a task, by name. */
  writersOf(task_id) { return this.#a.all("SELECT actor FROM duties WHERE task_id = ? AND duty = 'write' ORDER BY actor", task_id).map((d) => d.actor); }
  /** Halted, or somebody is stopping everything right now. */
  stopped() { return this.#a.stopping() || this.#a.meta().halted === 1; }

  // Caller-supplied names are written to the audit only when registered.
  #known(map, k) { return typeof k === 'string' && Object.hasOwn(map, k) ? k : 'unrecognised'; }

  // Runs fn in one transaction. A denial rolls back what fn did, then is
  // audited in its own transaction, so a refusal never consumes an approval.
  #decide(event, fields, fn, options = {}) {
    const base = { event, ...fields };
    try {
      return this.#a.tx((now, meta) => {
        const seen = meta.last_seen_ms;
        const back = options.turnsClockBack === true;
        if (!isCount(now) || (!back && now < seen - this.#p.clock.max_backward_ms)) deny('clock_invalid');
        if (!back) this.#a.observeTime(now);
        const at = back ? now : Math.max(now, seen);
        const out = fn(at, meta);
        return { decision: 'allow', code: 'allowed', audit_id: this.#a.audit({ at, ...base, ...out.audit, code: 'allowed' }), ...out.result };
      }, options);
    } catch (e) {
      const code = e instanceof Deny || e?.code === 'halted' ? e.code : 'authority_unavailable';
      let audit_id = null;
      try {
        audit_id = this.#a.tx((now, meta) => {
          // The refused call's rollback also undid its time observation. Keep
          // it: otherwise turning the clock back revives what just expired.
          if (code !== 'clock_invalid' && isCount(now)) this.#a.observeTime(now);
          return this.#a.audit({ at: Math.max(meta.last_seen_ms, code !== 'clock_invalid' && isCount(now) ? now : 0), ...base, code });
        });
      } catch (x) { if (code === 'halted' || x?.code === 'halted') this.#a.noteRefusal({ ...base, code }); /* else the authority is unusable: still a denial */ }
      return { decision: 'deny', code, audit_id };
    }
  }

  #actorOk(actor) {
    const p = Object.hasOwn(this.#principals, actor) ? this.#principals[actor] : null;
    if (!p) deny('actor_unknown');
    if (this.withdrawn(actor)) deny('actor_revoked');
    return p;
  }

  /** Host only. The caller has already authenticated `actor`. */
  openSession({ actor, role, purpose, task_id, ttl_ms }) {
    const ids = [actor, role, purpose, task_id];
    const known = ids.every((x) => typeof x === 'string' && x.length > 0 && x.length <= 128);
    return this.#decide('session.open', { actor: this.#known(this.#principals, actor), role: this.#known(this.#p.roles, role), task: known ? sha256(task_id) : null }, (now, meta) => {
      if (!known || !isCount(ttl_ms) || ttl_ms === 0 || ttl_ms > this.#p.session.max_ttl_ms) deny('request_malformed');
      if (meta.halted) deny('halted');
      const who = this.#actorOk(actor);
      const r = Object.hasOwn(this.#p.roles, role) ? this.#p.roles[role] : deny('role_unknown');
      if (!who.roles?.includes(role)) deny('role_not_held');
      if (!r.purposes.includes(purpose)) deny('purpose_not_allowed');
      const held = this.#names(actor).flatMap((n) => this.#a.all('SELECT duty FROM duties WHERE task_id = ? AND actor = ?', task_id, n)).map((d) => d.duty);
      if (this.#p.conflicting_duties.some((pair) => pair.includes(r.duty) && held.some((h) => h !== r.duty && pair.includes(h)))) deny('separation_of_duties');
      this.#a.run('INSERT OR IGNORE INTO duties VALUES (?, ?, ?)', task_id, actor, r.duty);
      const token = randomBytes(32).toString('hex');
      const ref = `s-${randomBytes(8).toString('hex')}`;
      this.#a.run('INSERT INTO sessions (token_hash, session_ref, actor, role, duty, purpose, task_id, epoch, expires_at, limits, used, reserved) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        sha256(token), ref, actor, role, r.duty, purpose, task_id, meta.epoch, now + ttl_ms, canonical(r.limits), canonical(zero()), canonical(zero()));
      return { audit: { session: ref }, result: { session: token, session_ref: ref, epoch: meta.epoch } };
    });
  }

  #session(token, now, meta) {
    if (meta.halted) deny('halted');
    const s = this.#a.get('SELECT * FROM sessions WHERE token_hash = ?', sha256(token)) ?? deny('session_unknown');
    if (s.revoked) deny('session_revoked');
    if (s.epoch !== meta.epoch) deny('session_stale_epoch');
    if (now >= s.expires_at) deny('session_expired');
    this.#actorOk(s.actor);
    return s;
  }

  #leaseCurrent(worktree, token, sessionRef, now, epoch) {
    const l = this.#a.get('SELECT * FROM leases WHERE worktree_id = ?', worktree);
    return Boolean(l && l.state === 'active' && l.fencing_token === token && l.session_ref === sessionRef && l.epoch === epoch && now < l.expires_at);
  }

  /**
   * request: { permission: dsi.permission.v1, session, lease, approval }
   * A path in the permission is "<workspace>/<path>"; "<workspace>/" or a
   * trailing slash grants the folder. `host` names a destination of the policy.
   * Returns { decision, code, audit_id, record, grant? }; `record` is the
   * shared dsi.decision.v1.
   */
  authorize(request) {
    const good = wellFormed(request); const p = good ? request.permission : null;
    // Only registered names and digests reach the audit; never a path.
    const seen = good ? {
      request: sha256(p.id), binding: requestBinding(p),
      actor: this.#known(this.#principals, p.actor.id), role: this.#known(this.#p.roles, p.actor.role), operation: this.#known(this.#p.operations, p.operation),
    } : {};
    const d = this.#decide('authorize', seen, (now, meta) => {
      if (!good) deny('request_malformed');
      const P = this.#p; const r = { ...request, actor: p.actor.id, role: p.actor.role, operation: p.operation, cost: costOf(p), expires_at: utcMillis(p.expires_at) };
      const s = this.#session(r.session, now, meta);
      if (s.actor !== r.actor || s.role !== r.role || s.purpose !== p.purpose || s.task_id !== p.task_id || this.#principals[r.actor].kind !== p.actor.kind) deny('session_mismatch');
      if (now >= r.expires_at) deny('request_expired');
      if (utcMillis(p.requested_at) > now + P.clock.max_backward_ms) deny('request_not_yet_valid');
      if (r.expires_at - now > P.grant.max_ttl_ms) deny('request_lifetime');
      const role = Object.hasOwn(P.roles, r.role) ? P.roles[r.role] : deny('role_unknown');
      if (!this.#principals[r.actor].roles?.includes(r.role)) deny('role_not_held');

      if (NEVER_OPERATIONS.includes(r.operation)) deny('operation_forbidden');
      const op = Object.hasOwn(P.operations, r.operation) ? P.operations[r.operation] : deny('operation_unknown');
      if (!role.operations.includes(r.operation)) deny('operation_not_allowed');

      if (!op.tools.includes(p.tool.name)) deny('tool_not_allowed');
      const pin = Object.hasOwn(this.#tools, p.tool.name) ? this.#tools[p.tool.name] : deny('tool_unpinned');
      if (pin.version !== p.tool.version || pin.digest !== p.tool.digest) deny('tool_mismatch');
      if (this.#a.isRevoked('tool-digest', p.tool.digest)) deny('tool_revoked');

      const rank = (c) => P.data_classes.indexOf(c);
      let taint = s.taint;
      if (op.mode && !p.paths.length) deny('path_required');
      let needsLease = false;
      for (const scope of p.paths) {
        const cut = scope.indexOf('/');
        const workspace = cut < 0 ? '' : scope.slice(0, cut); const rest = scope.slice(cut + 1).replace(/\/$/, '');
        const bad = rest === '' ? null : checkRelativePath(rest);
        if (bad) deny(bad);
        if (!op.workspaces.includes(workspace) || !Object.hasOwn(role.workspaces, workspace)) deny('workspace_not_allowed');
        const w = P.workspaces[workspace];
        if (!role.workspaces[workspace].includes(op.mode) || !w.modes.includes(op.mode)) deny('mode_not_allowed');
        if (rank(w.data_class) > rank(role.clearance)) deny('data_class_exceeds_clearance');
        if (op.mode === 'read') taint = Math.max(taint, rank(w.data_class));
        // A session that read internal data must not write it to a lower class.
        else if (op.mode === 'write' && s.taint > rank(w.data_class) && !w.lease) deny('session_tainted');
        needsLease ||= w.lease;
      }

      if (p.inputs.reduce((n, x) => n + x.bytes, 0) > p.max_bytes) deny('request_malformed');
      const top = Math.max(-1, ...p.inputs.map((x) => rank(x.classification)));
      if (top > rank(role.clearance)) deny('data_class_exceeds_clearance');
      let needsApproval = false;
      if (op.destinations) {
        if (p.host === null) deny('destination_required');
        if (!op.destinations.includes(p.host)) deny('destination_not_allowed');
        const dest = P.destinations[p.host];
        if (!dest.enabled) deny('destination_disabled');
        if (!p.inputs.length) deny('payload_required');
        if (top > rank(dest.clearance)) deny('payload_exceeds_destination');
        // The declared class is a claim; what the session has read is a fact.
        if (s.taint > rank(dest.clearance)) deny('session_tainted');
        needsApproval = dest.approval;
      } else if (p.host !== null) deny('destination_not_allowed');

      if (needsLease) {
        if (!r.lease) deny('lease_required');
        if (!this.#leaseCurrent(r.lease.worktree_id, r.lease.fencing_token, s.session_ref, now, meta.epoch)) deny('lease_not_current');
      } else if (r.lease) deny('request_malformed');

      const reserved = add(JSON.parse(s.reserved), r.cost);
      const total = add(JSON.parse(s.used), reserved);
      const limits = JSON.parse(s.limits);
      if (LIMIT_KEYS.some((k) => total[k] > limits[k])) deny('budget_exhausted');

      const binding = requestBinding(p);
      let approvalEnds = Infinity;
      if (needsApproval) {
        const why = this.#approvals.problem(r.approval, { epoch: meta.epoch, now, permission: p, expected: { actor: r.actor, operation: r.operation, subject_kind: 'permission', binding } });
        if (why) deny(why);
        if (p.approval_digest !== approvalDigest(r.approval)) deny('approval_mismatch');
        const { id, decided_by, expires_at } = this.#approvals.decision(r.approval);
        if (this.withdrawn(decided_by.id)) deny('approver_not_authorized');
        if (this.#a.isRevoked('approval', id)) deny('approval_revoked');
        if (this.#a.get('SELECT 1 x FROM approvals_used WHERE approval_id = ?', id)) deny('approval_reused');
        this.#a.run('INSERT INTO approvals_used VALUES (?, ?, ?)', id, binding, now);
        approvalEnds = utcMillis(expires_at);
      } else if (r.approval !== null || p.approval_digest !== null) deny('approval_unexpected');

      const grant_id = `g-${randomBytes(16).toString('hex')}`;
      // A grant never outlives the approval or session behind it.
      const expires_at = Math.min(r.expires_at, s.expires_at, approvalEnds);
      this.#a.run("INSERT INTO grants VALUES (?, ?, ?, ?, ?, ?, ?, 'issued', ?, ?, ?)", grant_id, s.session_ref, r.operation, p.tool.digest, binding, meta.epoch, expires_at,
        canonical(r.cost), r.lease?.worktree_id ?? null, r.lease?.fencing_token ?? null);
      this.#a.run('UPDATE sessions SET reserved = ?, taint = ? WHERE session_ref = ?', canonical(reserved), taint, s.session_ref);
      return { audit: { session: s.session_ref, grant: sha256(grant_id) }, result: { grant: { grant_id, operation: r.operation, binding, expires_at, epoch: meta.epoch } } };
    });
    return { ...d, record: this.#record(d, p) };
  }

  // Null when there is no valid subject, or when the authority could not write
  // its audit entry: such a refusal has no record to point to.
  #record(d, permission) {
    if (!permission || !d.audit_id) return null;
    const at = this.#a.meta().last_seen_ms; const utc = (ms) => new Date(ms).toISOString();
    return {
      schema: 'dsi.decision.v1', id: d.audit_id, kind: 'permission', subject: { kind: 'permission', digest: digest(permission) }, outcome: d.decision, reason: d.code,
      decided_by: { id: 'capability-broker', role: 'capability-broker', kind: 'tool' }, policy_digest: this.policyDigest, evidence_ids: [],
      decided_at: utc(at), expires_at: utc(d.grant?.expires_at ?? at + 1),
    };
  }

  #liveGrant(id, state, now, meta) {
    if (meta.halted) deny('halted');
    const g = (typeof id === 'string' && this.#a.get('SELECT * FROM grants WHERE grant_id = ?', id)) || deny('grant_unknown');
    if (g.state === 'revoked') deny('grant_revoked');
    if (g.state !== state) deny(state === 'issued' ? 'grant_not_issued' : 'grant_not_active');
    if (g.epoch !== meta.epoch) deny('grant_stale_epoch');
    if (now >= g.expires_at) deny('grant_expired');
    if (this.#a.isRevoked('tool-digest', g.tool_digest)) deny('tool_revoked');
    const s = this.#a.get('SELECT * FROM sessions WHERE session_ref = ?', g.session_ref);
    if (!s || s.revoked) deny('session_revoked');
    if (now >= s.expires_at) deny('session_expired');
    this.#actorOk(s.actor);
    if (g.lease_worktree !== null && !this.#leaseCurrent(g.lease_worktree, g.lease_token, g.session_ref, now, meta.epoch)) deny('lease_not_current');
    return g;
  }

  /**
   * Called by the code that performs the operation, immediately before it.
   * `request` is what is about to be done; it must hash to what was allowed.
   */
  redeem(grantId, request) {
    return this.#decide('redeem', { grant: typeof grantId === 'string' ? sha256(grantId) : null }, (now, meta) => {
      const g = this.#liveGrant(grantId, 'issued', now, meta);
      if (!wellFormed(request) || g.binding !== requestBinding(request.permission)) deny('grant_mismatch');
      this.#a.run("UPDATE grants SET state = 'redeemed' WHERE grant_id = ?", grantId);
      return { audit: {}, result: { operation: g.operation } };
    });
  }

  /** Cheap read-only poll for running work; no audit entry. */
  check(grantId, now = Date.now()) {
    if (this.#a.stopping()) return { ok: false, code: 'halted' };
    try { return this.#a.read(() => {
      const meta = this.#a.meta(); const f = this.#a.floor();
      if (meta.generation !== f.generation || meta.epoch !== f.epoch) return { ok: false, code: 'authority_unavailable' };
      if (now < meta.last_seen_ms - this.#p.clock.max_backward_ms) return { ok: false, code: 'clock_invalid' };
      this.#liveGrant(grantId, 'redeemed', Math.max(now, meta.last_seen_ms), meta);
      return { ok: true, code: 'allowed' };
    }); } catch (e) { return { ok: false, code: e instanceof Deny ? e.code : 'authority_unavailable' }; }
  }

  /**
   * Replace the reservation with what was used. Works after a halt or expiry,
   * because spent resources stay spent. Idempotent: the second call is refused.
   * A grant that is never settled keeps its full reservation charged.
   */
  settle(grantId, actual) {
    return this.#decide('settle', { grant: typeof grantId === 'string' ? sha256(grantId) : null }, () => {
      if (!isLimits(actual)) deny('request_malformed');
      const g = (typeof grantId === 'string' && this.#a.get('SELECT * FROM grants WHERE grant_id = ?', grantId)) || deny('grant_unknown');
      if (g.state === 'settled') deny('grant_not_active');
      const s = this.#a.get('SELECT * FROM sessions WHERE session_ref = ?', g.session_ref);
      const used = add(JSON.parse(s.used), actual);
      this.#a.run('UPDATE sessions SET used = ?, reserved = ? WHERE session_ref = ?', canonical(used), canonical(add(JSON.parse(s.reserved), JSON.parse(g.cost), -1)), s.session_ref);
      this.#a.run("UPDATE grants SET state = 'settled' WHERE grant_id = ?", grantId);
      return { audit: { used: actual }, result: { used } };
    }, { whileStopping: true });
  }

  // ------------------------------------------------------------ revocation
  onRevoke(fn) { this.#listeners.add(fn); return () => this.#listeners.delete(fn); }
  #notify(e) { for (const fn of this.#listeners) { try { fn(e); } catch { /* one listener cannot stop the others */ } } }

  /** Refuses everything at once, in every process, before the halt is durable. halt() completes it. */
  announceHalt() { this.#a.announceStop(); }
  /** Emergency stop. Needs no approval: stopping is always allowed. If it fails halfway, everything stays refused until it is repeated. */
  halt({ by, reason }) {
    try { this.announceHalt(); } catch { /* a full disk: the halt itself may still work */ }
    let stops = [];
    const r = this.#admin('halt', { by, reason: sha256(String(reason)) }, () => {
      // Whoever asks after this moment has to finish their own stop.
      stops = this.#a.stops();
      this.#a.run('UPDATE meta SET halted = 1');
      this.#a.bumpEpoch();
      // The new epoch has ended all of these. Damage to their tables must not keep the halt from becoming durable.
      this.#a.tidy("UPDATE grants SET state = 'revoked' WHERE state IN ('issued','redeemed')");
      this.#a.tidy("UPDATE leases SET state = 'released' WHERE state = 'active'");
      this.#a.tidy('UPDATE sessions SET revoked = 1');
    }, { halts: true });
    this.#a.endStop(stops);
    this.#recordRefusals();
    this.#notify({ kind: 'halt' });
    return r;
  }

  revoke({ kind, id, reason, by }) {
    if (!REVOCABLE.includes(kind) || typeof id !== 'string' || !id || id.length > 256) throw new AuthorityError('revocation_invalid');
    const r = this.#admin('revoke', { by, kind, id: sha256(id), reason: sha256(String(reason)) }, (now) => {
      this.#a.run('INSERT OR IGNORE INTO anchor.revoked VALUES (?, ?, ?, ?)', kind, id, String(reason).slice(0, 64), now);
      this.#a.must(() => this.#a.isRevoked(kind, id));
    });
    this.#notify({ kind, id });
    return r;
  }

  revokeSession({ session_ref, by }) {
    const r = this.#admin('session.revoke', { by, session: sha256(String(session_ref)) }, () => {
      // On damaged tables this halts everything instead, see Authority.tx().
      this.#a.tidy('UPDATE sessions SET revoked = 1 WHERE session_ref = ?', session_ref);
      this.#a.tidy("UPDATE grants SET state = 'revoked' WHERE session_ref = ? AND state IN ('issued','redeemed')", session_ref);
      this.#a.tidy("UPDATE leases SET state = 'released' WHERE session_ref = ?", session_ref);
      // A halt has ended the session and its grants anyway.
      this.#a.must(() => this.#a.meta().halted === 1 || this.#a.get("SELECT (SELECT COUNT(*) FROM sessions WHERE session_ref = ?1 AND revoked = 0) + (SELECT COUNT(*) FROM grants WHERE session_ref = ?1 AND state IN ('issued','redeemed')) + (SELECT COUNT(*) FROM leases WHERE session_ref = ?1 AND state = 'active') n", session_ref).n === 0);
    });
    this.#notify({ kind: 'session', id: session_ref });
    return r;
  }

  // Stopping must work with a bad clock, so no clock check here.
  #admin(event, fields, fn, options = {}) {
    return this.#a.tx((now, meta) => {
      const at = Math.max(isCount(now) ? now : 0, meta.last_seen_ms);
      fn(at);
      return { audit_id: this.#a.audit({ at, event, ...fields, by: String(fields.by).slice(0, 128), code: 'done' }) };
    }, { whileStopping: true, ...options });
  }

  // A stop has succeeded without this. Whatever stays behind is shown in the status and taken along next time.
  #recordRefusals() { try { this.#a.recordRefusals(); } catch { /* see above */ } }

  /**
   * What a human signs after the clock of this host ran ahead and was corrected. `to` is the right time, as a UTC text,
   * so the person states it. Bound to the epoch and to the time that is remembered, so usable once.
   */
  clockBinding(to) {
    const { epoch, last_seen_ms } = this.#a.read(() => this.#a.meta());
    return { epoch, policy_digest: this.policyDigest, subject: { kind: 'permission', digest: digest({ operation: 'clock_reset', epoch, ahead: last_seen_ms, to: String(to), policy: this.policyDigest }) } };
  }
  /** Works only while halted, and leaves everything halted: work starts again with resume() and its own signature. */
  resetClock(approval, { to }) {
    return this.#decide('clock.reset', {}, (now, meta) => {
      const right = utcMillis(to);
      if (!meta.halted) deny('not_halted');
      if (!Number.isFinite(right) || Math.abs(now - right) > CLOCK_AGREES_MS) deny('clock_not_confirmed');
      if (now >= meta.last_seen_ms - this.#p.clock.max_backward_ms) deny('clock_not_ahead');
      const e = this.clockBinding(to);
      const who = this.#signedBy(approval, 'clock_reset', e, now, meta);
      this.#a.turnBack(now);
      return { audit: { approver: who, from: meta.last_seen_ms }, result: {} };
    }, { turnsClockBack: true });
  }
  /** A person's signature for the authority itself. Each one counts once. */
  #signedBy(approval, operation, { subject }, now, meta) {
    const why = this.#approvals.problem(approval, { epoch: meta.epoch, now, expected: { actor: null, operation, subject_kind: 'permission', binding: subject.digest } });
    if (why) deny(why);
    const { id, decided_by } = this.#approvals.decision(approval);
    if (this.withdrawn(decided_by.id)) deny('approver_not_authorized');
    if (this.#a.get('SELECT 1 x FROM approvals_used WHERE approval_id = ?', id)) deny('approval_reused');
    this.#a.run('INSERT INTO approvals_used VALUES (?, ?, ?)', id, subject.digest, now);
    return decided_by.id;
  }

  /** What a human signs to resume: bound to this epoch, so usable once. */
  resumeBinding() {
    const { epoch } = this.#a.meta();
    return { epoch, policy_digest: this.policyDigest, subject: { kind: 'permission', digest: digest({ operation: 'authority_resume', epoch, policy: this.policyDigest }) } };
  }

  resume(approval) {
    this.#recordRefusals();
    return this.#decide('resume', {}, (now, meta) => {
      const e = this.resumeBinding();
      const who = this.#signedBy(approval, 'authority_resume', e, now, meta);
      if (!meta.halted) deny('approval_reused');
      // Work does not start again on a history that somebody changed. A restore is the way out.
      if (!this.#a.verifyAudit().ok) deny('audit_broken');
      this.#a.run('UPDATE meta SET halted = 0');
      this.#a.bumpEpoch();
      return { audit: { approver: who }, result: {} };
    });
  }

  // ---------------------------------------------------------------- leases
  /** One active writer per worktree. An expired lease may be taken over; its token is then dead. */
  acquireLease({ session, worktree_id, base_sha, ttl_ms }) {
    const ok = typeof session === 'string' && isId(worktree_id) && REVISION.test(base_sha ?? '') && isCount(ttl_ms) && ttl_ms > 0;
    return this.#decide('lease.acquire', { worktree: ok ? sha256(worktree_id) : null }, (now, meta) => {
      if (!ok || ttl_ms > this.#p.grant.max_ttl_ms) deny('request_malformed');
      const s = this.#session(session, now, meta);
      if (s.duty !== 'write') deny('operation_not_allowed');
      const cur = this.#a.get('SELECT * FROM leases WHERE worktree_id = ?', worktree_id);
      if (cur && cur.state === 'active' && cur.epoch === meta.epoch && now < cur.expires_at) deny('lease_not_current');
      const fencing_token = this.#a.nextFence();
      const expires_at = Math.min(now + ttl_ms, s.expires_at);
      this.#a.run("INSERT OR REPLACE INTO leases VALUES (?, ?, ?, ?, ?, ?, ?, 'active')", worktree_id, s.actor, s.session_ref, base_sha, fencing_token, meta.epoch, expires_at);
      return { audit: { session: s.session_ref, fencing_token }, result: { lease: { worktree_id, holder: s.actor, base_sha, fencing_token, epoch: meta.epoch, expires_at } } };
    });
  }

  #leaseOp(event, { session, worktree_id, fencing_token }, fn) {
    return this.#decide(event, {}, (now, meta) => {
      if (typeof session !== 'string') deny('request_malformed');
      const s = this.#session(session, now, meta);
      if (!this.#leaseCurrent(String(worktree_id), fencing_token, s.session_ref, now, meta.epoch)) deny('lease_not_current');
      return { audit: { session: s.session_ref, fencing_token }, result: fn(now, s) ?? {} };
    });
  }
  renewLease({ ttl_ms, ...l }) {
    return this.#leaseOp('lease.renew', l, (now, s) => {
      if (!isCount(ttl_ms) || ttl_ms === 0 || ttl_ms > this.#p.grant.max_ttl_ms) deny('request_malformed');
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
