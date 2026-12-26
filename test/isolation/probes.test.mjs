import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { cpSync, readFileSync, writeFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { hostFacts } from '../../src/isolation/host.mjs';
import { prepareRunner } from '../../src/isolation/runner.mjs';
import { DISPOSABLE, realRunner, skip, syntheticRepo, temporaryDir } from './fixtures/jail-harness.mjs';

// Each entry removes one control from a copy of the source. The probes must
// notice, otherwise a passing qualification would prove nothing.
const WEAKENED = {
  'no network namespace': ['native/jail.c', 'CLONE_NEWNS | CLONE_NEWNET', 'CLONE_NEWNS', 'namespace.net'],
  'no pid namespace': ['native/jail.c', 'CLONE_NEWNET | CLONE_NEWPID', 'CLONE_NEWNET', 'namespace.pid'],
  'no ipc namespace': ['native/jail.c', ' | CLONE_NEWIPC', '', 'namespace.ipc'],
  'no cgroup namespace': ['native/jail.c', ' | CLONE_NEWCGROUP', '', 'namespace.cgroup'],
  'no seccomp': ['seccomp.mjs', "op(LD, NR);\n", "op(LD, NR); op(RET, ALLOW);\n", 'syscall.socket-inet'],
  'x32 allowed': ['seccomp.mjs', 'op(JGE, 0x40000000, 0, 1); op(RET, KILL);', '', 'syscall.x32-abi'],
  'sockets allowed': ['seccomp.mjs', 'op(JEQ, 1, 1, 0); op(RET, errno(EACCES));', 'op(JEQ, 1, 1, 1); op(RET, errno(EACCES));', 'syscall.socket-inet'],
  'writable base': ['native/jail.c', 'under(root, "/base"), MS_RDONLY | ', 'under(root, "/base"), ', 'filesystem.write-base-file'],
  'writable image': ['native/jail.c', 'bind("image", image, root, MS_RDONLY | ', 'bind("image", image, root, ', 'filesystem.write-/usr/x'],
  'same id as init': ['native/jail.c', 'drop(INIT_ID);', 'drop((int)command_id);', 'syscall.kill-init'],
  'full proc': ['native/jail.c', '"subset=pid,hidepid=2"', '""', 'process.own-namespace'],
  'no process limit': ['host.mjs', 'set(`${pids}/pids.max`, processes);', '', 'resource.processes', 1],
  'no memory limit': ['host.mjs', /set\(`\$\{mem\}\/memory\.limit_in_bytes`[^\n]*\n[^\n]*memsw[^\n]*/, '', 'resource.memory', 1],
  'no process limit, v2': ['host.mjs', 'set(`${dirs[0]}/pids.max`, processes);', '', 'resource.processes', 2],
  'no memory limit, v2': ['host.mjs', 'set(`${dirs[0]}/memory.max`, memory_bytes);', '', 'resource.memory', 2],
  'no cpu share, v2': ['host.mjs', 'set(`${dirs[0]}/cpu.max`, `${Math.round(cpu_cores * 100000)} 100000`);', '', 'resource.cpu-share', 2],
  'no cpu share': ['host.mjs', 'set(`${cpu}/cpu.cfs_quota_us`, Math.round(cpu_cores * 100000));', '', 'resource.cpu-share', 1],
  'host environment': ['runner.mjs', 'const e = Object.entries({ ...env,', 'const e = Object.entries({ ...env, ...process.env,', 'secret.environment'],
  'host device files': ['native/jail.c', 'mknod(under(root, devices[i].path), S_IFCHR | 0666, makedev(1, devices[i].minor)));', 'mknod(under(root, devices[i].path), S_IFREG | 0666, 0) + mount(devices[i].path, under(root, devices[i].path), NULL, MS_BIND, NULL));', 'filesystem.own-devices'],
  'host core helper': ['native/jail.c', 'limit(RLIMIT_CORE, 1);', 'limit(RLIMIT_CORE, 0);', 'syscall.core-limit-read'],
  'core limit can be lowered': ['seccomp.mjs', 'op(JEQ, PRLIMIT64, 0, 8);', 'op(JEQ, 0xffff, 0, 8);', 'syscall.core-limit'],
  'locks on the image': ['seccomp.mjs', 'flock: 73, ', '', 'syscall.flock'],
  'watches through fcntl': ['seccomp.mjs', 'op(JEQ, 1026, 0, 1);', 'op(JEQ, 1027, 0, 1);', 'syscall.notify'],
  'one user for all jobs': ['runner.mjs', '1_000_000_000 + randomInt(1_000_000_000)', '1_000_000_000', 'resource.timers-of-other-jobs'],
  'inherited group list': ['native/jail.c', 'MUST("groups", setgroups(0, NULL));', 'gid_t zero = 0; MUST("groups", setgroups(1, &zero));', 'identity.unprivileged'],
};
const root = fileURLToPath(new URL('../../', import.meta.url));
async function weakened(t, [file, from, to]) {
  const copy = temporaryDir(t);
  for (const d of ['src/isolation', 'src/lib', 'contracts', 'policy']) cpSync(join(root, d), join(copy, d), { recursive: true });
  const f = join(copy, 'src/isolation', file); const text = readFileSync(f, 'utf8');
  const changed = text.replace(from, to);
  assert.notEqual(changed, text, `the source still contains: ${from}`);
  writeFileSync(f, changed);
  const weak = await import(pathToFileURL(join(copy, 'src/isolation/runner.mjs')).href);
  return () => weak.prepareRunner({ stateDir: join(copy, 'state'), disposable: DISPOSABLE });
}
const names = (probe) => (e) => {
  assert.ok(['probe_failed', 'process_cleanup_failed'].includes(e.code), `${e.code} ${e.detail}`);
  assert.ok(e.detail.split(',').includes(probe), `${probe} not in ${e.detail}`);
  return true;
};

test('the probes detect a weakened jail', { skip, timeout: 120_000, concurrency: 2 }, async (t) => {
  const version = hostFacts().cgroup;
  await Promise.all(Object.entries(WEAKENED).filter(([, w]) => !w[4] || w[4] === version).map(([name, w]) => t.test(name, async (tt) => {
    await assert.rejects(await weakened(tt, w), names(w[3]));
  })));
});

// A busy host once hid a missing CPU limit: the job was slow anyway.
test('a busy host does not hide a missing CPU limit, and a sound jail still passes', { skip, timeout: 120_000 }, async (t) => {
  // Each loop gets its own session, so that the scheduler gives each a full share.
  const loops = Array.from({ length: 2 * availableParallelism() }, () => spawn('/bin/sh', ['-c', 'while :; do :; done'], { detached: true, stdio: 'ignore' }));
  t.after(() => { for (const p of loops) p.kill('SIGKILL'); });
  const w = WEAKENED[hostFacts().cgroup === 2 ? 'no cpu share, v2' : 'no cpu share'];
  await assert.rejects(await weakened(t, w), names('resource.cpu-share'));
  const good = await prepareRunner({ stateDir: join(temporaryDir(t), 'state'), disposable: DISPOSABLE });
  good.close();
});

// Real work in other jails at the same time: it must stay correct, and it must not turn a missing limit into a pass.
test('qualification beside real jobs: the jobs stay correct and missing limits are still found', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t); const { repo, shas } = syntheticRepo(t, [{ 'sum.mjs': 'let s = 0; const end = Date.now() + 700; let n = 0; while (Date.now() < end) { s = 0; for (let i = 1; i <= 100000; i++) s += i; n += 1; }\nconsole.log(s, n > 0);\n' }]);
  let going = true; let done = 0; const wrong = [];
  const work = Array.from({ length: Math.min(8, Math.max(2, availableParallelism())) }, async () => {
    while (going) {
      const ws = r.createWorkspace({ repo, sha: shas[0] });
      try { const o = await r.run(ws, ['/usr/bin/node', '/work/sum.mjs']); done += 1; if (o.status !== 'completed' || o.stdout !== '5000050000 true\n') wrong.push([o.status, o.stdout]); } finally { r.destroy(ws); }
    }
  });
  try {
    const v = hostFacts().cgroup === 2 ? ', v2' : '';
    for (const name of [`no cpu share${v}`, `no memory limit${v}`, 'sockets allowed']) await assert.rejects(await weakened(t, WEAKENED[name]), names(WEAKENED[name][3]), name);
    const good = await prepareRunner({ stateDir: join(temporaryDir(t), 'state'), disposable: DISPOSABLE }); good.close();
  } finally { going = false; await Promise.all(work); }
  assert.deepEqual(wrong, []); assert.ok(done >= 4, `${done} jobs ran meanwhile`);
  assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
});
