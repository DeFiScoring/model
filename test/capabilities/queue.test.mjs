// Who gets the write lock next, and what happens to refusals during a stop.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import { execFileSync, spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, symlinkSync, utimesSync, writeFileSync } from 'node:fs';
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
  const dir = folder(t); const q = new Queue(dir); mkdirSync(dir); const older = join(dir, '1-000000000000001-00000000000000000001-0000000a'); writeFileSync(older, '');
  let tries = 0; const begin = performance.now();
  assert.equal(q.take(() => { tries += 1; return true; }, { ms: 5000 }), true);
  const waited = performance.now() - begin; assert.ok(waited > 300 && waited < 3000, `waited ${waited} ms`); assert.equal(tries, 1, 'did not even try before that');
  assert.deepEqual(readdirSync(dir), [], 'neither ticket is left');
  // A stop or a withdrawal does not wait behind ordinary work.
  writeFileSync(older, ''); const t0 = performance.now(); assert.equal(q.take(() => true, { ms: 5000, urgent: true }), true); assert.ok(performance.now() - t0 < 200);
  rmSync(older); // The clock was ahead when its owner died. Such a ticket holds up nobody.
  const later = new Date(Date.now() + 3_600_000); const planted = join(dir, '0-000000000000001-00000000000000000001-0000000b'); writeFileSync(planted, ''); utimesSync(planted, later, later);
  const t1 = performance.now(); assert.equal(q.take(() => true, { ms: 5000 }), true); assert.ok(performance.now() - t1 < 200); assert.deepEqual(readdirSync(dir), []);
});

test('queue: a ticket that somebody keeps fresh delays a withdrawal by a second, and everybody else by four', async (t) => {
  const dir = folder(t); mkdirSync(dir); const forged = join(dir, '0-000000000000001-00000000000000000001-0000000c'); writeFileSync(forged, '');
  const p = spawn(process.execPath, ['-e', `const fs = require('fs'); setInterval(() => fs.writeFileSync(${JSON.stringify(forged)}, ''), 20); process.stdout.write('x')`], { stdio: ['ignore', 'pipe', 'ignore'] });
  t.after(() => new Promise((ok) => { p.once('close', ok); p.kill('SIGKILL'); })); await new Promise((ok) => { p.stdout.once('data', ok); });
  const time = (urgent) => { const at = performance.now(); assert.equal(new Queue(dir).take(() => true, { ms: 10_000, urgent }), true); return performance.now() - at; };
  const [first, other] = [time(true), time(false)]; assert.ok(first > 900 && first < 2500, `${first}`); assert.ok(other > 3900 && other < 6000, `${other}`);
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
  const text = readdirSync(h.dirs.anchorDir); assert.ok(text.some((n) => n.startsWith('refused.taken-')));
  a.noteRefusal({ event: 'authorize', code: 'halted', n: 4 });
  a.recordRefusals(); assert.deepEqual(events(a, 'stop.refusals').map((e) => e.entries).sort(), [1, 4]); assert.equal(a.refusalsPending(), false);
});

test('side files: a link leads nowhere, and foreign files stay', (t) => {
  const h = harness(t); const dir = h.dirs.anchorDir; const other = join(h.root, 'other'); mkdirSync(other); const old = new Date(Date.now() - 3_600_000);
  for (const n of ['.env', '00.txt']) { writeFileSync(join(other, n), 'keep'); utimesSync(join(other, n), old, old); }
  rmSync(join(dir, 'waiting'), { recursive: true, force: true }); symlinkSync(other, join(dir, 'waiting')); symlinkSync(join(other, '.env'), join(dir, 'refused'));
  const q = new Queue(join(dir, 'waiting')); let n = 0; assert.equal(q.take(() => { n += 1; return n > 5; }, { ms: 2000 }), true);
  h.broker.announceHalt(); h.authority.noteRefusal({ event: 'authorize', code: 'halted' }); h.broker.halt({ by: 'owner-1', reason: 'drill' });
  assert.deepEqual([h.authority.meta().halted, readdirSync(other).sort(), readFileSync(join(other, '.env'), 'utf8')], [1, ['.env', '00.txt'], 'keep']);
  // In the real folder, too, only tickets are removed.
  const real = join(h.root, 'real'); mkdirSync(real); writeFileSync(join(real, '00.txt'), ''); utimesSync(join(real, '00.txt'), old, old); n = 0; new Queue(real).take(() => { n += 1; return n > 3; }, { ms: 2000 }); assert.deepEqual(readdirSync(real), ['00.txt']);
});

test('stop: a forged line cannot pose as an entry of the audit itself', (t) => {
  const h = harness(t); h.authority.announceStop(); writeFileSync(join(h.dirs.anchorDir, 'refused'), ['audit.broken', 'recovered', 'stop.refusals'].map((event) => `${JSON.stringify({ at: 1, event, lost_audit_entries: 5, until: 'x' })}\n`).join(''));
  h.broker.halt({ by: 'owner-1', reason: 'drill' }); assert.equal(h.authority.verifyAudit().ok, true); assert.deepEqual([events(h.authority, 'audit.broken').length, events(h.authority, 'recovered').length, events(h.authority, 'stop.refused').length], [0, 0, 3]); assert.equal(h.resume().code, 'allowed');
});

test('stop: one line that the audit cannot hold is counted, and the genuine ones beside it are recorded', (t) => {
  for (const bad of [`{"at":1,"event":"x","n":1e${400}}`, `{"at":1,"event":"x","n":${'['.repeat(20_000)}${']'.repeat(20_000)}}`, `{"at":1,"event":"x","n":${'{"a":'.repeat(9)}1${'}'.repeat(9)}}`]) {
    const h = harness(t); h.authority.announceStop(); h.authority.noteRefusal({ event: 'authorize', code: 'halted', n: 1 }); writeFileSync(join(h.dirs.anchorDir, 'refused'), `${bad}\n`, { flag: 'a' }); h.authority.noteRefusal({ event: 'authorize', code: 'halted', n: 2 });
    h.broker.halt({ by: 'owner-1', reason: 'drill' }); assert.deepEqual(events(h.authority, 'stop.refused').map((e) => e.n), [1, 2]);
    assert.deepEqual([events(h.authority, 'stop.refusals')[0].unreadable, h.authority.refusalsPending(), h.authority.verifyAudit().ok], [1, false, true]);
  }
});

test('stop: a link that takes the place of the log after the check is not followed', (t) => {
  const h = harness(t); h.authority.announceStop(); h.authority.noteRefusal({ event: 'authorize', code: 'halted' });
  const other = join(h.root, 'other.json'); writeFileSync(other, '{"at":1,"event":"private"}\n'); const real = fs.lstatSync; let swapped = 0;
  t.after(() => { fs.lstatSync = real; syncBuiltinESMExports(); });
  // Whoever looks at the path gets the true answer, and the file changes right after it.
  fs.lstatSync = (file, ...a) => { const out = real(file, ...a); if (String(file).includes('refused.taken-') && out.isFile()) { symlinkSync(other, `${file}.x`); renameSync(`${file}.x`, file); swapped += 1; } return out; };
  syncBuiltinESMExports(); h.broker.halt({ by: 'owner-1', reason: 'drill' }); fs.lstatSync = real; syncBuiltinESMExports();
  assert.equal(swapped, 1); assert.equal(h.authority.meta().halted, 1); assert.equal(h.authority.all('SELECT body FROM audit').some((x) => x.body.includes('private')), false); assert.equal(readFileSync(other, 'utf8'), '{"at":1,"event":"private"}\n');
});

test('stop: odd lines in the refusal log are counted and never keep the rest out', (t) => {
  const h = harness(t); h.authority.announceStop(); writeFileSync(join(h.dirs.anchorDir, 'refused'), 'null\n5\n[]\n{}\n{"at":"x","event":"a"}\n{"at":1e99,"event":"a"}\n');
  h.authority.noteRefusal({ event: 'authorize', code: 'halted' }); h.broker.halt({ by: 'owner-1', reason: 'drill' });
  const [b] = events(h.authority, 'stop.refusals'); assert.deepEqual([b.entries, b.unreadable, h.authority.refusalsPending()], [1, 6, false]);
});

test('stop: a line that arrives while the log is taken over is recorded once, also when the first taker died', (t) => {
  for (const dies of [false, true]) {
    const h = harness(t); h.authority.announceStop(); h.authority.noteRefusal({ event: 'authorize', code: 'halted', n: 1 }); const dir = h.dirs.anchorDir; let first = true;
    const tx = h.authority.tx.bind(h.authority);
    // A writer that opened the file earlier writes right after the first batch is durable.
    h.authority.tx = (...a) => { const out = tx(...a); if (first) { first = false; writeFileSync(join(dir, readdirSync(dir).find((n) => n.startsWith('refused.taken-'))), '{"at":2,"event":"authorize","code":"halted","n":2}\n', { flag: 'a' }); if (dies) throw new Error('crash'); } return out; };
    if (dies) assert.throws(() => h.authority.recordRefusals(), /crash/); else h.authority.recordRefusals();
    h.authority.recordRefusals(); const n = h.authority.all('SELECT body FROM audit').map((x) => JSON.parse(x.body)).filter((e) => e.during_stop).map((e) => e.n); assert.deepEqual(n, [1, 2]); assert.equal(h.authority.refusalsPending(), false);
  }
});

test('stop: refusals that were only counted survive a crash, and an odd file keeps nothing else out', (t) => {
  const h = harness(t); h.authority.announceStop(); const dir = h.dirs.anchorDir; writeFileSync(join(dir, 'refused.more'), '.......'); assert.equal(h.authority.refusalsPending(), true);
  mkdirSync(join(dir, 'refused.taken-000')); h.authority.noteRefusal({ event: 'authorize', code: 'halted' }); h.broker.halt({ by: 'owner-1', reason: 'drill' });
  const all = events(h.authority, 'stop.refusals'); assert.deepEqual([all.reduce((a, e) => a + e.entries, 0), all.reduce((a, e) => a + e.only_counted, 0)], [1, 7]);
  assert.equal(h.authority.refusalsPending(), true, 'the odd one stays visible'); h.authority.stopping(); assert.equal(h.authority.meta().halted, 1);
});

test('stop: several processes take the same refusals over, and each is recorded once', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() }); const N = 300;
  const code = (body) => `import { openAuthority } from ${JSON.stringify(MODULE)}; const a = openAuthority(${JSON.stringify(h.dirs)}); ${body} a.close();`;
  const run = (body) => new Promise((ok) => { spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', code(body)], { stdio: ['ignore', 'ignore', 'inherit'] }).once('close', ok); });
  const exits = await Promise.all([...[0, 1].map((w) => run(`for (let i = 0; i < ${N}; i++) a.noteRefusal({ event: 'authorize', code: 'halted', n: ${w} * ${N} + i });`)), ...[0, 1, 2].map(() => run('for (let i = 0; i < 60; i++) { a.recordRefusals(); await new Promise((r) => setTimeout(r, 5)); }'))]);
  assert.deepEqual(exits, [0, 0, 0, 0, 0]); h.authority.recordRefusals();
  const n = h.authority.all('SELECT body FROM audit').map((x) => JSON.parse(x.body)).filter((e) => e.during_stop).map((e) => e.n).sort((a, b) => a - b);
  assert.deepEqual(n, Array.from({ length: 2 * N }, (_, i) => i)); assert.equal(h.authority.verifyAudit().ok, true);
});

test('stop: the refusal log has a limit, and beyond it the refusals are counted', (t) => {
  const h = harness(t); h.authority.announceStop(); const long = 'x'.repeat(3000); for (let i = 0; i < 100; i++) h.authority.noteRefusal({ event: 'authorize', code: 'halted', long });
  writeFileSync(join(h.dirs.anchorDir, 'refused'), 'half a li', { flag: 'a' });
  h.broker.halt({ by: 'owner-1', reason: 'drill' }); const all = events(h.authority, 'stop.refusals'); const sum = (k) => all.reduce((n, e) => n + e[k], 0);
  assert.equal(sum('entries') + sum('only_counted'), 100); assert.ok(sum('only_counted') > 0); assert.deepEqual([sum('unreadable'), all.every((e) => e.only_counted_is_exact)], [1, true]);
});

test('stop: a refusal with its own reason is recorded too', (t) => {
  const h = harness(t); h.broker.announceHalt(); const [a, b] = [h.broker.settle('0'.repeat(64), { calls: 1, bytes: 1, tokens: 0, wall_ms: 1 }), h.broker.settle('x', {})];
  assert.deepEqual([a.code, b.code, h.authority.refusalsPending()], ['grant_unknown', 'request_malformed', true]);
  h.broker.halt({ by: 'owner-1', reason: 'drill' }); assert.deepEqual(events(h.authority, 'stop.refused').map((e) => [e.refused_event, e.code]), [['settle', 'grant_unknown'], ['settle', 'request_malformed']]);
});

test('stop: a pipe in place of the log makes nobody wait', { timeout: 30_000 }, async (t) => {
  for (const name of ['refused', 'refused.more']) {
    const h = harness(t); execFileSync('mkfifo', [join(h.dirs.anchorDir, name)]); if (name.endsWith('more')) writeFileSync(join(h.dirs.anchorDir, 'refused'), ' '.repeat(262_144));
    const p = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `import { openAuthority } from ${JSON.stringify(MODULE)}; const a = openAuthority(${JSON.stringify(h.dirs)}); a.announceStop(); a.noteRefusal({ event: 'authorize', code: 'halted' }); try { a.recordRefusals(); } catch {} a.close();`], { stdio: 'ignore' });
    const late = setTimeout(() => p.kill('SIGKILL'), 10_000); const code = await new Promise((ok) => { p.once('close', ok); }); clearTimeout(late); assert.equal(code, 0, name);
    h.broker.halt({ by: 'owner-1', reason: 'drill' }); assert.equal(h.authority.meta().halted, 1);
  }
});

test('stop: a planted log is read up to a limit, and the audit says that there was more', (t) => {
  const h = harness(t); h.authority.announceStop(); writeFileSync(join(h.dirs.anchorDir, 'refused'), '{"at":1,"event":"x"}\n'.repeat(100_000)); h.broker.halt({ by: 'owner-1', reason: 'drill' });
  const [b] = events(h.authority, 'stop.refusals'); assert.ok(b.entries > 0 && b.entries < 26_000, String(b.entries)); assert.deepEqual([b.only_counted_is_exact, b.unreadable > 0, h.authority.refusalsPending()], [false, true, false]);
});

test('stop: a refusal keeps its details also when the clock gives no number', (t) => {
  const h = harness(t); h.authority.announceStop(); const at = h.clock.t; h.clock.t = NaN; h.authority.noteRefusal({ event: 'authorize', code: 'halted' }); h.clock.t = at;
  h.broker.halt({ by: 'owner-1', reason: 'drill' }); assert.deepEqual(events(h.authority, 'stop.refused').map((e) => [e.refused_event, e.refused_at]), [['authorize', 0]]);
});

test('stop: a write that ends early does not cut a refusal', (t) => {
  const h = harness(t); h.authority.announceStop(); const real = fs.writeSync; t.after(() => { fs.writeSync = real; syncBuiltinESMExports(); });
  fs.writeSync = (fd, text) => real(fd, String(text).slice(0, 5)); syncBuiltinESMExports(); h.authority.noteRefusal({ event: 'authorize', code: 'halted' }); fs.writeSync = real; syncBuiltinESMExports();
  assert.match(readFileSync(join(h.dirs.anchorDir, 'refused'), 'utf8'), /^\{.*\}\n$/);
});
