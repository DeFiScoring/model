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
import { randomBytes } from 'node:crypto';
import { chmodSync, existsSync, mkdirSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { canonical, sha256 } from '../../src/lib/canonical.mjs';
import { DsiError } from '../../src/lib/errors.mjs';
import { pause, Queue, RefusalLog } from './side-files.mjs';

export const SCHEMA_VERSION = 1;
const ZERO = '0'.repeat(64);

export class AuthorityError extends DsiError {
  constructor(code) { super(/rolled_back|schema/.test(code) ? 'drift' : /missing|corrupt|broken|disk|unavailable/.test(code) ? 'unavailable' : 'refused', code); }
}

/** A full or failing disk is not a damaged file, and the operator does something else about it. */
const diskProblem = (e) => (e?.errcode === 13 || e?.code === 'ENOSPC' ? 'disk_full' : [10, 14].includes(e?.errcode & 255) ? 'authority_unavailable' : 'authority_corrupt');

const DB_FILE = 'authority.sqlite';
const ANCHOR_FILE = 'anchor.sqlite';
// Exists only while somebody is stopping everything. A file needs no database
// lock, so it works at once however many writers are waiting. Each request has
// its own file: finishing one stop must not end a later one.
const STOP_FILE = 'stopping';
const QUEUE_DIR = 'waiting';
const REFUSED_FILE = 'refused';
const AUDIT_BATCH = 500;
const BUSY_MS = 10_000;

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
  db.exec(`PRAGMA busy_timeout = ${BUSY_MS}; PRAGMA journal_mode = DELETE; PRAGMA synchronous = FULL; PRAGMA trusted_schema = OFF;`);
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
  return new Authority(db, now, anchorDir);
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
    // A held lock is no damage. The advice for a damaged file is to restore a backup.
    throw new AuthorityError(((e?.errcode ?? 0) & 0xff) === 5 ? 'authority_busy' : 'authority_corrupt');
  }
  return new Authority(db, now, anchorDir);
}

/** Runs fn without waiting for a lock. False when somebody holds it. */
function atOnce(db, fn) {
  db.exec('PRAGMA busy_timeout = 0');
  try { fn(); return true; } catch (e) { if (e?.errcode === 5) return false; throw e; } finally { db.exec(`PRAGMA busy_timeout = ${BUSY_MS}`); }
}

/** Reads that belong together. Without this, another process can commit between two of them. */
function snapshot(db, fn) {
  // The lock is taken here, in short steps. SQLite's own waiting grows to 100 ms and then keeps missing its chance.
  for (const end = performance.now() + BUSY_MS; !atOnce(db, () => { db.exec('BEGIN'); try { db.prepare('SELECT 1 FROM main.meta, anchor.floor').get(); } catch (e) { db.exec('ROLLBACK'); throw e; } });) {
    if (performance.now() >= end) throw new AuthorityError('authority_busy');
    pause(1);
  }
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
    let prev = ZERO; let seq = 0;
    for (const r of db.prepare('SELECT * FROM audit WHERE seq BETWEEN 1 AND ? ORDER BY seq').iterate(floor.audit_seq)) { if (follows(r, prev, seq) === null) throw new AuthorityError('audit_broken'); prev = r.hash; seq = r.seq; }
    // The same length with other entries, or more than the anchor knows, is no older copy.
    if (foreignEntries(db) > 0 || (seq === floor.audit_seq && prev !== floor.audit_hash)) throw new AuthorityError('audit_broken');
    const lost = floor.audit_seq - seq;
    // Only an older copy may miss entries. This one is as new as the anchor, so somebody removed them.
    if (lost > 0 && meta.generation >= floor.generation) throw new AuthorityError('audit_broken');
    appendAudit(db, { at: Math.max(now(), seen), event: 'recovered', code: 'recovered', lost_audit_entries: lost, prior_audit_hash: floor.audit_hash }, floor.audit_seq + 1);
    db.exec('COMMIT');
    return Object.assign(new Authority(db, now, anchorDir), { lostAuditEntries: lost });
  } catch (e) {
    db?.close();
    if (e instanceof AuthorityError) throw e;
    throw new AuthorityError(diskProblem(e));
  }
}

/** Writes one stop request. Needs no usable authority, only the folder of the anchor. */
export function announceStop(anchorDir) { writeFileSync(join(anchorDir, `${STOP_FILE}-${randomBytes(8).toString('hex')}`), '', { flag: 'wx', mode: 0o600 }); }

/** One entry of the chain after `prev` and `seq`. Returns the lost entries before it, or null when it does not fit. */
function follows(r, prev, seq) {
  if (r.prev !== prev || sha256(`${r.seq}\n${r.prev}\n${r.body}`) !== r.hash) return null;
  let b; try { b = JSON.parse(r.body); } catch { return null; }
  if (b === null || typeof b !== 'object') return null;
  // Somebody changed the entries before this one. Nothing after it makes that good.
  if (b.event === 'audit.broken') return null;
  if (r.seq === seq + 1) return 0;
  // Only a recovery entry may follow a gap, and it states the size.
  return b.event === 'recovered' && b.lost_audit_entries === r.seq - seq - 1 ? b.lost_audit_entries : null;
}

// Compared inside SQL: a number that somebody planted can be too large to read here.
/** Entries outside the numbers that the anchor knows. This module never writes any. */
const foreignEntries = (db) => db.prepare("SELECT COUNT(*) n FROM audit, anchor.floor f WHERE seq < 1 OR seq > f.audit_seq").get().n;
/** An error of SQLite about the tables or their content, not about a lock, the disk or the permissions. */
const tablesUnusable = (e) => e?.tables === true || e?.code === 'ERR_OUT_OF_RANGE' || (e?.code === 'ERR_SQLITE_ERROR' && ([1, 11, 20, 26].includes(e.errcode & 0xff) || e.errcode === 1811));
/**
 * Runs a write that no rule of this module can refuse. If a constraint does, somebody added it. Everywhere else such an
 * error can come from a request, and a request must never look like damage.
 */
function unruled(write) { try { return write(); } catch (e) { if (e?.code === 'ERR_SQLITE_ERROR' && (e.errcode & 0xff) === 19) throw Object.assign(new AuthorityError('authority_unavailable'), { tables: true }); throw e; } }
/** The newest entry is not the one that the anchor remembers. The next entry would hide that, so it is asked before. */
const auditHeadChanged = (db) => db.prepare(`SELECT COALESCE((SELECT MAX(seq) FROM audit), 0) IS NOT f.audit_seq OR (SELECT MIN(seq) FROM audit) < 1 OR COALESCE((SELECT hash FROM audit ORDER BY seq DESC LIMIT 1), '${ZERO}') IS NOT f.audit_hash x FROM anchor.floor f`).get().x === 1;

function appendAudit(db, event, forceSeq) {
  const last = db.prepare('SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1').get() ?? { seq: 0, hash: ZERO };
  const seq = forceSeq ?? last.seq + 1;
  const body = canonical(event);
  const hash = sha256(`${seq}\n${last.hash}\n${body}`);
  unruled(() => db.prepare('INSERT INTO audit VALUES (?, ?, ?, ?)').run(seq, last.hash, body, hash));
  db.prepare('UPDATE anchor.floor SET audit_seq = ?, audit_hash = ?').run(seq, hash);
  return `audit-${seq}-${hash.slice(0, 12)}`;
}

export class Authority {
  #db; #now; #anchorDir; #queue; #refused; #depth = 0; #reading = false; #withoutAudit = false;
  constructor(db, now, anchorDir) { this.#db = db; this.#now = now; this.#anchorDir = anchorDir; this.#queue = new Queue(join(anchorDir, QUEUE_DIR)); this.#refused = new RefusalLog(join(anchorDir, REFUSED_FILE)); }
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
  stopping() { return this.stops().length > 0; }
  /** The open stop requests. A folder that cannot be read counts as one. */
  stops() { try { return readdirSync(this.#anchorDir).filter((n) => n.startsWith(STOP_FILE)); } catch { return ['unreadable']; } }
  announceStop() { announceStop(this.#anchorDir); }
  /** Only after the halt has committed, and only for the requests that were there before it. */
  endStop(stops) { for (const n of stops) rmSync(join(this.#anchorDir, n), { force: true }); }

  /** Remembers a refusal that could not go into the audit, because a stop is announced and nothing may wait. */
  noteRefusal(entry) { const at = this.#now(); this.#refused.note({ at: Number.isSafeInteger(at) ? at : 0, ...entry }); }
  refusalsPending() { return this.#refused.pending(); }
  /** Takes those refusals into the audit, each batch once, also after a crash halfway. */
  recordRefusals() {
    this.#refused.take((file, read) => this.tx(() => {
      // Asked in the same transaction, because another process can take over the same file. Its name is random.
      const before = this.all('SELECT body FROM audit WHERE instr(body, ?) > 0', file).map((r) => JSON.parse(r.body)).filter((b) => b.event === 'stop.refusals' && b.batch === file).map((b) => b.until);
      const { entries, unreadable, only_counted, exact, until } = read(Math.max(0, ...before)); if (before.includes(until)) return until;
      const at = this.meta().last_seen_ms;
      // The lines come from a file that nothing protects. So each keeps its own name for the event and can never pose as
      // an entry of this module, such as a recovery.
      for (const e of entries) this.audit({ ...e, at, event: 'stop.refused', refused_event: e.event.slice(0, 64), refused_at: e.at, during_stop: true });
      this.audit({ at, event: 'stop.refusals', batch: file, until, entries: entries.length, unreadable, only_counted, only_counted_is_exact: exact, code: 'recorded' });
      return until;
    }, { whileStopping: true }));
  }

  /**
   * One write transaction over both files. `fn` receives the time. While somebody is stopping everything, only the
   * halt itself, other withdrawals and records of what already happened go through (`whileStopping`).
   */
  tx(fn, { whileStopping = false, halts = false } = {}) {
    try { return this.#once(fn, whileStopping, false, halts); } catch (e) {
      // Somebody changed the tables themselves. A stop or withdrawal must not depend on that, so it goes on without them.
      if (!whileStopping || !tablesUnusable(e)) throw e;
      return this.#once(fn, true, true, halts);
    }
  }
  #once(fn, whileStopping, withoutAudit, halts) {
    if (this.#depth) throw new AuthorityError('nested_transaction');
    if (!whileStopping && this.stopping()) throw new AuthorityError('halted');
    // Whoever stops, withdraws or records goes first.
    if (!this.#queue.take(() => atOnce(this.#db, () => this.#db.exec('BEGIN IMMEDIATE')), { ms: BUSY_MS, urgent: whileStopping })) throw new AuthorityError('authority_busy');
    this.#depth = 1; this.#withoutAudit = withoutAudit;
    try {
      // Another process may have replaced a file since open().
      const m = this.meta(); const f = this.floor();
      if (m.generation !== f.generation || m.epoch !== f.epoch) throw new AuthorityError('authority_rolled_back');
      // The wait for the lock can be long. Ask again.
      if (!whileStopping && this.stopping()) throw new AuthorityError('halted');
      if (withoutAudit) {
        // This module has no triggers. The anchor gets a digest that no entry has, so nobody can work or resume again on
        // this state. Only an older copy can be restored, and it will show a lost entry.
        for (const at of ['main', 'anchor']) for (const { name } of this.all(`SELECT name FROM ${at}.sqlite_master WHERE type = 'trigger'`)) this.#db.exec(`DROP TRIGGER ${at}."${name.replaceAll('"', '""')}"`);
        this.run('UPDATE meta SET halted = 1');
        this.run("UPDATE anchor.floor SET audit_seq = audit_seq + 1, audit_hash = 'audit-unusable'");
      } else if (this.#headChanged(whileStopping)) {
        if (!whileStopping) throw new AuthorityError('audit_broken');
        // Stopping and withdrawing still work. The damage is written down for good, and everything halts.
        const f0 = this.floor(); const foreign = foreignEntries(this.#db);
        this.run('UPDATE meta SET halted = 1');
        // Entries that this module did not write move aside. They stay for whoever investigates, and block nothing.
        if (foreign) { this.#db.exec('CREATE TABLE IF NOT EXISTS audit_foreign (seq, prev, body, hash)'); this.run('INSERT INTO audit_foreign SELECT * FROM audit WHERE seq < 1 OR seq > ?', f0.audit_seq); this.run('DELETE FROM audit WHERE seq < 1 OR seq > ?', f0.audit_seq); }
        const found = this.get('SELECT MAX(seq) n FROM audit').n ?? 0;
        appendAudit(this.#db, { at: m.last_seen_ms, event: 'audit.broken', expected_entry: f0.audit_seq, expected_hash: f0.audit_hash, found_entry: found, foreign_entries: foreign, code: 'halted' }, f0.audit_seq + 1);
      }
      const out = fn(this.#now(), m);
      this.run('UPDATE meta SET generation = generation + 1');
      this.run('UPDATE anchor.floor SET generation = generation + 1');
      // Read back, so that nobody reports a halt that a trigger has undone.
      if ((halts || withoutAudit) && this.meta().halted !== 1) throw Object.assign(new AuthorityError('authority_unavailable'), { tables: true });
      this.#db.exec('COMMIT');
      return out;
    } catch (e) {
      try { this.#db.exec('ROLLBACK'); } catch { /* already rolled back by SQLite */ }
      throw e;
    } finally { this.#depth = 0; this.#withoutAudit = false; }
  }
  #headChanged(whileStopping) { try { return auditHeadChanged(this.#db); } catch (e) { if (whileStopping || !tablesUnusable(e)) throw e; return true; } }

  /** A write that a halt can do without. On damaged tables it is left out, once the transaction goes on without them and halts. */
  tidy(sql, ...a) { try { unruled(() => this.run(sql, ...a)); } catch (e) { if (!this.#withoutAudit || !tablesUnusable(e)) throw e; } }
  /**
   * Reads back that a withdrawal took effect. A trigger or a rule that somebody added can skip a write without an error. The
   * first time this counts as damage. If it is still not there after the triggers are gone, the caller gets the error.
   */
  must(holds) { if (!holds()) throw Object.assign(new AuthorityError('authority_unavailable'), { tables: true }); }
  /** null when the audit itself is unusable and somebody stops or withdraws all the same. */
  audit(event) { return this.#withoutAudit ? null : appendAudit(this.#db, event); }
  observeTime(t) {
    this.run('UPDATE meta SET last_seen_ms = MAX(last_seen_ms, ?)', t);
    this.run('UPDATE anchor.floor SET last_seen_ms = MAX(last_seen_ms, ?)', t);
  }
  /**
   * Turns the remembered time back to t. Only for a clock that ran ahead, only while halted, and always with a new
   * epoch, so that nothing that had expired or was used counts again. The caller has checked the signature.
   */
  turnBack(t) {
    if (!this.meta().halted) throw new AuthorityError('not_halted');
    this.run('UPDATE meta SET last_seen_ms = ?', t);
    this.run('UPDATE anchor.floor SET last_seen_ms = ?', t);
    // The ledger (#47) keeps its records here. An open one waits for its own running time, not for the wrong year.
    if (this.get("SELECT 1 x FROM anchor.sqlite_master WHERE name = 'operations'")) this.run("UPDATE anchor.operations SET deadline = MIN(deadline, ? + MAX(0, deadline - started_at)) WHERE state IN ('started', 'unknown')", t);
    this.bumpEpoch();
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
      const rows = this.all('SELECT * FROM audit WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT ?', seq, this.floor().audit_seq, AUDIT_BATCH);
      for (const r of rows) {
        const lost = follows(r, prev, seq); if (lost === null) return { ok: false, at: r.seq };
        if (lost) gaps.push({ after: seq, lost });
        prev = r.hash; seq = r.seq; row(r);
      }
      if (rows.length === AUDIT_BATCH) return null;
      const f = this.floor(); last();
      return f.audit_seq === seq && f.audit_hash === prev && !foreignEntries(this.#db) ? { ok: true, length: seq, gaps } : { ok: false, at: seq + 1 };
    };
    while (out === null) out = this.read(batch);
    return out;
  }
}
