// Host facts, cgroups, mounts and process identity for the jail runner.
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, rmdirSync, writeFileSync } from 'node:fs';
import { release } from 'node:os';
import { join } from 'node:path';
import { DsiError } from '../lib/errors.mjs';

const DRIFT = /not_qualified|changed|mismatch|digest/;
const REFUSED = /refused|denied|invalid|unknown|out_of_range|unsafe|unsupported|not_pinned|not_commit|too_large|binary|symlink|special|busy|closed/;
/** `detail` is a short code list or a path, never file content. */
export class IsolationError extends DsiError {
  constructor(code, detail = null) {
    super(DRIFT.test(code) ? 'drift' : REFUSED.test(code) ? 'refused' : 'unavailable', code, detail ?? '');
    this.detail = detail;
  }
}
const read = (p) => { try { return readFileSync(p, 'utf8').trim(); } catch { return null; } };
const CG = '/sys/fs/cgroup';

/** v2 when the unified tree holds the controllers we need, else v1, else null. */
export function cgroupVersion() {
  if (['memory', 'pids', 'cpu'].every((c) => read(`${CG}/cgroup.controllers`)?.split(' ').includes(c))) return 2;
  if (['memory', 'pids', 'cpu', 'cpuacct'].every((c) => existsSync(`${CG}/${c}/cgroup.procs`))) return 1;
  return null;
}

export function hostFacts() {
  const cpu = read('/proc/cpuinfo') ?? '';
  return {
    platform: process.platform, arch: process.arch, kernel: release(), boot_id: read('/proc/sys/kernel/random/boot_id'),
    uid: process.getuid?.() ?? -1, cgroup: cgroupVersion(),
    // The CPU says it runs under a hypervisor. That shows a VM, not that the
    // VM is disposable: an operator has to state that.
    vm: /^flags\s*:.*\bhypervisor\b/m.test(cpu),
    // Memory limits do not bind if pages can move to swap uncounted.
    swap: (read('/proc/swaps') ?? '').split('\n').length > 1,
  };
}

// ---------------------------------------------------------------- cgroups
const V1 = ['memory', 'pids', 'cpu', 'cpuacct'];
export const cgroupDirs = (id, version = cgroupVersion()) => (version === 2 ? [`${CG}/dsi/${id}`] : V1.map((c) => `${CG}/${c}/dsi/${id}`));

export function createCgroup(id, { memory_bytes, processes, cpu_cores }) {
  const v = cgroupVersion();
  if (!v) throw new IsolationError('cgroup_unavailable');
  const dirs = cgroupDirs(id, v);
  const set = (f, value) => writeFileSync(f, String(value));
  try {
    if (v === 2) {
      mkdirSync(`${CG}/dsi`, { recursive: true });
      set(`${CG}/cgroup.subtree_control`, '+memory +pids +cpu');
      set(`${CG}/dsi/cgroup.subtree_control`, '+memory +pids +cpu');
      mkdirSync(dirs[0]);
      set(`${dirs[0]}/memory.max`, memory_bytes); set(`${dirs[0]}/memory.oom.group`, 1);
      if (existsSync(`${dirs[0]}/memory.swap.max`)) set(`${dirs[0]}/memory.swap.max`, 0);
      set(`${dirs[0]}/pids.max`, processes); set(`${dirs[0]}/cpu.max`, `${Math.round(cpu_cores * 100000)} 100000`);
    } else {
      for (const d of dirs) { mkdirSync(join(d, '..'), { recursive: true }); mkdirSync(d); }
      const [mem, pids, cpu] = dirs;
      set(`${mem}/memory.limit_in_bytes`, memory_bytes);
      if (existsSync(`${mem}/memory.memsw.limit_in_bytes`)) set(`${mem}/memory.memsw.limit_in_bytes`, memory_bytes);
      set(`${pids}/pids.max`, processes);
      set(`${cpu}/cpu.cfs_period_us`, 100000); set(`${cpu}/cpu.cfs_quota_us`, Math.round(cpu_cores * 100000));
    }
  } catch (e) {
    removeCgroup(id);
    throw new IsolationError('cgroup_setup_failed', e.code);
  }
  return dirs.map((d) => `${d}/cgroup.procs`);
}

export function cgroupUsage(id) {
  const v = cgroupVersion(); const dirs = cgroupDirs(id, v); const n = (s) => (s === null || !/^\d+$/.test(s) ? null : Number(s));
  const field = (file, key) => n(read(file)?.split('\n').find((l) => l.startsWith(`${key} `))?.split(' ')[1] ?? null);
  if (v === 2) {
    const us = field(`${dirs[0]}/cpu.stat`, 'usage_usec');
    return { cpu_ms: us === null ? null : us / 1000, cpu_throttled: field(`${dirs[0]}/cpu.stat`, 'nr_throttled'), memory_peak: n(read(`${dirs[0]}/memory.peak`)), oom_kills: field(`${dirs[0]}/memory.events`, 'oom_kill') };
  }
  const ns = n(read(`${dirs[3]}/cpuacct.usage`));
  return { cpu_ms: ns === null ? null : ns / 1e6, cpu_throttled: field(`${dirs[2]}/cpu.stat`, 'nr_throttled'), memory_peak: n(read(`${dirs[0]}/memory.max_usage_in_bytes`)), oom_kills: field(`${dirs[0]}/memory.oom_control`, 'oom_kill') };
}

const members = (id) => [...new Set(cgroupDirs(id).flatMap((d) => (read(`${d}/cgroup.procs`) ?? '').split('\n').filter(Boolean)))].map(Number);
const pause = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);

/** Kills every member and returns only when none is left. */
export function killCgroup(id, deadlineMs = 5000) {
  const until = Date.now() + deadlineMs;
  for (;;) {
    const pids = members(id);
    if (!pids.length) return;
    if (Date.now() > until) throw new IsolationError('process_cleanup_failed', String(pids.length));
    if (cgroupVersion() === 2 && existsSync(`${cgroupDirs(id)[0]}/cgroup.kill`)) writeFileSync(`${cgroupDirs(id)[0]}/cgroup.kill`, '1');
    else for (const pid of pids) if (pid > 1) try { process.kill(pid, 'SIGKILL'); } catch { /* already gone */ }
    pause(5);
  }
}
export function removeCgroup(id) {
  for (const d of cgroupDirs(id)) {
    for (let i = 0; existsSync(d); i++) {
      try { rmdirSync(d); } catch (e) { if (i >= 200) throw new IsolationError('cgroup_cleanup_failed', e.code); pause(5); }
    }
  }
}
export function listCgroups() {
  const parents = cgroupVersion() === 2 ? [`${CG}/dsi`] : V1.map((c) => `${CG}/${c}/dsi`);
  return [...new Set(parents.flatMap((p) => { try { return readdirSync(p, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name); } catch { return []; } }))].sort();
}

// ----------------------------------------------------------------- mounts
const ENV = { PATH: '/usr/sbin:/usr/bin:/sbin:/bin', LC_ALL: 'C' };
export function mountTmpfs(path, { bytes, inodes, uid, name }) {
  try {
    execFileSync('/usr/bin/mount', ['-t', 'tmpfs', '-o', `size=${bytes},nr_inodes=${inodes},mode=0755,uid=${uid},gid=${uid},nosuid,nodev`, name, path], { env: ENV, stdio: 'pipe' });
  } catch { throw new IsolationError('mount_failed'); }
}
export function mountsUnder(prefix) {
  return (read('/proc/self/mountinfo') ?? '').split('\n').map((l) => l.split(' ')[4]?.replace(/\\([0-7]{3})/g, (_, o) => String.fromCharCode(parseInt(o, 8))))
    .filter((m) => m && (m === prefix || m.startsWith(`${prefix}/`))).sort((a, b) => b.length - a.length);
}
export function unmountUnder(prefix) {
  for (const m of mountsUnder(prefix)) {
    try { execFileSync('/usr/bin/umount', [m], { env: ENV, stdio: 'pipe' }); } catch { throw new IsolationError('unmount_failed'); }
  }
}

// -------------------------------------------------------------- processes
/** pid + start time + boot: a reused pid does not match. */
export function processIdentity(pid = process.pid) {
  const stat = read(`/proc/${pid}/stat`);
  if (!stat) return null;
  return { pid, start: stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19], boot_id: read('/proc/sys/kernel/random/boot_id') };
}
export function isAlive(identity) {
  const now = identity && processIdentity(identity.pid);
  return Boolean(now && now.start === identity.start && now.boot_id === identity.boot_id);
}
