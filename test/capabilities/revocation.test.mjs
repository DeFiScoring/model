import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { copyFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { openAuthority, recoverAuthority } from '../../policy/capabilities/authority.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { harness, SHA, TOOLS, SUBMITTER } from './fixtures/broker-harness.mjs';

const start = (h) => { const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r); return { s, r, grant }; };

test('halt stops new calls, issued grants, running work and leases', (t) => {
  const h = harness(t); const run = start(h);
  const pending = h.broker.authorize(run.r);
  const w = h.open('python-ml-engineer', { actor: 'agent-b' });
  const { lease } = h.broker.acquireLease({ session: w.session, worktree_id: 'wt-1', base_sha: SHA, ttl_ms: 5000 });
  const events = []; h.broker.onRevoke(() => { throw new Error('a broken listener'); }); h.broker.onRevoke((e) => events.push(e.kind));
  h.broker.halt({ by: 'owner-1', reason: 'drill' });
  assert.deepEqual(events, ['halt']);
  assert.equal(h.broker.authorize(run.r).code, 'halted');
  assert.equal(h.broker.redeem(pending.grant.grant_id, run.r).code, 'halted');
  assert.equal(h.broker.check(run.grant.grant_id, h.clock.t).code, 'halted');
  assert.equal(h.broker.acceptOutput({ session: w.session, worktree_id: 'wt-1', fencing_token: lease.fencing_token }, () => assert.fail()).code, 'halted');
  // Usage of the stopped work can still be recorded.
  assert.equal(h.broker.settle(run.grant.grant_id, { calls: 1, bytes: 1, tokens: 0, wall_ms: 1 }).code, 'allowed');
});

test('resume needs a human signature for this halt, and nothing old comes back', (t) => {
  const h = harness(t); const run = start(h); const pr = h.open(SUBMITTER, { task_id: 't2' });
  const req = h.submitRequest(pr); const unused = h.approve(req);
  h.broker.halt({ by: 'x', reason: 'r' });
  assert.equal(h.broker.resume(null).code, 'approval_required');
  const early = h.broker.resumeBinding();
  assert.equal(h.resume().code, 'allowed');
  assert.equal(h.broker.authorize(run.r).code, 'session_revoked');
  assert.equal(h.broker.check(run.grant.grant_id, h.clock.t).code, 'grant_revoked');
  const pr2 = h.open(SUBMITTER, { task_id: 't2' });
  assert.equal(h.broker.authorize(h.withApproval(h.submitRequest(pr2), unused)).code, 'approval_stale_epoch');
  h.broker.halt({ by: 'x', reason: 'again' });
  assert.notEqual(h.broker.resumeBinding().subject.digest, early.subject.digest);
});

test('revoking an actor, tool or approval applies to the next call and to running work', (t) => {
  const h = harness(t); const run = start(h);
  h.broker.revoke({ kind: 'tool-digest', id: TOOLS['repo-reader'].digest, reason: 'compromised', by: 'owner-1' });
  assert.equal(h.broker.check(run.grant.grant_id, h.clock.t).code, 'tool_revoked');
  assert.equal(h.broker.authorize(run.r).code, 'tool_revoked');
  const pr = h.open(SUBMITTER, { task_id: 't2' }); const r = h.submitRequest(pr); const a = h.approve(r);
  h.broker.revoke({ kind: 'approval', id: a.decision.id, reason: 'withdrawn', by: 'owner-1' });
  assert.equal(h.broker.authorize(h.withApproval(r, a)).code, 'approval_revoked');
  h.broker.revoke({ kind: 'actor', id: 'agent-a', reason: 'x', by: 'owner-1' });
  assert.equal(h.broker.authorize(r).code, 'actor_revoked');
});

test('an old authority backup is refused, then recovered without old rights', (t) => {
  const h = harness(t); const file = join(h.dirs.dir, 'authority.sqlite'); const backup = join(h.root, 'backup.sqlite');
  const pr = h.open(SUBMITTER); const r = h.submitRequest(pr); const a = h.approve(r);
  const w = h.open('python-ml-engineer', { actor: 'agent-b' });
  const old = h.broker.acquireLease({ session: w.session, worktree_id: 'wt-1', base_sha: SHA, ttl_ms: 500_000 }).lease;
  copyFileSync(file, backup); // approval not yet used, lease active
  assert.equal(h.broker.authorize(h.withApproval(r, a)).code, 'allowed');
  h.broker.revoke({ kind: 'actor', id: 'agent-narrow', reason: 'x', by: 'o' });
  h.authority.close();
  copyFileSync(backup, file);
  const args = { ...h.dirs, now: () => h.clock.t };
  assert.throws(() => openAuthority(args), { code: 'authority_rolled_back' });
  const rec = recoverAuthority(args); t.after(() => rec.close());
  assert.ok(rec.lostAuditEntries > 0);
  const broker = new Broker({ authority: rec, principals: h.principals, tools: TOOLS });
  assert.equal(broker.authorize(h.withApproval(r, a)).code, 'halted');
  assert.equal(rec.isRevoked('actor', 'agent-narrow'), true, 'the revocation is newer than the backup');
  assert.equal(rec.get("SELECT COUNT(*) n FROM leases WHERE state = 'active'").n, 0);
  assert.ok(rec.meta().epoch > old.epoch);
  // After a human resumes, the old approval and session still do not work.
  assert.equal(h.resume('resume.one', broker).code, 'allowed');
  assert.equal(broker.authorize(h.withApproval(r, a)).code, 'session_revoked');
  const again = broker.openSession({ actor: 'agent-a', role: SUBMITTER, purpose: 'submit', task_id: 'task-1', ttl_ms: 60_000 });
  assert.equal(broker.authorize({ ...h.withApproval(r, a), session: again.session }).code, 'approval_stale_epoch');
  const v = rec.verifyAudit();
  assert.equal(v.ok, true); assert.equal(v.gaps.length, 1);
});

test('missing, swapped, damaged or shared state is refused', (t) => {
  const h = harness(t); const file = join(h.dirs.dir, 'authority.sqlite'); const anchor = join(h.dirs.anchorDir, 'anchor.sqlite');
  const args = { ...h.dirs, now: () => h.clock.t };
  copyFileSync(anchor, join(h.root, 'old-anchor')); h.open('repository-analyst'); h.authority.close();
  copyFileSync(anchor, join(h.root, 'anchor-copy')); copyFileSync(join(h.root, 'old-anchor'), anchor);
  assert.throws(() => openAuthority(args), { code: 'anchor_rolled_back' });
  assert.throws(() => recoverAuthority(args), { code: 'anchor_rolled_back' });
  rmSync(anchor);
  assert.throws(() => openAuthority(args), { code: 'anchor_missing' });
  assert.throws(() => recoverAuthority(args), { code: 'anchor_missing' });
  copyFileSync(join(h.root, 'anchor-copy'), anchor); copyFileSync(file, join(h.root, 'good'));
  writeFileSync(file, 'not a database');
  assert.throws(() => openAuthority(args), { code: 'authority_corrupt' });
  copyFileSync(join(h.root, 'good'), file);
  const db = new DatabaseSync(file); db.exec('UPDATE meta SET schema_version = 2'); db.close();
  assert.throws(() => openAuthority(args), { code: 'authority_schema' });
});

test('audit: edits, deletions and truncation are detected; no path or secret is stored', (t) => {
  const h = harness(t); const s = h.open('repository-analyst');
  h.broker.authorize(h.request('repository-analyst', s, { paths: ['product-snapshot/very/private/name.js'] }));
  h.broker.authorize(h.request('repository-analyst', s, { operation: 'ghp_canaryvalue', actor: { id: 'ghp-canaryvalue', role: 'repository-analyst', kind: 'model' } }));
  const text = JSON.stringify(h.authority.all('SELECT body FROM audit'));
  for (const s2 of ['very/private', 'ghp-canary', 'ghp_canary', s.session]) assert.ok(!text.includes(s2), s2);
  assert.equal(h.authority.verifyAudit().ok, true);
  const tryEdit = (sql) => { try { h.authority.tx(() => { h.authority.run(sql); assert.equal(h.authority.verifyAudit().ok, false, sql); throw new Error('undo'); }); } catch (e) { if (e.message !== 'undo') throw e; } };
  tryEdit("UPDATE audit SET body = replace(body, 'allowed', 'denied') WHERE seq = 1");
  tryEdit('DELETE FROM audit WHERE seq = 2');
  tryEdit('DELETE FROM audit WHERE seq = (SELECT MAX(seq) FROM audit)');
  assert.equal(h.authority.verifyAudit().ok, true);
});

test('separate processes: one lease winner, and a halt reaches the other process', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() });
  const sessions = ['agent-a', 'agent-b'].map((actor) => h.open('python-ml-engineer', { actor }));
  const run = start(h); // agent-a also holds a running grant
  h.authority.close();
  const url = (p) => new URL(`../../policy/capabilities/${p}`, import.meta.url).href;
  const child = (body) => new Promise((resolve, reject) => {
    const p = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `
      import { openAuthority } from ${JSON.stringify(url('authority.mjs'))}; import { Broker } from ${JSON.stringify(url('broker.mjs'))};
      const broker = new Broker({ authority: openAuthority(${JSON.stringify(h.dirs)}), principals: ${JSON.stringify(h.principals)}, tools: ${JSON.stringify(TOOLS)} });
      ${body}`]);
    let out = ''; let err = ''; p.stdout.on('data', (d) => { out += d; }); p.stderr.on('data', (d) => { err += d; });
    p.on('close', (c) => (c === 0 ? resolve(out.trim()) : reject(new Error(err))));
  });
  const race = await Promise.all(Array.from({ length: 6 }, (_, i) => child(`console.log(broker.acquireLease({ session: '${sessions[i % 2].session}', worktree_id: 'wt-race', base_sha: '${SHA}', ttl_ms: 60000 }).code)`)));
  assert.deepEqual(race.sort(), ['allowed', ...Array(5).fill('lease_not_current')]);
  const watcher = child(`const t = setInterval(() => { const c = broker.check('${run.grant.grant_id}'); if (!c.ok) { clearInterval(t); console.log(c.code); } }, 20);`);
  await new Promise((r) => { setTimeout(r, 300); });
  await child("broker.halt({ by: 'owner-1', reason: 'drill' });");
  assert.equal(await watcher, 'halted');
});

test('writes by another process never look like a revoked grant, a rollback or a broken audit', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() }); const run = start(h);
  const url = (p) => new URL(`../../policy/capabilities/${p}`, import.meta.url).href;
  const writer = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `
    import { openAuthority } from ${JSON.stringify(url('authority.mjs'))};
    const a = openAuthority(${JSON.stringify(h.dirs)}); console.log('ready');
    setInterval(() => a.tx((now) => a.audit({ at: now, event: 'synthetic', code: 'allowed' })), 3);`], { stdio: ['ignore', 'pipe', 'inherit'] });
  t.after(() => writer.kill('SIGKILL'));
  assert.throws(() => h.authority.read(() => h.authority.run('UPDATE meta SET halted = 0')), { code: 'write_outside_transaction' });
  await new Promise((r) => { writer.stdout.once('data', r); });
  const before = h.authority.meta().generation; const seen = { check: {}, audit: {}, open: {} }; const count = (k, v) => { seen[k][v] = (seen[k][v] ?? 0) + 1; };
  for (let i = 0, end = Date.now() + 3000; Date.now() < end; i++) {
    count('check', h.broker.check(run.grant.grant_id).code);
    if (i % 10 === 0) count('audit', h.authority.verifyAudit().ok);
    if (i % 10 === 0) { try { openAuthority(h.dirs).close(); count('open', 'ok'); } catch (e) { count('open', e.code); } }
  }
  assert.ok(h.authority.meta().generation > before + 10, 'the other process did write');
  assert.deepEqual(Object.values(seen).map((s) => Object.keys(s)), [['allowed'], ['true'], ['ok']], JSON.stringify(seen));
  const gone = new Promise((r) => { writer.once('close', r); }); writer.kill('SIGKILL'); await gone;
});
