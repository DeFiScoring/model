import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { main } from '../../src/cli/dsi.mjs';
import { target, request, world } from './fixtures/kit.mjs';

const cli = async (...argv) => { let out = ''; let err = ''; const exit = await main(['authority', ...argv], { out: (s) => { out += s; }, err: (s) => { err += s; } }); return { exit, out, err }; };

test('status shows open work with the next step, and changes nothing', async (t) => {
  const w = world(t, { start: Date.now() }); const file = join(w.root, 'policy.json'); writeFileSync(file, JSON.stringify(w.policy)); const args = ['status', '--state', w.dirs.dir, '--anchor', w.dirs.anchorDir, '--policy', file];
  const r = request(); const lost = target({ fail: 'after' }); delete lost.probe; await w.ledger.run(w.approve(r), r, lost);
  const before = w.authority.meta().generation; const s = await cli(...args); const rep = JSON.parse(s.out);
  assert.deepEqual([s.exit, rep.open[0].state, rep.open[0].next, rep.qualified, rep.audit.ok], [1, 'unknown', 'reconcile_or_resolve', false, true]);
  assert.equal(w.authority.meta().generation, before);
  // The effect may be somebody else's work: a withdrawn key puts it on the list.
  await w.ledger.reconcile(rep.open[0].op_key, () => 'done', { by: 'op' });
  assert.equal((await cli(...args)).exit, 0);
  w.broker().revoke({ kind: 'signing-key', id: 'key-people', reason: 'stolen', by: 'op' });
  const after = await cli(...args); assert.deepEqual([after.exit, JSON.parse(after.out).doubtful], [1, [rep.open[0].op_key]]);
});

test('check-policy names the place and never the value', async (t) => {
  const w = world(t); const file = join(w.root, 'policy.json');
  writeFileSync(file, JSON.stringify(w.policy)); assert.equal((await cli('check-policy', file)).exit, 0);
  writeFileSync(file, JSON.stringify({ ...w.policy, environment: 'production' })); assert.equal((await cli('check-policy', file)).exit, 3);
  writeFileSync(file, '{"password": "hunter2hunter2'); const bad = await cli('check-policy', file);
  assert.deepEqual([bad.exit, bad.err.includes('hunter2')], [2, false]);
  assert.equal((await cli('check-policy', join(w.root, 'none'))).exit, 6);
  assert.equal((await cli('approve')).exit, 2);
});

test('every threat names real tests or is marked unqualified', () => {
  const root = new URL('../../', import.meta.url); const { threats } = JSON.parse(readFileSync(new URL('src/authority/threats.v1.json', root), 'utf8'));
  assert.equal(new Set(threats.map((t) => t.id)).size, threats.length);
  for (const t of threats) {
    assert.ok(t.residual && t.control, t.id); assert.equal(t.status, t.tests.length ? 'tested' : 'unqualified', t.id);
    for (const ref of t.tests) { const [file, name] = ref.split('#'); assert.ok(readFileSync(new URL(file, root), 'utf8').includes(`test('${name}'`), ref); }
  }
});
