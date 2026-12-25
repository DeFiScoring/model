import assert from 'node:assert/strict';
import { chmodSync, chownSync, copyFileSync, existsSync, lstatSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { hostFacts } from '../../src/isolation/host.mjs';
import { buildImage } from '../../src/isolation/image.mjs';
import { hostRefusals, prepareRunner, resolveLimits, Runner } from '../../src/isolation/runner.mjs';
import { DISPOSABLE, realRunner, skip, syntheticRepo, temporaryDir } from './fixtures/jail-harness.mjs';

const GOOD = { platform: 'linux', arch: 'x64', uid: 0, cgroup: 2, vm: true, swap: false, kernel: 'k', boot_id: 'b' };

test('an unsafe host is refused, never relaxed', async (t) => {
  assert.deepEqual(hostRefusals(GOOD, DISPOSABLE), []);
  const stateDir = join(temporaryDir(t), 'state');
  for (const [change, code] of [[{ platform: 'darwin' }, 'not_linux'], [{ arch: 'arm64' }, 'arch_unsupported'], [{ uid: 1000 }, 'not_root'], [{ cgroup: null }, 'cgroup_unavailable'], [{ vm: false }, 'not_a_virtual_machine'], [{ cgroup: 1, swap: true }, 'swap_uncontrolled']]) {
    assert.deepEqual(hostRefusals({ ...GOOD, ...change }, DISPOSABLE), [code]);
    await assert.rejects(prepareRunner({ stateDir, disposable: DISPOSABLE, facts: { ...GOOD, ...change } }), { code: 'host_refused', detail: code });
  }
  for (const d of [undefined, {}, { vm_is_disposable: 'yes', attested_by: 'x' }, { vm_is_disposable: true, attested_by: '' }]) await assert.rejects(prepareRunner({ stateDir, disposable: d, facts: GOOD }), { detail: 'vm_disposability_unattested' });
  assert.equal(existsSync(stateDir), false, 'a refusal leaves nothing behind');
});

test('limits outside the range are refused', () => {
  for (const [k, v] of [['memory_bytes', 1], ['processes', 1e6], ['wall_ms', Infinity], ['cpu_ms', -1], ['tmp_bytes', 1.5], ['cpu_cores', NaN]]) assert.throws(() => resolveLimits({ [k]: v }), { code: 'limit_out_of_range' }, k);
  assert.throws(() => resolveLimits({ network: true }), { code: 'limit_unknown' });
});

test('qualification: every probe passes here and nothing is left', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t);
  const q = r.qualification;
  t.diagnostic(`qualified with cgroup v${r.identity.cgroup}, ${q.probes.length} probes`);
  assert.equal(q.passed, true);
  assert.ok(q.probes.length >= 70, String(q.probes.length));
  assert.equal(q.disposable_vm.verified, false, 'disposability is a statement, not a measurement');
  assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
});

test('no job without a current, matching, passing qualification', { skip, timeout: 120_000 }, async (t) => {
  const stateDir = join(temporaryDir(t), 's'); const base = { stateDir, disposable: DISPOSABLE };
  await assert.rejects(prepareRunner({ ...base, probes: async () => [] }), { code: 'probe_failed' });
  await assert.rejects(prepareRunner({ ...base, probes: async () => [{ id: 'a', pass: true }, { id: 'b', pass: false }] }), { code: 'probe_failed', detail: 'b' });
  await assert.rejects(prepareRunner({ ...base, imageDigest: '0'.repeat(64) }), { code: 'image_digest_mismatch' });
  const { repo, shas } = syntheticRepo(t, [{ 'a.txt': 'a' }]);
  const clock = { t: 1000 };
  const r = await prepareRunner({ ...base, now: () => clock.t, probes: async () => [{ id: 'a', pass: true }] });
  t.after(() => r.close());
  r.destroy(r.createWorkspace({ repo, sha: shas[0] }));
  for (const at of [999, 1000 + 86_400_000]) { clock.t = at; assert.throws(() => r.createWorkspace({ repo, sha: shas[0] }), { code: 'not_qualified' }); }
  clock.t = 1000;
  const f = join(r.imageRoot, 'usr/bin/true'); chmodSync(f, 0o755); writeFileSync(f, 'swapped'); chmodSync(f, 0o555);
  assert.throws(() => r.createWorkspace({ repo, sha: shas[0] }), { code: 'runner_changed' });
  assert.throws(() => r.createWorkspace({ repo, sha: shas[0] }), { code: 'not_qualified' }, 'it does not recover by itself');
  assert.throws(() => new Runner(stateDir, hostFacts(), Date.now).createWorkspace({ repo, sha: shas[0] }), { code: 'not_qualified' });
});

test('image files belong to root, whoever owns the source', { skip }, (t) => {
  const dir = temporaryDir(t); const node = join(dir, 'node');
  copyFileSync(process.execPath, node); chownSync(node, 1000, 1000);
  const { files } = buildImage(join(dir, 'image'), { programs: { '/usr/bin/node': node } });
  const st = lstatSync(join(dir, 'image/usr/bin/node')); assert.deepEqual([st.uid, st.gid], [0, 0]);
  assert.equal(files.find((f) => f.path === '/usr/bin/node').bytes, st.size);
});
