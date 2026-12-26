// Who gets the write lock next, and what happens to refusals during a stop.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, readdirSync, rmSync, utimesSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { Queue, RefusalLog } from '../../policy/capabilities/side-files.mjs';
import { harness } from './fixtures/broker-harness.mjs';

const MODULE = new URL('../../policy/capabilities/authority.mjs', import.meta.url).href;
const folder = (t) => { const d = mkdtempSync(join(tmpdir(), 'dsi-queue-')); t.after(() => rmSync(d, { recursive: true, force: true })); return join(d, 'waiting'); };
const events = (a, name) => a.all('SELECT body FROM audit ORDER BY seq').map((r) => JSON.parse(r.body)).filter((e) => e.event === name);

test('queue: an older waiter goes first, one that stopped responding does not hold anybody up', (t) => {
  const dir = folder(t); const q = new Queue(dir); mkdirSync(dir); const older = join(dir, '1-000000000000001-older'); writeFileSync(older, '');
  let tries = 0; const begin = performance.now();
  assert.equal(q.take(() => { tries += 1; return true; }, { ms: 5000 }), true);
  const waited = performance.now() - begin; assert.ok(waited > 300 && waited < 3000, `waited ${waited} ms`); assert.equal(tries, 1, 'did not even try before that');
  assert.deepEqual(readdirSync(dir), [], 'neither ticket is left');
  // A stop or a withdrawal does not wait behind ordinary work.
  writeFileSync(older, ''); const t0 = performance.now(); assert.equal(q.take(() => true, { ms: 5000, urgent: true }), true); assert.ok(performance.now() - t0 < 200);
  // A clock that jumps ahead or back while somebody waits must not block forever either.
  const later = new Date(Date.now() + 3_600_000); utimesSync(older, later, later); assert.equal(q.take(() => true, { ms: 300 }), false, 'gives up at the limit');
});

test('queue: without a usable folder the lock still decides, and the limit still holds', (t) => {
  const dir = folder(t); writeFileSync(dir, 'a file is in the way'); const q = new Queue(dir); let n = 0;
  assert.equal(q.take(() => { n += 1; return n === 3; }, { ms: 2000 }), true); assert.equal(q.take(() => false, { ms: 50 }), false);
});

test('queue: processes that write without a pause all get their turn', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() });
  const ps = Array.from({ length: 4 }, () => spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `import { openAuthority } from ${JSON.stringify(MODULE)}; const a = openAuthority(${JSON.stringify(h.dirs)}); process.once('message', () => { let n = 0; let longest = 0; for (const end = Date.now() + 1500; Date.now() < end;) { const t = performance.now(); a.tx((now) => a.audit({ at: now, event: 's', code: 'allowed' })); longest = Math.max(longest, performance.now() - t); n += 1; } a.close(); process.send({ n, longest }, () => process.disconnect()); }); process.send('ready');`], { stdio: ['ignore', 'ignore', 'inherit', 'ipc'] }));
  t.after(() => Promise.all(ps.map((p) => p.exitCode === null && new Promise((ok) => { p.once('close', ok); p.kill('SIGKILL'); }))));
  await Promise.all(ps.map((p) => new Promise((ok) => { p.once('message', ok); })));
  const done = ps.map((p) => new Promise((ok) => { p.once('message', ok); })); for (const p of ps) p.send('go');
  const out = await Promise.all(done); const n = out.map((o) => o.n);
  // Before there was a queue, one of four got a single turn in three seconds.
  assert.ok(Math.min(...n) > 5 && Math.min(...n) * 4 > Math.max(...n), JSON.stringify(out));
  assert.equal(h.authority.verifyAudit().ok, true);
});

test('stop: refusals meanwhile come into the audit afterwards, each once', (t) => {
  const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); h.broker.announceHalt();
  for (let i = 0; i < 3; i++) assert.deepEqual([h.broker.authorize(r).code, h.broker.authorize(r).audit_id], ['halted', null]);
  assert.deepEqual([h.authority.refusalsPending(), events(h.authority, 'stop.refusals').length], [true, 0]);
  h.broker.halt({ by: 'owner-1', reason: 'drill' }); assert.equal(h.authority.refusalsPending(), false);
  const [batch] = events(h.authority, 'stop.refusals'); assert.deepEqual([batch.entries, batch.unreadable, batch.only_counted], [6, 0, 0]);
  const late = h.authority.all('SELECT body FROM audit').map((x) => JSON.parse(x.body)).filter((e) => e.during_stop); assert.equal(late.length, 6);
  for (const e of late) assert.deepEqual([e.code, e.actor, typeof e.refused_at], ['halted', 'agent-a', 'number']);
  h.authority.recordRefusals(); assert.equal(events(h.authority, 'stop.refusals').length, 1); assert.equal(h.authority.verifyAudit().ok, true);
});

test('stop: a crash while refusals are taken over loses none and doubles none', (t) => {
  const h = harness(t); h.authority.announceStop(); for (let i = 0; i < 4; i++) h.authority.noteRefusal({ event: 'authorize', code: 'halted', n: i });
  const log = new RefusalLog(join(h.dirs.anchorDir, 'refused'));
  // Dies before the transaction, and then right after it but before the file is removed.
  assert.throws(() => log.take(() => { throw new Error('crash'); }), /crash/); assert.equal(h.authority.refusalsPending(), true);
  h.authority.close(); const a = openAuthority({ ...h.dirs, now: () => h.clock.t }); t.after(() => a.close());
  const text = readdirSync(h.dirs.anchorDir); assert.ok(text.includes('refused.taken'));
  a.noteRefusal({ event: 'authorize', code: 'halted', n: 4 });
  a.recordRefusals(); assert.deepEqual(events(a, 'stop.refusals').map((e) => e.entries), [4, 1]); assert.equal(a.refusalsPending(), false);
});

test('stop: the refusal log has a limit, and beyond it the refusals are counted', (t) => {
  const h = harness(t); h.authority.announceStop(); const long = 'x'.repeat(3000); for (let i = 0; i < 100; i++) h.authority.noteRefusal({ event: 'authorize', code: 'halted', long });
  writeFileSync(join(h.dirs.anchorDir, 'refused'), 'half a li', { flag: 'a' });
  h.broker.halt({ by: 'owner-1', reason: 'drill' }); const [b] = events(h.authority, 'stop.refusals');
  assert.equal(b.entries + b.only_counted, 100); assert.ok(b.only_counted > 0); assert.deepEqual([b.unreadable, b.only_counted_is_exact], [1, true]);
});
