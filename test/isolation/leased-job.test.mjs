import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setTimeout as sleep } from 'node:timers/promises';
import { openLeasedWorktree } from '../../src/isolation/leased-job.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { harness, TOOLS } from '../capabilities/fixtures/broker-harness.mjs';
import { realRunner, skip, syntheticRepo } from './fixtures/jail-harness.mjs';

const leased = async (t) => {
  const r = await realRunner(t); const h = harness(t, { start: Date.now() });
  const broker = new Broker({ authority: h.authority, principals: h.principals, tools: { ...TOOLS, 'sandbox-runner': r.toolPin() } });
  const { repo, shas } = syntheticRepo(t, [{ 'a.txt': 'a\n' }]);
  const open = (actor = 'agent-a', ttl_ms = 600_000) => {
    const s = h.open('python-ml-engineer', { actor });
    return openLeasedWorktree({ broker, runner: r, who: { session: s.session, actor: { id: actor, role: 'python-ml-engineer', kind: 'model' }, task_id: s.task_id, purpose: 'implement' }, repo, sha: shas[0], worktree_id: 'wt-1', ttl_ms, now: () => h.clock.t });
  };
  return { r, h, broker, open };
};

test('leased job: authorized run, metered, output accepted under the fencing token', { skip, timeout: 120_000 }, async (t) => {
  const { r, h, open } = await leased(t);
  const wt = open();
  assert.throws(() => open('agent-b'), { code: 'broker_denied', detail: 'lease_not_current' });
  const out = await wt.execute(['/bin/sh', '-c', 'echo b > a.txt; echo hello']);
  assert.equal(out.stdout, 'hello\n');
  const used = JSON.parse(h.authority.get('SELECT used FROM sessions WHERE actor = ?', 'agent-a').used);
  assert.deepEqual([used.calls, used.bytes], [1, 6]); assert.ok(used.wall_ms > 0);
  const done = wt.finish();
  assert.deepEqual(done.files, [{ path: 'a.txt', mode: '100644', content: 'b\n' }]);
  assert.equal(done.fencing_token, wt.lease.fencing_token);
  assert.throws(() => wt.finish(), { code: 'worktree_closed' });
  assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
  open('agent-b').abandon();
});

test('a halt, a lost lease and a budget breach stop leased work', { skip, timeout: 120_000 }, async (t) => {
  const { r, h, broker, open } = await leased(t);
  const wt = open('agent-a', 60_000);
  // Two reservations fill the byte budget; the run that never started stays charged in full.
  const big = { limits: { output_bytes: 16_777_216 } }; const first = wt.execute(['/usr/bin/sleep', '0.2'], big);
  await assert.rejects(wt.execute(['/usr/bin/true'], big), { code: 'workspace_busy' });
  await assert.rejects(wt.execute(['/usr/bin/true'], big), { code: 'broker_denied', detail: 'budget_exhausted' });
  assert.equal((await first).ok, true);
  h.clock.t += 60_001; // the lease runs out and another writer takes over
  const next = open('agent-b');
  await assert.rejects(wt.execute(['/usr/bin/true']), { code: 'broker_denied', detail: 'lease_not_current' });
  assert.throws(() => wt.finish(), { code: 'broker_denied', detail: 'lease_not_current' });
  const slow = next.execute(['/usr/bin/sleep', '60']);
  await sleep(300);
  const at = Date.now(); broker.halt({ by: 'owner-1', reason: 'drill' });
  const out = await slow;
  assert.deepEqual([out.status, out.code, out.ok], ['cancelled', 'halted', false]);
  assert.ok(Date.now() - at < 2000);
  assert.throws(() => next.finish(), { code: 'broker_denied', detail: 'halted' });
  assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
});
