// Stopping must not wait for a lock, and an interrupted write must not leave
// anything half done.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { test } from 'node:test';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { harness, TOOLS } from './fixtures/broker-harness.mjs';

const MODULE = new URL('../../policy/capabilities/authority.mjs', import.meta.url).href;
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
/** Another process with the same authority as `a`. Resolves once it has printed something. */
async function other(t, h, body) {
  const p = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `import { openAuthority } from ${JSON.stringify(MODULE)}; const a = openAuthority(${JSON.stringify(h.dirs)}); const say = (x) => process.stdout.write(x);\n${body}`], { stdio: ['ignore', 'pipe', 'inherit'] });
  // The files go away after the test, so the process has to be gone before that.
  const gone = new Promise((ok) => { p.once('close', ok); });
  p.end = () => { p.kill('SIGKILL'); return gone; };
  t.after(p.end);
  await new Promise((ok) => { p.stdout.once('data', ok); });
  return p;
}
const running = (h) => { const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); assert.equal(h.broker.redeem(grant.grant_id, r).code, 'allowed'); return { s, r, grant }; };

test('stop: everything is refused at once, also while another process holds the lock', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() }); const run = running(h);
  // Holds the write lock for longer than this test waits for a refusal.
  const holder = await other(t, h, "a.tx(() => { say('locked'); Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 2000); }); setInterval(() => {}, 1000);");
  const begin = performance.now(); h.broker.announceHalt();
  assert.deepEqual([h.broker.check(run.grant.grant_id, h.clock.t).code, h.broker.authorize(run.r).code], ['halted', 'halted']);
  const refused = performance.now() - begin;
  assert.ok(refused < 1000, `refused without waiting for the lock, took ${refused} ms`);
  h.broker.halt({ by: 'owner-1', reason: 'drill' });
  assert.ok(performance.now() - begin > 1000, 'the durable halt did have to wait');
  assert.deepEqual([h.authority.stopping(), h.authority.meta().halted], [false, 1]);
  await holder.end();
});

test('stop: a request that already waits for the lock is refused when it gets it', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() }); const run = running(h);
  // The stop is announced while the lock is held, after the request below has begun to wait.
  const holder = await other(t, h, "a.tx(() => { const nap = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms); say('locked'); nap(1500); a.announceStop(); nap(50); }); setInterval(() => {}, 1000);");
  assert.equal(h.authority.stopping(), false, 'the request starts before the stop');
  assert.equal(h.broker.authorize(run.r).code, 'halted');
  await holder.end();
});

test('stop: one that died halfway keeps everything refused until it is repeated', (t) => {
  const h = harness(t); const run = running(h); h.broker.announceHalt(); h.authority.close();
  const authority = openAuthority({ ...h.dirs, now: () => h.clock.t }); t.after(() => authority.close());
  const b = new Broker({ authority, principals: h.principals, tools: TOOLS });
  assert.equal(authority.meta().halted, 0, 'nothing durable happened yet');
  assert.equal(b.openSession({ actor: 'agent-a', role: 'repository-analyst', purpose: 'answer', task_id: 'task-2', ttl_ms: 1000 }).code, 'halted');
  assert.deepEqual([b.check(run.grant.grant_id, h.clock.t).code, b.redeem(run.grant.grant_id, run.r).code, h.resume('resume.early', b).code], ['halted', 'halted', 'halted']);
  // Withdrawing and accounting still work: they only take rights away or record the past.
  b.revoke({ kind: 'actor', id: 'agent-b', by: 'owner-1', reason: 'withdrawn' });
  assert.equal(b.settle(run.grant.grant_id, { calls: 1, bytes: 1, tokens: 0, wall_ms: 1 }).code, 'allowed');
  assert.equal(authority.stopping(), true, 'neither of them ends the stop');
  b.halt({ by: 'owner-1', reason: 'repeated' });
  assert.equal(b.check(run.grant.grant_id, h.clock.t).code, 'halted');
  assert.equal(h.resume('resume.later', b).code, 'allowed');
  assert.equal(b.check(run.grant.grant_id, h.clock.t).ok, false, 'a restart does not revive old work');
});

test('stop: a halt that cannot be recorded leaves everything refused, for every process', (t) => {
  const h = harness(t); const run = running(h); const second = openAuthority({ ...h.dirs, now: () => h.clock.t }); t.after(() => second.close());
  const b = new Broker({ authority: second, principals: h.principals, tools: TOOLS });
  assert.equal(b.check(run.grant.grant_id, h.clock.t).code, 'allowed');
  h.authority.close(); // stands for a database that cannot be written any more
  assert.throws(() => h.broker.halt({ by: 'owner-1', reason: 'drill' }));
  assert.deepEqual([b.check(run.grant.grant_id, h.clock.t).code, b.authorize(run.r).code], ['halted', 'halted']);
});

test('audit check: writers get in between its parts, and a change in any part is found', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() });
  h.authority.tx((at) => { for (let i = 0; i < 1300; i++) h.authority.audit({ at, event: 'synthetic', code: 'allowed' }); });
  // One entry on each side of a part border, one in the middle, the first and the last.
  for (const seq of [1, 500, 501, 750, 1000, 1001, 1300]) {
    for (const sql of [`UPDATE audit SET body = replace(body, 'allowed', 'denied') WHERE seq = ${seq}`, `DELETE FROM audit WHERE seq = ${seq}`]) {
      assert.throws(() => h.authority.tx(() => { h.authority.run(sql); assert.equal(h.authority.verifyAudit().ok, false, sql); throw new Error('undo'); }), /undo/);
    }
  }
  assert.deepEqual(h.authority.verifyAudit(), { ok: true, length: 1300, gaps: [] });
  const writer = await other(t, h, "setInterval(() => a.tx((at) => a.audit({ at, event: 'synthetic', code: 'allowed' })), 10); say('ready');");
  let between = 0;
  for (let i = 0; i < 60; i++) { const before = h.authority.floor().audit_seq; const v = h.authority.verifyAudit(); assert.equal(v.ok, true); if (v.length > before) between += 1; }
  assert.ok(between > 0, 'at least one check saw a write that came after its start');
  await writer.end();
});

// Each process has written once before it is killed: a slow machine or the ticket of the one before can delay its first write.
test('interrupted writes: a process killed at any moment leaves a whole state', { timeout: 60_000 }, async (t) => {
  const h = harness(t, { start: Date.now() }); let last = 0;
  for (let i = 0; i < 12; i++) {
    const p = await other(t, h, "for (let first = true; ; first = false) { a.tx((at) => { a.audit({ at, event: 'synthetic', code: 'allowed' }); a.bumpEpoch(); a.audit({ at, event: 'synthetic', code: 'allowed' }); }); if (first) say('ready'); }");
    const gone = new Promise((ok) => { p.once('close', ok); }); await sleep(20 + i * 7); p.kill('SIGKILL'); await gone;
    const a = openAuthority(h.dirs); const v = a.verifyAudit(); const m = a.meta(); const f = a.floor(); a.close();
    assert.equal(v.ok, true); assert.deepEqual([m.epoch, m.generation], [f.epoch, f.generation]);
    assert.equal(v.length % 2, 0, 'both entries of a transaction or none'); assert.ok(v.length > last, 'it did write'); last = v.length;
  }
});
