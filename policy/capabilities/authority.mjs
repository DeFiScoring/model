// Durable authority state: sessions, grants, consumed approvals, budgets,
// leases, revocations and the audit chain.
//
// Two SQLite files committed in ONE transaction:
//   <dir>/authority.sqlite     everything; may be backed up and restored
//   <anchorDir>/anchor.sqlite  the floors that must never go backwards:
//                              generation, epoch, fencing token, revocations
// Restoring an old authority.sqlite leaves its generation behind the anchor's,
// and open() refuses it ('authority_rolled_back'). Recovery is explicit
// (recoverAuthority): it starts a new epoch, which invalidates every session,
// grant, lease and unused approval in the restored copy, and stays halted
// until a human resumes it. The anchor must not live in the same backup set.
import { DatabaseSync } from 'node:sqlite';
import { chmodSync, closeSync, existsSync, mkdirSync, openSync, rmSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { canonical, sha256 } from '../../src/lib/canonical.mjs';
import { DsiError } from '../../src/lib/errors.mjs';

export const SCHEMA_VERSION = 1;
const ZERO = '0'.repeat(64);

export class AuthorityError extends DsiError {
  constructor(code) { super(/rolled_back|schema/.test(code) ? 'drift' : /missing|corrupt/.test(code) ? 'unavailable' : 'refused', code); }
}

const DB_FILE = 'authority.sqlite';
const ANCHOR_FILE = 'anchor.sqlite';
// Exists only while somebody is stopping everything. A file needs no database
// lock, so it works at once however many writers are waiting.
const STOP_FILE = 'stopping';
const AUDIT_BATCH = 500;

const DDL = `
CREATE TABLE meta (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL, generation INTEGER NOT NULL, epoch INTEGER NOT NULL, halted INTEGER NOT NULL, last_seen_ms INTEGER NOT NULL);
CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, session_ref TEXT NOT NULL UNIQUE, actor TEXT NOT NULL, role TEXT NOT NULL, duty TEXT NOT NULL, purpose TEXT NOT NULL, task_id TEXT NOT NULL, epoch INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, taint INTEGER NOT NULL DEFAULT 0, limits TEXT NOT NULL, used TEXT NOT NULL, reserved TEXT NOT NULL);
CREATE TABLE duties (task_id TEXT NOT NULL, actor TEXT NOT NULL, duty TEXT NOT NULL, PRIMARY KEY (task_id, actor, duty));
CREATE TABLE grants (grant_id TEXT PRIMARY KEY, session_ref TEXT NOT NULL, operation TEXT NOT NULL, tool_digest TEXT NOT NULL, binding TEXT NOT NULL, epoch INTEGER NOT NULL, expires_at INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('issued','redeemed','settled','revoked')), cost TEXT NOT NULL, lease_worktree TEXT, lease_token INTEGER);
CREATE TABLE approvals_used (approval_id TEXT PRIMARY KEY, binding TEXT NOT NULL, used_at INTEGER NOT NULL);
CREATE TABLE leases (worktree_id TEXT PRIMARY KEY, holder TEXT NOT NULL, session_ref TEXT NOT NULL, base_sha TEXT NOT NULL, fencing_token INTEGER NOT NULL, epoch INTEGER NOT NULL, expires_at INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('active','released')));
CREATE TABLE audit (seq INTEGER PRIMARY KEY, prev TEXT NOT NULL, body TEXT NOT NULL, hash TEXT NOT NULL);
`;
const ANCHOR_DDL = `
CREATE TABLE anchor.floor (id INTEGER PRIMARY KEY CHECK (id = 1), generation INTEGER NOT NULL, epoch INTEGER NOT NULL, fence INTEGER NOT NULL, audit_seq INTEGER NOT NULL, audit_hash TEXT NOT NULL, last_seen_ms INTEGER NOT NULL);
CREATE TABLE anchor.revoked (kind TEXT NOT NULL, id TEXT NOT NULL, reason TEXT NOT NULL, revoked_at INTEGER NOT NULL, PRIMARY KEY (kind, id));
`;
export const REVOCABLE = Object.freeze(['actor', 'signing-key', 'tool-digest', 'approval', 'record', 'record-digest']);

function attach(dir, anchorDir) {
  const db = new DatabaseSync(join(dir, DB_FILE));
  // Rollback-journal mode, not WAL: SQLite commits attached files atomically
  // only in rollback-journal mode.
  db.exec('PRAGMA busy_timeout = 10000; PRAGMA journal_mode = DELETE; PRAGMA synchronous = FULL; PRAGMA trusted_schema = OFF;');
  db.prepare('ATTACH DATABASE ? AS anchor').run(join(anchorDir, ANCHOR_FILE));
  db.exec('PRAGMA anchor.journal_mode = DELETE; PRAGMA anchor.synchronous = FULL;');
  return db;
}

function privateDir(d) {
  mkdirSync(d, { recursive: true, mode: 0o700 });
  chmodSync(d, 0o700);
}

export function createAuthority({ dir, anchorDir, now = Date.now }) {
  if (resolve(dir) === resolve(anchorDir)) throw new AuthorityError('anchor_not_separate');
  if (existsSync(join(dir, DB_FILE)) || existsSync(join(anchorDir, ANCHOR_FILE))) throw new AuthorityError('authority_exists');
  privateDir(dir); privateDir(anchorDir);
  const db = attach(dir, anchorDir);
  db.exec('BEGIN IMMEDIATE');
  db.exec(DDL); db.exec(ANCHOR_DDL);
  const t = now();
  db.prepare('INSERT INTO meta VALUES (1, ?, 1, 1, 0, ?)').run(SCHEMA_VERSION, t);
  db.prepare('INSERT INTO anchor.floor VALUES (1, 1, 1, 0, 0, ?, ?)').run(ZERO, t);
  db.exec('COMMIT');
  return new Authority(db, now, join(anchorDir, STOP_FILE));
}

export function openAuthority({ dir, anchorDir, now = Date.now }) {
  if (!existsSync(join(dir, DB_FILE))) throw new AuthorityError('authority_missing');
  if (!existsSync(join(anchorDir, ANCHOR_FILE))) throw new AuthorityError('anchor_missing');
  if ((statSync(dir).mode & 0o077) !== 0 || (statSync(anchorDir).mode & 0o077) !== 0) throw new AuthorityError('authority_permissions');
  let db;
  try {
    db = attach(dir, anchorDir);
    snapshot(db, () => checkState(db));
  } catch (e) {
    db?.close();
    if (e instanceof AuthorityError) throw e;
    throw new AuthorityError('authority_corrupt');
  }
  return new Authority(db, now, join(anchorDir, STOP_FILE));
}

/** Reads that belong together. Without this, another process can commit between two of them. */
function snapshot(db, fn) {
  db.exec('BEGIN');
  try { return fn(); } finally { try { db.exec('ROLLBACK'); } catch { /* already rolled back by SQLite */ } }
}

function checkState(db) {
  for (const s of ['main', 'anchor']) {
    if (db.prepare(`PRAGMA ${s}.integrity_check`).get().integrity_check !== 'ok') throw new AuthorityError('authority_corrupt');
  }
  const meta = db.prepare('SELECT * FROM meta').get();
  const floor = db.prepare('SELECT * FROM anchor.floor').get();
  if (!meta || !floor) throw new AuthorityError('authority_corrupt');
  if (meta.schema_version !== SCHEMA_VERSION) throw new AuthorityError('authority_schema');
  if (meta.generation < floor.generation || meta.epoch < floor.epoch) throw new AuthorityError('authority_rolled_back');
  // Both files commit together, so the database can only be ahead when the
  // anchor itself was replaced by an older copy.
  if (meta.generation > floor.generation || meta.epoch > floor.epoch) throw new AuthorityError('anchor_rolled_back');
}

/**
 * Accept a restored authority.sqlite under the surviving anchor. Everything
 * that carried authority is dropped; the audit history and the record of used
 * approvals stay. The result is halted.
 */
export function recoverAuthority({ dir, anchorDir, now = Date.now }) {
  if (!existsSync(join(anchorDir, ANCHOR_FILE))) throw new AuthorityError('anchor_missing');
  if (!existsSync(join(dir, DB_FILE))) throw new AuthorityError('authority_missing');
  privateDir(dir); privateDir(anchorDir);
  let db;
  try {
    db = attach(dir, anchorDir);
    try { snapshot(db, () => checkState(db)); } catch (e) {
      if (e.code !== 'authority_rolled_back') throw e;
    }
    db.exec('BEGIN IMMEDIATE');
    const meta = db.prepare('SELECT * FROM meta').get();
    const floor = db.prepare('SELECT * FROM anchor.floor').get();
    const generation = Math.max(meta.generation, floor.generation) + 1;
    const epoch = Math.max(meta.epoch, floor.epoch) + 1;
    const seen = Math.max(meta.last_seen_ms, floor.last_seen_ms);
    db.exec("UPDATE sessions SET revoked = 1; UPDATE grants SET state = 'revoked' WHERE state IN ('issued','redeemed'); UPDATE leases SET state = 'released';");
    db.prepare('UPDATE meta SET generation = ?, epoch = ?, halted = 1, last_seen_ms = ?').run(generation, epoch, seen);
    db.prepare('UPDATE anchor.floor SET generation = ?, epoch = ?, last_seen_ms = ?').run(generation, epoch, seen);
    const lost = floor.audit_seq - (db.prepare('SELECT MAX(seq) n FROM audit').get().n ?? 0);
    appendAudit(db, { at: Math.max(now(), seen), event: 'recovered', code: 'recovered', lost_audit_entries: lost, prior_audit_hash: floor.audit_hash }, floor.audit_seq + 1);
    db.exec('COMMIT');
    return Object.assign(new Authority(db, now, join(anchorDir, STOP_FILE)), { lostAuditEntries: lost });
  } catch (e) {
    db?.close();
    if (e instanceof AuthorityError) throw e;
    throw new AuthorityError('authority_corrupt');
  }
}

function appendAudit(db, event, forceSeq) {
  const last = db.prepare('SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1').get() ?? { seq: 0, hash: ZERO };
  const seq = forceSeq ?? last.seq + 1;
  const body = canonical(event);
  const hash = sha256(`${seq}\n${last.hash}\n${body}`);
  db.prepare('INSERT INTO audit VALUES (?, ?, ?, ?)').run(seq, last.hash, body, hash);
  db.prepare('UPDATE anchor.floor SET audit_seq = ?, audit_hash = ?').run(seq, hash);
  return `audit-${seq}-${hash.slice(0, 12)}`;
}

export class Authority {
  #db; #now; #stopFile; #depth = 0; #reading = false;
  constructor(db, now, stopFile) { this.#db = db; this.#now = now; this.#stopFile = stopFile; }
  close() { this.#db.close(); }
  get(sql, ...a) { return this.#db.prepare(sql).get(...a); }
  all(sql, ...a) { return this.#db.prepare(sql).all(...a); }
  run(sql, ...a) {
    if (!this.#depth || this.#reading) throw new AuthorityError('write_outside_transaction');
    return this.#db.prepare(sql).run(...a);
  }
  meta() { return this.get('SELECT * FROM meta'); }
  floor() { return this.get('SELECT * FROM anchor.floor'); }

  /** Several reads of one moment. Inside a write transaction they already are. */
  read(fn) { return this.#depth ? fn() : snapshot(this.#db, () => { this.#depth = 1; this.#reading = true; try { return fn(); } finally { this.#depth = 0; this.#reading = false; } }); }

  /** True from the moment somebody asks for a stop until the halt is durable. A stop that died halfway leaves it true. */
  stopping() { return existsSync(this.#stopFile); }
  announceStop() { closeSync(openSync(this.#stopFile, 'w', 0o600)); }
  /** Only after the halt has committed. */
  endStop() { rmSync(this.#stopFile, { force: true }); }

  /**
   * One write transaction over both files. `fn` receives the time. While somebody is stopping everything, only the
   * halt itself, other withdrawals and records of what already happened go through (`whileStopping`).
   */
  tx(fn, { whileStopping = false } = {}) {
    if (this.#depth) throw new AuthorityError('nested_transaction');
    if (!whileStopping && this.stopping()) throw new AuthorityError('halted');
    this.#db.exec('BEGIN IMMEDIATE');
    this.#depth = 1;
    try {
      // Another process may have replaced a file since open().
      const m = this.meta(); const f = this.floor();
      if (m.generation !== f.generation || m.epoch !== f.epoch) throw new AuthorityError('authority_rolled_back');
      // The wait for the lock can be long. Ask again.
      if (!whileStopping && this.stopping()) throw new AuthorityError('halted');
      const out = fn(this.#now(), m);
      this.run('UPDATE meta SET generation = generation + 1');
      this.run('UPDATE anchor.floor SET generation = generation + 1');
      this.#db.exec('COMMIT');
      return out;
    } catch (e) {
      try { this.#db.exec('ROLLBACK'); } catch { /* already rolled back by SQLite */ }
      throw e;
    } finally { this.#depth = 0; }
  }

  audit(event) { return appendAudit(this.#db, event); }
  observeTime(t) {
    this.run('UPDATE meta SET last_seen_ms = MAX(last_seen_ms, ?)', t);
    this.run('UPDATE anchor.floor SET last_seen_ms = MAX(last_seen_ms, ?)', t);
  }
  bumpEpoch() {
    this.run('UPDATE meta SET epoch = epoch + 1');
    this.run('UPDATE anchor.floor SET epoch = epoch + 1');
  }
  nextFence() {
    this.run('UPDATE anchor.floor SET fence = fence + 1');
    return this.floor().fence;
  }
  isRevoked(kind, id) { return this.get('SELECT 1 x FROM anchor.revoked WHERE kind = ? AND id = ?', kind, id) !== undefined; }
  revoked(kind) { return this.all('SELECT id FROM anchor.revoked WHERE kind = ? ORDER BY id', kind).map((r) => r.id); }

  /**
   * Recomputes the audit chain and compares its head with the anchor. It reads in batches and lets writers in between:
   * entries are only ever added, so a part that was checked stays checked. The last batch and the anchor are read
   * together. `row` sees every entry; `last` runs in the same moment as the comparison with the anchor.
   */
  verifyAudit({ row = () => {}, last = () => {} } = {}) {
    let prev = ZERO; let seq = 0; const gaps = []; let out = null;
    const batch = () => {
      const rows = this.all('SELECT * FROM audit WHERE seq > ? ORDER BY seq LIMIT ?', seq, AUDIT_BATCH);
      for (const r of rows) {
        if (r.prev !== prev || sha256(`${r.seq}\n${r.prev}\n${r.body}`) !== r.hash) return { ok: false, at: r.seq };
        if (r.seq !== seq + 1) {
          // Only a recovery entry may follow a gap, and it states the size.
          const b = JSON.parse(r.body);
          if (b.event !== 'recovered' || b.lost_audit_entries !== r.seq - seq - 1) return { ok: false, at: r.seq };
          gaps.push({ after: seq, lost: b.lost_audit_entries });
        }
        prev = r.hash; seq = r.seq; row(r);
      }
      if (rows.length === AUDIT_BATCH) return null;
      const f = this.floor(); last();
      return f.audit_seq === seq && f.audit_hash === prev ? { ok: true, length: seq, gaps } : { ok: false, at: seq + 1 };
    };
    while (out === null) out = this.read(batch);
    return out;
  }
}
