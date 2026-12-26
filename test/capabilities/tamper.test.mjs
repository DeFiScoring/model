// Somebody changes the audit file and work goes on. The next entry must not
// make that look right again. Found by an independent review.
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { cpSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { announceStop, openAuthority, recoverAuthority } from '../../policy/capabilities/authority.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { sha256 } from '../../src/lib/canonical.mjs';
import { harness, TOOLS } from './fixtures/broker-harness.mjs';

const open = (h, dir = h.dirs.dir) => new DatabaseSync(join(dir, 'authority.sqlite'));
const edit = (h, fn) => { const db = open(h); try { fn(db); } finally { db.close(); } };
/** Changes one entry and builds a chain that is right in itself. */
const rewrite = (db) => {
  let prev = '0'.repeat(64);
  for (const r of db.prepare('SELECT * FROM audit ORDER BY seq').all()) { const body = r.seq === 2 ? r.body.replace('agent-a', 'agent-z') : r.body; const hash = sha256(`${r.seq}\n${prev}\n${body}`); db.prepare('UPDATE audit SET prev = ?, body = ?, hash = ? WHERE seq = ?').run(prev, body, hash, r.seq); prev = hash; }
};
const DAMAGE = {
  'the newest entry is gone': (db) => db.exec('DELETE FROM audit WHERE seq = (SELECT MAX(seq) FROM audit)'),
  'the newest entries are gone': (db) => db.exec('DELETE FROM audit WHERE seq > 2'),
  'an old entry is rewritten with all that follow': rewrite,
};
for (const [name, damage] of Object.entries(DAMAGE)) {
  test(`audit: ${name}, and nothing can hide it`, (t) => {
    const h = harness(t); const s = h.open('repository-analyst'); h.open('repository-analyst'); h.broker.revoke({ kind: 'actor', id: 'agent-b', by: 'owner-1', reason: 'left' });
    const before = join(h.root, 'copy'); cpSync(h.dirs.dir, before, { recursive: true }); // an older honest copy
    h.open('repository-analyst'); edit(h, damage); assert.equal(h.authority.verifyAudit().ok, false);
    const d = h.broker.authorize(h.request('repository-analyst', s)); assert.deepEqual([d.decision, d.code], ['deny', 'authority_unavailable']);
    // Taking rights away still works. It writes the damage down for good and halts.
    h.broker.revoke({ kind: 'actor', id: 'agent-c', by: 'owner-1', reason: 'left' });
    assert.deepEqual([h.authority.isRevoked('actor', 'agent-c'), h.authority.meta().halted, h.authority.verifyAudit().ok], [true, 1, false]);
    h.broker.halt({ by: 'owner-1', reason: 'damage' }); assert.equal(h.authority.verifyAudit().ok, false);
    assert.equal(h.resume().code, 'audit_broken'); h.authority.close();
    assert.throws(() => recoverAuthority({ ...h.dirs, now: () => h.clock.t }), { code: 'audit_broken' });
    const a = recoverAuthority({ dir: before, anchorDir: h.dirs.anchorDir, now: () => h.clock.t }); t.after(() => a.close());
    assert.equal(a.verifyAudit().ok, true); assert.ok(a.lostAuditEntries > 0);
    const b = new Broker({ authority: a, principals: h.principals, tools: TOOLS }); assert.equal(h.resume('resume.restored', b).code, 'allowed');
  });
}

for (const [name, seq] of [['far too large to read', '1152921504606846976'], ['the largest whole number', '9007199254740991'], ['only a little ahead', '900'], ['negative', '-1'], ['zero', '0'], ['the smallest there is', '-9223372036854775808']]) {
  test(`audit: a planted entry with a number that is ${name} blocks neither a withdrawal nor a stop`, (t) => {
    const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r); assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, true);
    edit(h, (db) => db.exec(`INSERT INTO audit VALUES (${seq}, 'x', '{}', 'y')`)); assert.equal(h.authority.verifyAudit().ok, false);
    h.broker.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' }); assert.equal(h.authority.isRevoked('actor', 'agent-a'), true);
    assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, false);
    h.broker.halt({ by: 'owner-1', reason: 'damage' }); assert.equal(h.authority.meta().halted, 1);
    assert.equal(h.authority.get('SELECT COUNT(*) n FROM audit_foreign').n, 1, 'kept for the investigation'); assert.equal(h.authority.verifyAudit().ok, false);
    h.authority.close(); assert.throws(() => recoverAuthority({ ...h.dirs, now: () => h.clock.t }), { code: 'audit_broken' });
  });
}

const HOSTILE = {
  'a trigger that aborts': "CREATE TRIGGER \"a\"\"b\" BEFORE INSERT ON audit BEGIN SELECT RAISE(ABORT, 'no'); END",
  'a trigger on the halt': "CREATE TRIGGER x BEFORE UPDATE ON meta BEGIN SELECT RAISE(ABORT, 'no'); END",
  'an extra column': 'ALTER TABLE audit ADD COLUMN more TEXT',
  'no audit at all': 'DROP TABLE audit',
  'a rule that the audit cannot meet': 'ALTER TABLE audit RENAME TO a2; CREATE TABLE audit (seq INTEGER PRIMARY KEY, prev TEXT NOT NULL, body TEXT NOT NULL CHECK (instr(body, \'"by"\') = 0), hash TEXT NOT NULL); INSERT INTO audit SELECT * FROM a2',
  'a trigger that undoes the halt': 'CREATE TRIGGER z AFTER UPDATE OF halted ON meta WHEN NEW.halted = 1 BEGIN UPDATE meta SET halted = 0; END',
  'a table in the way': "CREATE TABLE audit_foreign (a); INSERT INTO audit VALUES (900, 'x', '{}', 'y')",
  'a view in the way': "CREATE VIEW audit_foreign AS SELECT 1 a; INSERT INTO audit VALUES (900, 'x', '{}', 'y')",
};
for (const [name, sql] of Object.entries(HOSTILE)) {
  test(`audit: ${name} blocks neither a withdrawal nor a stop, and nothing works afterwards`, (t) => {
    for (const first of ['revoke', 'halt']) {
      const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r); assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, true);
      const before = join(h.root, 'copy'); cpSync(h.dirs.dir, before, { recursive: true }); h.open('repository-analyst'); edit(h, (db) => db.exec(sql));
      if (first === 'revoke') { h.broker.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' }); assert.equal(h.authority.isRevoked('actor', 'agent-a'), true); assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, false); }
      h.broker.halt({ by: 'owner-1', reason: 'damage' }); assert.deepEqual([h.authority.meta().halted, h.authority.stopping()], [1, false]);
      assert.notEqual(h.resume().code, 'allowed'); assert.notEqual(h.broker.authorize(r).decision, 'allow'); h.authority.close();
      assert.throws(() => recoverAuthority({ ...h.dirs, now: () => h.clock.t }), (e) => ['audit_broken', 'authority_corrupt', 'authority_unavailable'].includes(e.code));
      const a = recoverAuthority({ dir: before, anchorDir: h.dirs.anchorDir, now: () => h.clock.t }); t.after(() => a.close()); assert.equal(a.verifyAudit().ok, true); assert.equal(a.isRevoked('actor', 'agent-a'), first === 'revoke');
      assert.equal(h.resume('resume.restored', new Broker({ authority: a, principals: h.principals, tools: TOOLS })).code, 'allowed');
    }
  });
}

test('audit: an entry that is no object is reported and never thrown', (t) => {
  for (const body of ['null', '5', 'no json']) {
    const h = harness(t); h.open('repository-analyst');
    edit(h, (db) => { const l = db.prepare('SELECT * FROM audit ORDER BY seq DESC LIMIT 1').get(); const hash = sha256(`${l.seq}\n${l.prev}\n${body}`); db.prepare('UPDATE audit SET body = ?, hash = ? WHERE seq = ?').run(body, hash, l.seq); });
    assert.equal(h.authority.verifyAudit().ok, false, body); h.broker.halt({ by: 'owner-1', reason: 'damage' }); assert.equal(h.resume().code, 'audit_broken');
  }
});

test('recovery: entries missing from a copy that is as new as the anchor are no ordinary loss', (t) => {
  const h = harness(t); h.open('repository-analyst'); h.open('repository-analyst'); h.authority.close(); edit(h, DAMAGE['the newest entry is gone']);
  assert.throws(() => recoverAuthority({ ...h.dirs, now: () => h.clock.t }), { code: 'audit_broken' });
});

test('a held lock is not reported as damage', (t) => {
  const h = harness(t); h.authority.close(); const db = open(h); t.after(() => db.close()); db.exec('PRAGMA busy_timeout = 0; BEGIN EXCLUSIVE');
  assert.throws(() => openAuthority(h.dirs), { code: 'authority_busy' });
});

test('recovery: a rewritten history of the same length is refused', (t) => {
  const h = harness(t); h.open('repository-analyst'); h.open('repository-analyst'); h.authority.close(); edit(h, rewrite);
  assert.throws(() => recoverAuthority({ ...h.dirs, now: () => h.clock.t }), { code: 'audit_broken' });
});

test('stop: finishing one stop does not end a later one', (t) => {
  const h = harness(t); const second = openAuthority({ ...h.dirs, now: () => h.clock.t }); t.after(() => second.close());
  const b = new Broker({ authority: second, principals: h.principals, tools: TOOLS });
  // The second operator asks after the first halt has committed, and then their process dies.
  const end = h.authority.endStop.bind(h.authority); h.authority.endStop = (stops) => { announceStop(h.dirs.anchorDir); end(stops); };
  h.broker.halt({ by: 'owner-1', reason: 'first' }); assert.equal(h.authority.stopping(), true);
  assert.equal(h.resume('resume.early', b).code, 'halted'); delete h.authority.endStop;
  b.halt({ by: 'owner-2', reason: 'second' }); assert.equal(h.authority.stopping(), false); assert.equal(h.resume('resume.later', b).code, 'allowed');
});

test('identity: a withdrawal and a duty cover every name of a person or model', (t) => {
  const h = harness(t); const names = ['agent-a', 'agent-a2']; const p = h.principals['agent-a'];
  const b = new Broker({ authority: h.authority, tools: TOOLS, principals: { ...h.principals, 'agent-a': { ...p, names }, 'agent-a2': { ...p, names } } });
  const ask = (actor, role, purpose, task_id = 'task-1') => b.openSession({ actor, role, purpose, task_id, ttl_ms: 60_000 }).code;
  assert.equal(ask('agent-a', 'python-ml-engineer', 'implement'), 'allowed');
  assert.equal(ask('agent-a2', 'independent-code-reviewer', 'review'), 'separation_of_duties');
  assert.deepEqual(b.writersOf('task-1'), ['agent-a']);
  b.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' });
  assert.equal(ask('agent-a2', 'repository-analyst', 'answer', 'task-2'), 'actor_revoked'); assert.equal(b.withdrawn('agent-a2'), true);
});

test('stop: it becomes durable without the tables that it only tidies up', (t) => {
  for (const sql of ['DROP TABLE sessions', 'DROP TABLE grants', 'DROP TABLE leases', 'CREATE UNIQUE INDEX one ON sessions(revoked) WHERE revoked = 1']) {
    const h = harness(t); h.open('repository-analyst'); h.open('repository-analyst'); edit(h, (db) => db.exec(sql));
    h.broker.halt({ by: 'owner-1', reason: 'damage' }); assert.deepEqual([h.authority.meta().halted, h.authority.stopping()], [1, false], sql); assert.notEqual(h.resume().code, 'allowed', sql);
  }
});

test('a request that breaks a rule of the tables is no damage, and halts nothing', (t) => {
  const h = harness(t); assert.throws(() => h.authority.tx(() => h.authority.run("INSERT INTO leases VALUES ('w', 'a', 's', 'b', 1, 1, 1, 'odd')"), { whileStopping: true }), (e) => (e.errcode & 0xff) === 19);
  assert.deepEqual([h.authority.meta().halted, h.authority.verifyAudit().ok], [0, true]);
});

test('withdrawing a session works on damaged tables too, and then halts everything', (t) => {
  for (const sql of ['DROP TABLE leases', 'CREATE UNIQUE INDEX one ON sessions(revoked) WHERE revoked = 1']) {
    const h = harness(t); const other = h.open('repository-analyst'); h.broker.revokeSession({ session_ref: other.session_ref, by: 'owner-1' });
    const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r); assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, true);
    edit(h, (db) => db.exec(sql)); h.broker.revokeSession({ session_ref: s.session_ref, by: 'owner-1' }); assert.deepEqual([h.broker.check(grant.grant_id, h.clock.t).ok, h.authority.meta().halted], [false, 1], sql);
  }
});

test('a withdrawal that a trigger skips without an error is noticed', (t) => {
  const anchored = (h, sql) => { const db = new DatabaseSync(join(h.dirs.anchorDir, 'anchor.sqlite')); try { db.exec(sql); } finally { db.close(); } };
  const skip = (on, table) => `CREATE TRIGGER skip BEFORE ${on} ON ${table} BEGIN SELECT RAISE(IGNORE); END`;
  for (const table of ['sessions', 'grants']) {
    const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r);
    edit(h, (db) => db.exec(skip('UPDATE', table))); h.broker.revokeSession({ session_ref: s.session_ref, by: 'owner-1' });
    assert.deepEqual([h.broker.check(grant.grant_id, h.clock.t).ok, h.authority.meta().halted], [false, 1], table);
  }
  const h = harness(t); anchored(h, skip('INSERT', 'revoked')); h.broker.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' });
  assert.deepEqual([h.authority.isRevoked('actor', 'agent-a'), h.authority.meta().halted], [true, 1]);
  const aborts = harness(t); anchored(aborts, "CREATE TRIGGER no BEFORE INSERT ON revoked BEGIN SELECT RAISE(ABORT, 'no'); END"); aborts.broker.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' });
  assert.deepEqual([aborts.authority.isRevoked('actor', 'agent-a'), aborts.authority.meta().halted], [true, 1]);
  // Leases and grants too: one is skipped, the other breaks a rule.
  const l = harness(t); const held = l.open('repository-analyst'); const lease = "INSERT INTO leases VALUES ('wt', 'agent-a', '" + held.session_ref + "', 'b', 1, 1, 9999999999999, 'active')";
  edit(l, (db) => { db.exec(lease); db.exec(skip('UPDATE', 'leases')); }); l.broker.revokeSession({ session_ref: held.session_ref, by: 'owner-1' });
  assert.deepEqual([l.authority.get('SELECT state FROM leases').state, l.authority.meta().halted], ['released', 1]);
  const g = harness(t); const q = g.open('repository-analyst'); for (let i = 0; i < 2; i += 1) g.broker.authorize(g.request('repository-analyst', q));
  edit(g, (db) => db.exec("CREATE UNIQUE INDEX one ON grants(state) WHERE state = 'revoked'")); g.broker.revokeSession({ session_ref: q.session_ref, by: 'owner-1' }); assert.equal(g.authority.meta().halted, 1);
  // A rule in the table stays. Then nobody hears that the withdrawal worked.
  const k = harness(t); anchored(k, "ALTER TABLE revoked RENAME TO r2; CREATE TABLE revoked (kind TEXT NOT NULL CHECK (kind <> 'actor'), id TEXT NOT NULL, reason TEXT NOT NULL, revoked_at INTEGER NOT NULL, PRIMARY KEY (kind, id))");
  assert.throws(() => k.broker.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' }), { code: 'authority_unavailable' }); assert.equal(k.authority.isRevoked('actor', 'agent-a'), false);
});

test('withdrawing a session ends its grants, and a full disk is no damage', (t) => {
  const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r);
  const run = h.authority.run.bind(h.authority); const full = (on) => { h.authority.run = (sql, ...a) => { if (sql.includes(on)) throw Object.assign(new Error('full'), { code: 'ERR_SQLITE_ERROR', errcode: 13 }); return run(sql, ...a); }; };
  full('UPDATE grants'); assert.throws(() => h.broker.revokeSession({ session_ref: s.session_ref, by: 'owner-1' }), { message: 'full' }); assert.equal(h.authority.meta().halted, 0);
  h.authority.run = run; h.broker.revokeSession({ session_ref: s.session_ref, by: 'owner-1' }); assert.equal(h.authority.get('SELECT state FROM grants WHERE grant_id = ?', grant.grant_id).state, 'revoked');
  // Also when the tables are damaged and the disk is full, the halt does not claim to have worked.
  edit(h, (db) => db.exec('DROP TABLE leases')); full('UPDATE sessions'); assert.throws(() => h.broker.halt({ by: 'owner-1', reason: 'x' }), { message: 'full' }); assert.deepEqual([h.authority.meta().halted, h.authority.stopping()], [0, true]);
  h.authority.run = run; h.broker.halt({ by: 'owner-1', reason: 'x' }); assert.deepEqual([h.authority.meta().halted, h.authority.stopping()], [1, false]);
});

test('a withdrawal on damaged tables that cannot halt says so', (t) => {
  const h = harness(t); h.open('repository-analyst');
  // The update of the halt breaks a rule that tells SQLite to skip it silently.
  edit(h, (db) => db.exec(`DROP TABLE audit; CREATE TABLE m2 (id INTEGER PRIMARY KEY, schema_version INTEGER, generation INTEGER, epoch INTEGER, halted INTEGER UNIQUE ON CONFLICT IGNORE, last_seen_ms INTEGER);
    INSERT INTO m2 SELECT * FROM meta; INSERT INTO m2 SELECT 2, schema_version, generation, epoch, 1, last_seen_ms FROM meta; DROP TABLE meta; ALTER TABLE m2 RENAME TO meta`));
  assert.throws(() => h.broker.revoke({ kind: 'actor', id: 'agent-a', by: 'owner-1', reason: 'left' }), { code: 'authority_unavailable' });
  assert.equal(h.broker.openSession({ actor: 'agent-a', role: 'repository-analyst', purpose: 'answer', task_id: 'task-1', ttl_ms: 60_000 }).code, 'authority_unavailable', 'nothing works on such tables');
});
