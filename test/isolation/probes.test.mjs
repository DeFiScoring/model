import assert from 'node:assert/strict';
import { cpSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { hostFacts } from '../../src/isolation/host.mjs';
import { DISPOSABLE, skip, temporaryDir } from './fixtures/jail-harness.mjs';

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
  'same id as init': ['native/jail.c', '#define INIT_ID 65533', '#define INIT_ID 65534', 'syscall.kill-init'],
  'full proc': ['native/jail.c', '"subset=pid,hidepid=2"', '""', 'process.own-namespace'],
  'no process limit': ['host.mjs', 'set(`${pids}/pids.max`, processes);', '', 'resource.processes', 1],
  'no memory limit': ['host.mjs', /set\(`\$\{mem\}\/memory\.limit_in_bytes`[^\n]*\n[^\n]*memsw[^\n]*/, '', 'resource.memory', 1],
  'no process limit, v2': ['host.mjs', 'set(`${dirs[0]}/pids.max`, processes);', '', 'resource.processes', 2],
  'no memory limit, v2': ['host.mjs', 'set(`${dirs[0]}/memory.max`, memory_bytes);', '', 'resource.memory', 2],
  'no cpu share, v2': ['host.mjs', 'set(`${dirs[0]}/cpu.max`, `${Math.round(cpu_cores * 100000)} 100000`);', '', 'resource.cpu-share', 2],
  'no cpu share': ['host.mjs', 'set(`${cpu}/cpu.cfs_quota_us`, Math.round(cpu_cores * 100000));', '', 'resource.cpu-share', 1],
  'host environment': ['runner.mjs', 'const e = Object.entries({ ...env,', 'const e = Object.entries({ ...env, ...process.env,', 'secret.environment'],
  'inherited group list': ['native/jail.c', 'MUST("groups", setgroups(0, NULL));', 'gid_t zero = 0; MUST("groups", setgroups(1, &zero));', 'identity.unprivileged'],
};
test('the probes detect a weakened jail', { skip, timeout: 120_000, concurrency: 2 }, async (t) => {
  const version = hostFacts().cgroup; const root = fileURLToPath(new URL('../../', import.meta.url));
  await Promise.all(Object.entries(WEAKENED).filter(([, w]) => !w[4] || w[4] === version).map(([name, [file, from, to, probe]]) => t.test(name, async (tt) => {
      const copy = temporaryDir(tt);
      for (const d of ['src/isolation', 'src/lib', 'contracts', 'policy']) cpSync(join(root, d), join(copy, d), { recursive: true });
      const f = join(copy, 'src/isolation', file); const text = readFileSync(f, 'utf8');
      const changed = text.replace(from, to);
      assert.notEqual(changed, text, `the source still contains: ${from}`);
      writeFileSync(f, changed);
      const weak = await import(pathToFileURL(join(copy, 'src/isolation/runner.mjs')).href);
      await assert.rejects(weak.prepareRunner({ stateDir: join(copy, 'state'), disposable: DISPOSABLE }), (e) => {
        assert.ok(['probe_failed', 'process_cleanup_failed'].includes(e.code), `${e.code} ${e.detail}`);
        if (probe) assert.ok(e.detail.split(',').includes(probe), `${probe} not in ${e.detail}`);
        return true;
      });
    })));
});
