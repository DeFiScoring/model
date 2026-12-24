import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { setTimeout as sleep } from 'node:timers/promises';
import { listCgroups, mountsUnder } from '../../src/isolation/host.mjs';
import { DISPOSABLE, realRunner, skip, syntheticRepo } from './fixtures/jail-harness.mjs';

test('parallel jobs stay apart and clean up', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t); const { repo, shas } = syntheticRepo(t, [{ 'a.txt': 'a' }]);
  const jobs = Array.from({ length: 8 }, () => r.createWorkspace({ repo, sha: shas[0] }));
  const out = await Promise.all(jobs.map((ws, i) => r.run(ws, ['/bin/sh', '-c', `echo ${i} > /work/id; echo ${i} > /tmp/id; sleep 0.3; cat /work/id /tmp/id; ls /proc | cat`])));
  out.forEach((o, i) => { assert.ok(o.stdout.startsWith(`${i}\n${i}\n`)); assert.ok(o.stdout.split('\n').filter((l) => /^\d+$/.test(l)).length <= 6); });
  jobs.forEach((ws, i) => assert.equal(r.harvest(ws).find((c) => c.path === 'id').content, `${i}\n`));
  const busy = r.run(jobs[0], ['/usr/bin/sleep', '0.3']);
  await assert.rejects(r.run(jobs[0], ['/usr/bin/true']), { code: 'workspace_busy' });
  assert.throws(() => r.harvest(jobs[0]), { code: 'workspace_busy' });
  await busy; jobs.forEach((ws) => r.destroy(ws));
  assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
});

test('a crashed supervisor takes its job with it, and the next start sweeps the rest', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t); const { repo, shas } = syntheticRepo(t, [{ 'a.txt': 'a' }]);
  const live = r.createWorkspace({ repo, sha: shas[0] });
  const url = new URL('../../src/isolation/runner.mjs', import.meta.url).href;
  const child = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `
    import { prepareRunner } from '${url}';
    const r = await prepareRunner({ stateDir: '${r.stateDir}', disposable: ${JSON.stringify(DISPOSABLE)}, probes: async () => [{ id: 'synthetic', pass: true }] });
    const ws = r.createWorkspace({ repo: '${repo}', sha: '${shas[0]}' });
    setTimeout(() => console.log(ws.id), 500);
    await r.run(ws, ['/bin/sh', '-c', 'sleep 300 & sleep 300']);`], { stdio: ['ignore', 'pipe', 'inherit'] });
  const id = await new Promise((ok) => { child.stdout.once('data', (d) => ok(String(d).trim())); });
  const running = () => readFileSync('/proc/mounts', 'utf8').includes(id);
  assert.equal(running(), true); assert.ok(listCgroups().includes(id));
  assert.deepEqual(r.sweep().kept.sort(), [id, live.id].sort(), 'live jobs are never swept');
  child.kill('SIGKILL'); await new Promise((ok) => { child.once('close', ok); }); await sleep(200);
  const dirs = [`/sys/fs/cgroup/memory/dsi/${id}`, `/sys/fs/cgroup/dsi/${id}`].filter(existsSync);
  assert.ok(dirs.length > 0);
  for (const d of dirs) assert.equal(readFileSync(`${d}/cgroup.procs`, 'utf8'), '', 'no process outlives the supervisor');
  assert.deepEqual(r.sweep(), { removed: [id], kept: [live.id] });
  assert.equal(running(), false); assert.equal(listCgroups().includes(id), false);
  assert.equal(r.leftovers().jobs.length, 1);
  r.destroy(live);
  assert.deepEqual(mountsUnder(r.stateDir), []);
});
