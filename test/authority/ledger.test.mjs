import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { operationKey } from '../../src/authority/decision.mjs';
import { Ledger } from '../../src/authority/ledger.mjs';
import { contend } from './fixtures/contention.mjs';
import { context, D, keyEntry, identity, request, target, world } from './fixtures/kit.mjs';

const RUN = 60_000;
const status = async (p) => { const r = await p; return r.code ? `${r.status}:${r.code}` : r.status; };

test('100 simultaneous duplicates have exactly one recorded effect', async (t) => {
  const w = world(t); const r = await contend(w, { workers: 100 });
  t.diagnostic(JSON.stringify(r));
  assert.equal(r.effects, 1);
  assert.equal(r.counts.done, 1);
  assert.equal(Object.values(r.counts).reduce((a, b) => a + b), 100);
  assert.deepEqual(Object.keys(r.counts).filter((s) => !['done', 'already_done', 'in_progress'].includes(s)), [], 'every other delivery learns the state');
  assert.deepEqual(w.ledger.report().counts, { started: 0, done: 1, not_done: 0, unknown: 0 });
  assert.equal(w.ledger.verifyAudit().ok, true);
});

test('one decision, one effect; a second approval does not repeat it', async (t) => {
  const w = world(t); const r = request(); const e = w.approve(r); const x = target();
  const first = await w.ledger.run(e, r, x);
  assert.deepEqual([first.status, first.assurance, first.scope, first.qualified], ['done', 'human-approval', 'simulated', false]);
  assert.equal((await w.ledger.run(e, r, x)).status, 'already_done');
  assert.equal((await w.ledger.run(w.approve(r, { by: 'owner-2' }), r, x)).status, 'already_done');
  assert.equal(x.effects.length, 1);
  assert.deepEqual(w.ledger.outcome(r).status, 'done');
  // The same decision ID on other work, although it was signed.
  const other = request({ input_digest: D('other') }); const id = JSON.parse(Buffer.from(e.payload, 'base64')).decision.id;
  assert.equal(await status(w.ledger.run(w.approve(other, { d: { id } }), other, x)), 'refused:decision_used');
  assert.equal(x.effects.length, 1);
});

test('changed input, expiry and withdrawn reviewers stop it before the effect', async (t) => {
  const w = world(t); const r = request(); const x = target(); const e = w.approve(r);
  assert.equal(await status(w.ledger.run(e, request({ input_digest: D('changed') }), x)), 'refused:input_changed');
  assert.equal(await status(w.ledger.run(e, request({ revision: 'b'.repeat(40) }), x)), 'refused:revision_changed');
  w.clock.t += 600_000;
  assert.equal(await status(w.ledger.run(e, r, x)), 'refused:decision_expired');
  // Turning the clock back does not bring it back. A small step is tolerated, but time stands still.
  w.clock.t -= 1000;
  assert.equal(await status(w.ledger.run(e, r, x)), 'refused:decision_expired');
  w.clock.t -= 10_000;
  assert.equal(await status(w.ledger.run(e, r, x)), 'refused:clock_invalid');
  w.clock.t += 60_000;
  const e2 = w.approve(r); w.broker().revoke({ kind: 'approval', id: JSON.parse(Buffer.from(e2.payload, 'base64')).decision.id, reason: 'mistake', by: 'owner-1' });
  assert.equal(await status(w.ledger.run(e2, r, x)), 'refused:decision_revoked');
  const e3 = w.approve(r); w.broker().revoke({ kind: 'actor', id: 'owner-1', reason: 'left', by: 'operator' });
  assert.equal(await status(w.ledger.run(e3, r, x)), 'refused:reviewer_withdrawn');
  const e4 = w.approve(r, { by: 'owner-2' }); w.broker().revoke({ kind: 'actor', id: 'host-1', reason: 'compromised', by: 'operator' });
  assert.equal(await status(w.ledger.run(e4, r, x)), 'refused:actor_withdrawn');
  assert.equal(x.effects.length, 0);
});

test('a writer that the broker knows cannot approve, whatever the caller declares', async (t) => {
  const w = world(t); const r = request({ task_id: 'task.duty' }); const x = target();
  w.authority.tx(() => w.authority.run("INSERT INTO duties VALUES ('task.duty', 'writer-human', 'write')"));
  assert.equal(await status(w.ledger.run(w.approve(r, { by: 'owner-2' }), r, x)), 'refused:reviewer_is_author');
  assert.equal(await status(w.ledger.run(w.approve(r, { by: 'owner-1' }), r, x)), 'done');
});

test('revocation and halt during execution', async (t) => {
  for (const [name, stop, code] of [
    ['reviewer', (w) => w.broker().revoke({ kind: 'actor', id: 'owner-1', reason: 'x', by: 'op' }), 'reviewer_withdrawn'],
    ['key', (w) => w.broker().revoke({ kind: 'signing-key', id: 'key-people', reason: 'x', by: 'op' }), 'key_withdrawn'],
    ['executor', (w) => w.broker().revoke({ kind: 'actor', id: 'host-1', reason: 'x', by: 'op' }), 'actor_withdrawn'],
    ['halt', (w) => w.broker().halt({ by: 'op', reason: 'x' }), 'halted'],
    ['deadline', (w) => { w.clock.t += RUN; }, 'operation_deadline'],
  ]) {
    const w = world(t); const r = request(); const effects = [];
    // The operation asks once more right before the point of no return.
    const out = await w.ledger.run(w.approve(r), r, { scope: 'simulated', perform: ({ check }) => { stop(w); const why = check(); if (why) throw new Error(why); effects.push(1); }, probe: () => (effects.length ? 'done' : 'not_done') });
    assert.deepEqual([out.status, effects.length], ['not_done', 0], name);
    // Stopped too late: the record still tells the truth, also after a halt.
    const w2 = world(t); const late = await w2.ledger.run(w2.approve(r), r, { scope: 'simulated', perform: () => { stop(w2); return 1; } });
    assert.equal(late.status, 'done', name);
    const b = world(t); const { ticket } = b.ledger.begin(b.approve(r), r); stop(b);
    assert.equal(b.ledger.check(ticket), code);
  }
});

test('ambiguous completion stays unknown until somebody finds out', async (t) => {
  const w = world(t); const r = request(); const lost = target({ fail: 'after' }); delete lost.probe;
  const out = await w.ledger.run(w.approve(r), r, lost);
  assert.deepEqual([out.status, out.code, lost.effects.length], ['unknown', 'effect_failed', 1]);
  assert.equal((await w.ledger.run(w.approve(r), r, lost)).status, 'unknown', 'a new approval does not run it again');
  assert.equal((await w.ledger.reconcile(out.op_key, () => { throw new Error('down'); }, { by: 'op' })).code, 'outcome_still_unknown');
  assert.equal((await w.ledger.reconcile(out.op_key, () => 'done', { by: 'op' })).status, 'done');
  assert.equal((await w.ledger.run(w.approve(r), r, lost)).status, 'already_done');
  assert.equal(lost.effects.length, 1);
});

test('a known failure needs a new decision, not the old one', async (t) => {
  const w = world(t); const r = request(); const e = w.approve(r); const x = target({ fail: 'before' });
  assert.equal((await w.ledger.run(e, r, x)).status, 'not_done');
  const y = target();
  assert.equal(await status(w.ledger.run(e, r, y)), 'refused:decision_used');
  assert.equal((await w.ledger.run(w.approve(r), r, y)).status, 'done');
  assert.deepEqual([x.effects.length, y.effects.length, w.ledger.outcome(r).attempt], [0, 1, 2]);
});

test('a person states the outcome of an operation that cannot be probed', async (t) => {
  const w = world(t); const r = request(); const lost = target({ fail: 'after' }); delete lost.probe;
  const { op_key } = await w.ledger.run(w.approve(r), r, lost);
  const sign = (state, o) => w.approve(w.ledger.resolution(op_key, state, context()), o);
  assert.equal(w.ledger.resolve(op_key, 'done', sign('not_done'), context()).code, 'input_changed');
  assert.equal(w.ledger.resolve(op_key, 'done', null, context()).code, 'decision_required');
  assert.equal(w.ledger.resolve(op_key, 'done', sign('done'), context()).status, 'done');
  assert.equal(w.ledger.resolve(op_key, 'not_done', sign('not_done'), context()).code, 'operation_not_open');
  assert.deepEqual(w.ledger.report().open, []);
  // Whoever ran it does not certify how it ended.
  const own = request({ input_digest: D('own'), actor: 'owner-2' }); const ran = await w.ledger.run(w.approve(own), own, lost); const says = w.ledger.resolution(ran.op_key, 'done', context());
  assert.equal(w.ledger.resolve(ran.op_key, 'done', w.approve(says, { by: 'owner-2' }), context()).code, 'reviewer_is_author');
  assert.equal(w.ledger.resolve(ran.op_key, 'done', w.approve(says), context()).status, 'done');
  // While the executor may still act, nobody can say that it did not.
  const r2 = request({ input_digest: D('two') }); w.ledger.begin(w.approve(r2), r2); const k2 = operationKey(r2);
  assert.equal(w.ledger.resolve(k2, 'not_done', w.approve(w.ledger.resolution(k2, 'not_done', context())), context()).code, 'operation_still_running');
  assert.equal((await w.ledger.reconcile(k2, () => 'not_done', { by: 'op' })).status, 'in_progress');
  w.clock.t += RUN;
  assert.equal((await w.ledger.reconcile(k2, () => 'not_done', { by: 'op' })).status, 'not_done');
});

test('a late success after "not done" is recorded as a conflict', (t) => {
  const w = world(t); const r = request(); const { ticket } = w.ledger.begin(w.approve(r), r);
  w.ledger.finish(ticket, 'not_done');
  assert.equal(w.ledger.finish(ticket, 'done', { result: 1 }), 'done');
  const rep = w.ledger.report();
  assert.deepEqual([rep.open.length, rep.open[0].state, rep.open[0].next], [1, 'conflict', 'incident']);
  assert.throws(() => w.ledger.finish({ ...ticket, token: '0'.repeat(64) }, 'done'), { code: 'operation_unknown' });
});

test('the outcome cannot be written: the caller sees unknown and nothing repeats', async (t) => {
  const w = world(t); const r = request(); const e = w.approve(r); const x = target();
  const perform = async (c) => { const out = await x.perform(c); w.authority.close(); return out; };
  const out = await w.ledger.run(e, r, { ...x, perform });
  assert.deepEqual([out.status, out.code], ['unknown', 'outcome_not_recorded']);
  const authority = openAuthority({ ...w.dirs, now: w.now }); t.after(() => authority.close()); const again = new Ledger({ authority, policy: w.policy });
  assert.equal((await again.run(e, r, x)).status, 'in_progress');
  assert.equal((await again.reconcile(out.op_key, x.probe, { by: 'op' })).status, 'done');
  assert.equal(x.effects.length, 1);
});

test('a killed process: the next one never repeats the effect', async (t) => {
  for (const [moment, effects, found] of [['in-transaction', 0, null], ['begun', 0, 'not_done'], ['before-effect', 0, 'not_done'], ['after-effect', 1, 'done'], ['performed', 1, 'done']]) {
    const w = world(t); const r = request(); const envelope = w.approve(r); const file = join(w.root, 'job.json'); const log = join(w.root, 'effects.log');
    writeFileSync(file, JSON.stringify({ dirs: w.dirs, now: w.clock.t, policy: w.policy, envelope, request: r, log })); w.authority.close();
    const child = spawnSync(process.execPath, ['--no-warnings', fileURLToPath(new URL('./fixtures/crash.mjs', import.meta.url)), file, moment], { encoding: 'utf8' });
    assert.equal(child.signal, 'SIGKILL', `${moment}: ${child.stderr}`);
    const count = () => (existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n').length : 0);
    assert.equal(count(), effects, moment);
    // Opening it recovers the interrupted journal of both files.
    const authority = openAuthority({ ...w.dirs, now: w.now }); const ledger = new Ledger({ authority, policy: w.policy }); const x = target();
    if (found === null) {
      assert.equal(authority.meta().epoch, 1, 'the half transaction is gone');
      assert.equal((await ledger.run(envelope, r, x)).status, 'done');
    } else {
      assert.equal((await ledger.run(envelope, r, x)).status, 'in_progress', moment);
      assert.equal(ledger.report().open[0].next, 'wait');
      w.clock.t += RUN;
      assert.equal((await ledger.reconcile(operationKey(r), () => (count() ? 'done' : 'not_done'), { by: 'op' })).status, found, moment);
      assert.equal(x.effects.length, 0);
    }
    assert.equal(ledger.verifyAudit().ok, true, moment); authority.close();
  }
});

test('a changed trust policy: signed, in order, and old decisions end', async (t) => {
  const w = world(t); const r = request(); const old = w.approve(r); const x = target(); const fresh = identity();
  const next = structuredClone(w.policy); next.epoch = 2; next.principals['owner-2'].status = 'withdrawn'; next.issuers['issuer-people'].keys.push(keyEntry('key-new', fresh.x));
  const ctx = context({ task_id: 'trust.policy' }); const signed = (p, o) => w.approve(w.ledger.policyUpdate(p, ctx), o);
  const second = new Ledger({ authority: w.authority, policy: w.policy });
  assert.equal(w.ledger.adoptPolicy(next, null, ctx).code, 'decision_required');
  assert.equal(w.ledger.adoptPolicy({ ...next, epoch: 3 }, signed({ ...next, epoch: 3 }), ctx).code, 'trust_epoch_not_next');
  assert.equal(w.ledger.adoptPolicy(next, signed({ ...next, principals: w.policy.principals }), ctx).code, 'input_changed');
  assert.equal(w.ledger.adoptPolicy(next, signed(next, { by: 'model-reviewer', role: 'independent-code-reviewer', kind: 'model', signer: 'model', d: { kind: 'review' } }), ctx).code, 'issuer_not_allowed');
  assert.equal(w.ledger.adoptPolicy(next, signed(next), ctx).status, 'done');
  assert.equal(await status(w.ledger.run(old, r, x)), 'refused:trust_policy_changed');
  assert.equal(await status(second.run(old, r, x)), 'refused:trust_policy_changed', 'a process with the old policy stops too');
  assert.throws(() => new Ledger({ authority: w.authority, policy: w.policy }), { code: 'trust_policy_not_current' });
  assert.equal(await status(w.ledger.run(w.approve(r, { by: 'owner-2' }), r, x)), 'refused:reviewer_withdrawn');
  assert.equal(await status(w.ledger.run(w.approve(r), r, x)), 'done');
  assert.throws(() => Ledger.install({ authority: w.authority, policy: next }), { code: 'trust_policy_exists' });
});

test('failure output and the audit hold no input, path or secret', async (t) => {
  const w = world(t); const r = request(); const out = await w.ledger.run(w.approve(r), r, { scope: 'simulated', perform: () => { throw new Error('token=ghp_synthetic0000000000 /home/person/file'); } });
  const forged = await w.ledger.run({ password: 'hunter2hunter2' }, { ...r, task_id: 'secret=hunter2hunter2' }, target());
  assert.equal(forged.code, 'request_malformed');
  const everything = JSON.stringify([out, forged, w.ledger.report(), w.authority.all('SELECT body FROM audit'), w.authority.all('SELECT * FROM anchor.operations')]);
  for (const s of ['ghp_', '/home/', 'hunter2', 'synthetic0000']) assert.equal(everything.includes(s), false, s);
});

test('the audit check finds a removed or invented record', async (t) => {
  const w = world(t); const r = request(); const { op_key } = await w.ledger.run(w.approve(r), r, target());
  assert.deepEqual(w.ledger.verifyAudit().missing, []);
  w.authority.tx(() => w.authority.run('DELETE FROM anchor.operations'));
  assert.deepEqual([w.ledger.verifyAudit().ok, w.ledger.verifyAudit().missing], [false, [op_key]]);
});

test('resolution: a statement about one attempt says nothing about the next', async (t) => {
  const w = world(t); const r = request(); const effects = []; const crash = (n) => { const b = w.ledger.begin(w.approve(r), r); assert.equal(b.status, 'started', n); effects.push(n); return b; };
  const first = crash('one'); const { op_key } = first.ticket; const c = context();
  const early = w.approve(w.ledger.resolution(op_key, 'not_done', c), { d: { expires_at: new Date(w.clock.t + 3_600_000).toISOString() } });
  w.ledger.finish(first.ticket, 'not_done'); crash('two'); w.clock.t += 61_000;
  assert.equal(w.ledger.resolve(op_key, 'not_done', early, c).code, 'input_changed', 'signed about the first attempt');
  assert.equal(w.ledger.begin(w.approve(r), r).status, 'in_progress', 'so there is no third effect'); assert.equal(effects.length, 2);
  // The same words about the next attempt are a new statement and work.
  const say = () => w.ledger.resolve(op_key, 'not_done', w.approve(w.ledger.resolution(op_key, 'not_done', c)), c).status;
  assert.equal(say(), 'not_done'); crash('three'); w.clock.t += 61_000; assert.equal(say(), 'not_done');
});
