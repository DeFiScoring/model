// Disposable Linux runner (#14).
//
//   const runner = await prepareRunner({ stateDir, disposable })  builds or verifies, then probes
//   const ws = runner.createWorkspace({ repo, sha })
//   const result = await runner.run(ws, argv, { limits, check })
//   const changes = runner.harvest(ws); runner.destroy(ws)
//
// Refuses instead of relaxing: a missing feature, a failed probe, a changed
// image or a host that is not an attested disposable VM means no run.
import { execFileSync, spawn } from 'node:child_process';
import { randomBytes, randomInt } from 'node:crypto';
import { chmodSync, existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { isAbsolute, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { digest, sha256 } from '../lib/canonical.mjs';
import { isCount } from '../../policy/capabilities/shapes.mjs';
import { redact } from '../../policy/capabilities/redaction.mjs';
import { cgroupUsage, createCgroup, hostFacts, IsolationError, isAlive, killCgroup, listCgroups, mountTmpfs, mountsUnder, processIdentity, removeCgroup, unmountUnder } from './host.mjs';
import { buildImage, fileDigest, imageManifest } from './image.mjs';
import { runProbes } from './probes.mjs';
import { buildFilter, filterDigest } from './seccomp.mjs';
import { harvest, readRevision, treeDigest, writeTree } from './worktree.mjs';

const MB = 1048576;
/**
 * Each workspace gets its own user, far above any real account. The kernel counts some things by user, such as timers and
 * the memory for pipes, so with one shared user a job could use up what another one needs.
 */
const jailUid = () => 1_000_000_000 + randomInt(1_000_000_000);
export const LIMITS = Object.freeze({
  memory_bytes: { min: 32 * MB, max: 4096 * MB, default: 512 * MB },
  processes: { min: 2, max: 512, default: 64 },
  cpu_cores: { min: 0.1, max: 4, default: 1 },
  cpu_ms: { min: 100, max: 1800000, default: 60000 },
  wall_ms: { min: 100, max: 3600000, default: 60000 },
  tmp_bytes: { min: 65536, max: 256 * MB, default: 32 * MB },
  file_bytes: { min: 1024, max: 256 * MB, default: 64 * MB },
  open_files: { min: 16, max: 4096, default: 256 },
  output_bytes: { min: 1024, max: 16 * MB, default: MB },
});
export const WORK_LIMITS = Object.freeze({ bytes: 256 * MB, inodes: 60000 });
const QUALIFICATION_TTL_MS = 86400000;
const NATIVE = fileURLToPath(new URL('./native/', import.meta.url));

export function resolveLimits(over = {}) {
  for (const k of Object.keys(over)) if (!Object.hasOwn(LIMITS, k)) throw new IsolationError('limit_unknown', k);
  return Object.fromEntries(Object.entries(LIMITS).map(([k, l]) => {
    const v = over[k] ?? l.default;
    if (typeof v !== 'number' || !(v >= l.min && v <= l.max) || (k !== 'cpu_cores' && !isCount(v))) throw new IsolationError('limit_out_of_range', k);
    return [k, v];
  }));
}

/** Reasons this host may not run jobs; empty when it may be probed. */
export function hostRefusals(facts, disposable) {
  const no = [];
  if (facts.platform !== 'linux') no.push('not_linux');
  if (facts.arch !== 'x64') no.push('arch_unsupported');
  if (facts.uid !== 0) no.push('not_root');
  if (!facts.cgroup) no.push('cgroup_unavailable');
  if (!facts.vm) no.push('not_a_virtual_machine');
  if (facts.swap && facts.cgroup === 1) no.push('swap_uncontrolled');
  if (typeof disposable?.attested_by !== 'string' || !disposable.attested_by || disposable.vm_is_disposable !== true) no.push('vm_disposability_unattested');
  return no;
}

function compile(name, dir) {
  const out = join(dir, name);
  try {
    execFileSync('/usr/bin/gcc', ['-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-static', '-o', out, join(NATIVE, `${name}.c`)], { env: { PATH: '/usr/bin:/bin', LC_ALL: 'C' }, stdio: 'pipe' });
  } catch { throw new IsolationError('native_build_failed', name); }
  chmodSync(out, 0o555);
  return out;
}

export async function prepareRunner({ stateDir, disposable, imageDigest = null, facts = hostFacts(), now = Date.now, probes = runProbes }) {
  const refusals = hostRefusals(facts, disposable);
  if (refusals.length) throw new IsolationError('host_refused', refusals.join(','));
  if (!isAbsolute(stateDir) || normalize(stateDir) !== stateDir || /[\s,\\]/.test(stateDir)) throw new IsolationError('state_dir_invalid');
  // The probes listen on a socket below it, and the kernel cuts such a path at 107 bytes.
  if (Buffer.byteLength(stateDir) > 88) throw new IsolationError('state_dir_invalid', 'too_long');
  mkdirSync(join(stateDir, 'jobs'), { recursive: true, mode: 0o700 });
  const st = lstatSync(stateDir);
  if (!st.isDirectory() || st.uid !== 0) throw new IsolationError('state_dir_invalid');
  chmodSync(stateDir, 0o700);
  const runner = new Runner(stateDir, facts, now);
  runner.recovered = runner.sweep();
  runner.build(imageDigest);
  await runner.qualify(disposable, probes);
  return runner;
}

export class Runner {
  #dir; #facts; #now; #id; #image; #bin; #qualified = null;
  constructor(stateDir, facts, now) { this.#dir = stateDir; this.#facts = facts; this.#now = now; }
  get identity() { return this.#id; }
  get qualification() { return this.#qualified; }
  get imageRoot() { return this.#image; }

  build(pinned) {
    // A private build per runner: a second runner never replaces files in use.
    const dir = join(this.#dir, `runner-${randomBytes(6).toString('hex')}`);
    mkdirSync(dir, { mode: 0o700 });
    writeFileSync(join(dir, 'owner.json'), JSON.stringify(processIdentity()));
    this.#image = join(dir, 'image');
    const image = buildImage(this.#image);
    if (pinned && image.digest !== pinned) throw new IsolationError('image_digest_mismatch');
    this.#bin = { jail: compile('jail', dir), probe: compile('probe', dir), bpf: join(dir, 'filter.bpf') };
    writeFileSync(this.#bin.bpf, buildFilter(), { mode: 0o400 });
    this.#id = Object.freeze({
      backend: 'linux-jail-v1', image: image.digest, seccomp: filterDigest(), jail: fileDigest(this.#bin.jail),
      jail_source: sha256(readFileSync(join(NATIVE, 'jail.c'))), kernel: this.#facts.kernel, boot_id: this.#facts.boot_id, cgroup: this.#facts.cgroup,
    });
  }

  async qualify(disposable, probes = runProbes) {
    this.#qualified = null;
    const results = await probes({ exec: (o) => this.#execute(o), probeBinary: this.#bin.probe, stateDir: join(this.#image, '..'), temporary: () => this.#allocate({ files: new Map() }), dispose: (ws) => this.destroy(ws) });
    const at = this.#now();
    const receipt = {
      schema: 'dsi.isolation-qualification.v1', runner: this.#id, runner_digest: digest(this.#id), virtual_machine: this.#facts.vm,
      disposable_vm: { attested_by: disposable.attested_by, verified: false },
      probes: results, passed: results.length > 0 && results.every((p) => p.pass === true), at, expires_at: at + QUALIFICATION_TTL_MS,
    };
    if (!receipt.passed) throw new IsolationError('probe_failed', results.filter((p) => !p.pass).map((p) => p.id).join(',') || 'none_ran');
    this.#qualified = Object.freeze(receipt);
    return receipt;
  }

  #requireQualified() {
    const q = this.#qualified; const t = this.#now();
    if (!q || t < q.at || t >= q.expires_at || q.runner_digest !== digest(this.#id)) throw new IsolationError('not_qualified');
    if (hostFacts().boot_id !== q.runner.boot_id) throw new IsolationError('not_qualified', 'rebooted');
    // Each run uses the image that was probed, byte for byte.
    if (imageManifest(this.#image).digest !== q.runner.image || fileDigest(this.#bin.jail) !== q.runner.jail || sha256(readFileSync(this.#bin.bpf)) !== q.runner.seccomp) {
      this.#qualified = null;
      throw new IsolationError('runner_changed');
    }
  }

  // ------------------------------------------------------------ workspaces
  #allocate({ files, sha = null, masked = [] }) {
    const id = `job-${randomBytes(8).toString('hex')}`; const dir = join(this.#dir, 'jobs', id);
    mkdirSync(dir, { mode: 0o700 });
    try {
      // The journal comes first, so a crash at any later point can be swept.
      writeFileSync(join(dir, 'job.json'), JSON.stringify({ id, supervisor: processIdentity() }), { flag: 'wx' });
      for (const d of ['root', 'base', 'work']) mkdirSync(join(dir, d), { mode: 0o755 });
      const uid = jailUid();
      mountTmpfs(join(dir, 'work'), { ...WORK_LIMITS, uid, name: 'dsi-work' });
      writeTree(join(dir, 'base'), files, 0);
      writeTree(join(dir, 'work'), files, uid);
      return { id, dir, uid, sha, files, masked, base_digest: treeDigest(files), runs: 0, busy: false };
    } catch (e) { this.destroy({ id, dir }); throw e; }
  }

  createWorkspace({ repo, sha, overlay = [] }) {
    this.#requireQualified();
    const rev = readRevision(repo, sha);
    const files = new Map(rev.files);
    for (const c of overlay) {
      if (c.content === null) files.delete(c.path);
      else { const content = Buffer.from(c.content, 'utf8'); files.set(c.path, { mode: c.mode === '100755' ? 0o755 : 0o644, digest: sha256(content), content }); }
    }
    return this.#allocate({ files, sha, masked: rev.masked });
  }

  destroy(ws) {
    killCgroup(ws.id); removeCgroup(ws.id);
    unmountUnder(ws.dir);
    rmSync(ws.dir, { recursive: true, force: true });
  }

  harvest(ws, opts) {
    if (ws.busy) throw new IsolationError('workspace_busy');
    return harvest(join(ws.dir, 'work'), ws.files, opts);
  }

  /** Removes what crashed supervisors left. Jobs of live supervisors are kept. */
  sweep() {
    const jobs = join(this.#dir, 'jobs'); const removed = []; const kept = [];
    for (const id of readdirSync(jobs)) {
      if (!/^job-[0-9a-f]{16}$/.test(id)) throw new IsolationError('state_dir_unexpected');
      let owner = null;
      try { owner = JSON.parse(readFileSync(join(jobs, id, 'job.json'), 'utf8')).supervisor; } catch { /* crashed before the journal was complete */ }
      if (isAlive(owner)) { kept.push(id); continue; }
      this.destroy({ id, dir: join(jobs, id) });
      removed.push(id);
    }
    for (const name of readdirSync(this.#dir)) {
      if (!/^runner-[0-9a-f]{12}$/.test(name)) continue;
      let owner = null;
      try { owner = JSON.parse(readFileSync(join(this.#dir, name, 'owner.json'), 'utf8')); } catch { /* incomplete */ }
      if (!isAlive(owner)) rmSync(join(this.#dir, name), { recursive: true, force: true });
    }
    return { removed, kept };
  }

  /** What is left on the host for this runner; empty lists after a clean end. */
  leftovers() {
    return { jobs: readdirSync(join(this.#dir, 'jobs')), mounts: mountsUnder(this.#dir), cgroups: listCgroups().filter((id) => existsSync(join(this.#dir, 'jobs', id))) };
  }

  close() {
    const own = this.#image && join(this.#image, '..');
    this.#qualified = null;
    if (own) rmSync(own, { recursive: true, force: true });
  }

  // ------------------------------------------------------------- execution
  /**
   * opts: { limits, env, cwd, readOnlyWork, signal, check }
   * `check` is polled while the job runs and returns { ok, code }: pass the
   * broker's check() so that a halt or a lost lease kills the job.
   */
  async run(ws, argv, opts = {}) {
    this.#requireQualified();
    return this.#execute({ ws, argv, ...opts });
  }

  async #execute({ ws, argv, limits: over, env = {}, cwd = '/work', readOnlyWork = false, signal = null, check = null }) {
    const limits = resolveLimits(over);
    if (!Array.isArray(argv) || !argv.length || !argv.every((a) => typeof a === 'string' && !a.includes('\0') && a.length < 65536) || !argv[0].startsWith('/')) throw new IsolationError('command_invalid');
    if (!/^\/(work|tmp|base)(\/[A-Za-z0-9._-]+)*$/.test(cwd) || cwd.includes('..')) throw new IsolationError('command_invalid');
    for (const [k, v] of Object.entries(env)) {
      if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(k) || /^(LD_|NODE_OPTIONS$|PATH$|HOME$)/.test(k) || typeof v !== 'string' || v.includes('\0') || redact(`${k}=${v}`).findings.length) throw new IsolationError('env_refused', k);
    }
    if (ws.busy) throw new IsolationError('workspace_busy');
    const early = check?.();
    if (early && !early.ok) return this.#result(ws, { status: 'cancelled', code: early.code });
    ws.busy = true; ws.runs += 1;
    try {
      const procs = createCgroup(ws.id, limits);
      const e = Object.entries({ ...env, PATH: '/usr/bin:/bin', HOME: '/tmp', TMPDIR: '/tmp', LANG: 'C.UTF-8', TZ: 'UTC' }).map(([k, v]) => `${k}=${v}`);
      const args = [join(ws.dir, 'root'), this.#image, join(ws.dir, 'base'), join(ws.dir, 'work'), readOnlyWork ? 'ro' : 'rw', limits.tmp_bytes, limits.file_bytes, limits.open_files,
        this.#bin.bpf, procs.join(','), cwd, ws.uid, e.length, ...e, ...argv].map(String);
      return this.#result(ws, await this.#supervise(ws, args, limits, signal, check));
    } finally {
      // Nothing is returned before every process of the job is gone.
      killCgroup(ws.id); removeCgroup(ws.id);
      ws.busy = false;
    }
  }

  #supervise(ws, args, limits, signal, check) {
    return new Promise((done) => {
      const started = process.hrtime.bigint(); const ms = () => Number((process.hrtime.bigint() - started) / 1000000n);
      const child = spawn(this.#bin.jail, args, { env: {}, cwd: '/', stdio: ['ignore', 'pipe', 'pipe', 'pipe'] });
      const out = { stdout: [], stderr: [] }; const size = { stdout: 0, stderr: 0 }; let status = ''; let stop = null; let cpuPeak = 0;
      const kill = (why) => {
        if (stop) return;
        stop = why;
        try { killCgroup(ws.id); } catch { stop = { status: 'refused', code: 'process_cleanup_failed' }; }
        child.kill('SIGKILL');
      };
      for (const k of ['stdout', 'stderr']) child.stdio[k === 'stdout' ? 1 : 2].on('data', (b) => {
        const room = limits.output_bytes - size[k]; size[k] += b.length;
        if (room > 0) out[k].push(b.subarray(0, room));
        if (size[k] > limits.output_bytes) kill({ status: 'limit', code: 'output_limit' });
      });
      child.stdio[3].on('data', (b) => { if (status.length < 4096) status += b.toString('latin1'); });
      const wall = setTimeout(() => kill({ status: 'limit', code: 'wall_limit' }), limits.wall_ms);
      const poll = setInterval(() => {
        const cpu = cgroupUsage(ws.id).cpu_ms;
        if (cpu !== null) cpuPeak = Math.max(cpuPeak, cpu);
        if (cpu === null || cpu > limits.cpu_ms) return kill({ status: 'limit', code: cpu === null ? 'cpu_usage_unreadable' : 'cpu_limit' });
        const c = check?.();
        if (c && !c.ok) kill({ status: 'cancelled', code: c.code });
      }, 50);
      const abort = () => kill({ status: 'cancelled', code: 'aborted' });
      signal?.addEventListener('abort', abort, { once: true });
      if (signal?.aborted) abort();
      child.on('error', () => { stop ??= { status: 'refused', code: 'jail_spawn_failed' }; });
      // 'close' waits for the output pipes, which a surviving process could hold
      // open. Kill whatever is left as soon as the jail itself has ended.
      child.on('exit', () => { try { killCgroup(ws.id); } catch { stop = { status: 'refused', code: 'process_cleanup_failed' }; } });
      child.on('close', () => {
        clearTimeout(wall); clearInterval(poll); signal?.removeEventListener('abort', abort);
        const usage = cgroupUsage(ws.id);
        const lines = status.trim().split('\n');
        const failed = /^setup-failed (\S+) (\d+)$/.exec(lines.find((l) => l.startsWith('setup-failed')) ?? '');
        const ended = lines[0] === 'ready - 0' ? /^exit (code|signal) (\d+)$/.exec(lines[1] ?? '') : null;
        let verdict;
        if (stop) verdict = stop;
        else if (failed) verdict = { status: 'refused', code: 'setup_failed', detail: `${failed[1]}:${failed[2]}` };
        else if (usage.oom_kills > 0) verdict = { status: 'limit', code: 'memory_limit' };
        else if (usage.cpu_ms !== null && usage.cpu_ms > limits.cpu_ms) verdict = { status: 'limit', code: 'cpu_limit' };
        else if (!ended) verdict = { status: 'refused', code: 'no_exit_report' };
        else verdict = { status: 'completed', code: null, exit_code: ended[1] === 'code' ? Number(ended[2]) : null, exit_signal: ended[1] === 'signal' ? Number(ended[2]) : null };
        done({ ...verdict, stdout: Buffer.concat(out.stdout).toString('utf8'), stderr: Buffer.concat(out.stderr).toString('utf8'),
          usage: { wall_ms: ms(), cpu_ms: Math.round(Math.max(cpuPeak, usage.cpu_ms ?? 0)), cpu_throttled: usage.cpu_throttled, memory_peak_bytes: usage.memory_peak, output_bytes: size.stdout + size.stderr }, limits });
      });
    });
  }

  #result(ws, r) {
    return { schema: 'dsi.sandbox-result.v1', status: 'refused', code: null, detail: null, exit_code: null, exit_signal: null, stdout: '', stderr: '', usage: null, limits: null, ...r,
      ok: r.status === 'completed' && r.exit_code === 0, runner_digest: digest(this.#id), base_sha: ws.sha, base_digest: ws.base_digest, run: ws.runs };
  }

  /** Pin for the broker's tool registry: any change to the runner changes it. */
  toolPin() { return { version: '1', digest: digest(this.#id) }; }

  /** The part of a result that may be stored: no output text, only digests. */
  static receipt(r) {
    const { stdout, stderr, detail: _, ...rest } = r;
    return { ...rest, stdout_digest: sha256(stdout), stderr_digest: sha256(stderr) };
  }
}

/** Atomic private write used for qualification receipts. */
export function saveReceipt(path, value) {
  const tmp = `${path}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(value, null, 2)}\n`, { mode: 0o600, flag: 'wx' }); renameSync(tmp, path);
}
