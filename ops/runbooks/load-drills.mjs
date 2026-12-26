// Drills in which something else happens at the wrong moment: a withdrawal or
// a full disk during a restore, a stop under load, a clock that ran ahead.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { hostFacts, mountTmpfs, unmountUnder } from '../../src/isolation/host.mjs';
import { openLeasedWorktree } from '../../src/isolation/leased-job.mjs';
import { hostRefusals, prepareRunner } from '../../src/isolation/runner.mjs';
import { createBackup, restoreBackup } from './backup.mjs';
import { emergencyStop, status } from './emergency.mjs';
import { putEvidence, readEvidence } from './evidence-store.mjs';
import { evidence, open, people, repository, utc } from './synthetic.mjs';

const REVISION = 'a'.repeat(40); const YEAR = 365 * 86_400_000;
const code = (fn) => { try { fn(); } catch (e) { return e.code; } return null; };
const STAGES = ['copied:authority', 'copied:knowledge', 'recovered', 'before-switch'];

function saved(root, options = {}) {
  mkdirSync(root, { recursive: true }); const dirs = { dir: join(root, 'live/authority'), anchorDir: join(root, 'anchor') }; const store = join(root, 'live/knowledge'); mkdirSync(store, { recursive: true });
  const w = open({ dirs, ...options }); putEvidence(store, evidence('claim.kept')); putEvidence(store, evidence('claim.gone'));
  const backup = () => createBackup({ stores: [{ name: 'authority', kind: 'authority', dir: dirs.dir }, { name: 'knowledge', kind: 'evidence', dir: store }], out: join(root, 'backup'), anchorDir: dirs.anchorDir, revision: REVISION, now: options.now });
  const restore = (over = {}) => restoreBackup({ backup: join(root, 'backup'), target: join(root, 'restored'), anchorDir: dirs.anchorDir, now: options.now, ...over });
  return { w, dirs, backup, restore };
}
const confirmClock = (h, to, id) => h.broker.resetClock(h.human(h.broker.clockBinding(to).subject, id), { to });

export const LOAD_DRILLS = {
  /** Somebody withdraws a record while a restore runs. It is honoured, or the person is told that it did not count. Never neither. */
  async 'withdrawal-during-restore'(root) {
    const seen = {};
    for (const stage of STAGES) {
      const { w, dirs, backup, restore } = saved(join(root, stage.replace(':', '-'))); backup(); let told = null;
      restore({ faults: (s) => { if (s === stage) told = code(() => w.broker.revoke({ kind: 'record', id: 'claim.gone', by: 'owner', reason: 'withdrawn' })); } });
      const kept = [...readEvidence(join(root, stage.replace(':', '-'), 'restored/knowledge')).keys()];
      if (told === null) assert.deepEqual(kept, ['claim.kept'], stage); else assert.equal(told, 'authority_rolled_back', stage);
      seen[stage] = told === null ? 'honoured' : 'refused';
      const a = openAuthority({ dir: join(root, stage.replace(':', '-'), 'restored/authority'), anchorDir: dirs.anchorDir }); assert.deepEqual([a.isRevoked('record', 'claim.gone'), a.meta().halted, a.verifyAudit().ok], [told === null, 1, true]); a.close();
      w.authority.close();
    }
    assert.ok(Object.values(seen).includes('honoured') && Object.values(seen).includes('refused'));
    return { stages: seen };
  },

  /** There was enough space when the restore began, and then there was not. */
  async 'disk-fills-during-restore'(root) {
    if (process.platform !== 'linux' || process.getuid() !== 0) return { not_run: 'needs root on Linux for a small test disk' };
    const { w, restore, backup } = saved(join(root, 'state')); backup(); w.broker.revoke({ kind: 'record', id: 'claim.gone', by: 'owner', reason: 'withdrawn' });
    const small = join(root, 'small'); mkdirSync(small); mountTmpfs(small, { bytes: 4_194_304, inodes: 100, uid: 0, name: 'dsi-drill' }); const target = join(small, 'restored'); const ended = {};
    try {
      for (const stage of STAGES) {
        const fill = () => { try { writeFileSync(join(small, 'fill'), Buffer.alloc(4_194_304)); } catch { /* full, as intended */ } };
        // At the last stage everything is on disk already, and a rename needs no space.
        ended[stage] = code(() => restore({ target, faults: (s) => { if (s === stage) fill(); } })) ?? 'completed'; rmSync(join(small, 'fill'), { force: true });
        if (ended[stage] !== 'completed') { assert.ok(['disk_full', 'authority_unavailable'].includes(ended[stage]), `${stage}: ${ended[stage]}`); assert.deepEqual(readdirSync(small), [], `${stage} leaves nothing behind`); } else break;
      }
      if (!existsSync(target)) restore({ target });
      assert.deepEqual([...readEvidence(join(target, 'knowledge')).keys()], ['claim.kept']);
      return { ended };
    } finally { w.authority.close(); unmountUnder(root); }
  },

  /** The clock ran a year ahead, was used and saved like that, and was then corrected. */
  async 'clock-ran-ahead'(root) {
    const real = Date.now(); let ahead = YEAR; const now = () => real + ahead; const who = people(); who.principals.owner.approves.push('clock_reset');
    const { w, dirs, backup, restore } = saved(root, { now, who }); const old = w.session('reader', 'repository-analyst', 'answer', 'task.old'); assert.equal(old.code, 'allowed'); backup();
    w.broker.revoke({ kind: 'actor', id: 'reader', by: 'owner', reason: 'left' }); w.authority.close(); ahead = 1000;
    restore(); const r = open({ dirs: { dir: join(root, 'restored/authority'), anchorDir: dirs.anchorDir }, who, now, create: openAuthority });
    try {
      assert.ok(status(r.authority, now()).clock_ahead_ms > YEAR - 60_000); assert.equal(r.resume('approval.early').code, 'clock_invalid', 'the restore does not hide the wrong time');
      const to = utc(now()); assert.equal(confirmClock(r, to, 'approval.clock').code, 'allowed'); assert.deepEqual([status(r.authority, now()).clock_ahead_ms, status(r.authority, now()).halted], [0, true]);
      assert.equal(r.resume().code, 'allowed');
      assert.equal(r.session('reader', 'repository-analyst', 'answer', 'task.new').code, 'actor_revoked'); assert.equal(r.session('writer', 'python-ml-engineer', 'implement', 'task.new').code, 'allowed');
      assert.equal(r.authority.verifyAudit().ok, true);
      return { ahead_days: 365, signatures_needed: 2 };
    } finally { r.authority.close(); }
  },

  /** Several jobs with child processes run while other processes write without a pause. Then everything is stopped. */
  async 'stop-under-load'(root, disposable) {
    const no = hostRefusals(hostFacts(), disposable); if (no.length) return { not_run: no.join(', ') };
    const { repo, sha } = repository(root); const stateDir = join(root, 'runner'); const runner = await prepareRunner({ stateDir, disposable }); const dirs = { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') };
    const w = open({ dirs, tools: { 'sandbox-runner': runner.toolPin() } }); const module = new URL('../../policy/capabilities/authority.mjs', import.meta.url).href;
    const writers = Array.from({ length: 3 }, () => spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `import { openAuthority } from ${JSON.stringify(module)}; const a = openAuthority(${JSON.stringify(dirs)}); process.stdout.write('r');
      let n = 0; const step = () => { try { a.tx((now) => a.audit({ at: now, event: 'synthetic', code: 'allowed' })); } catch (e) { if (e.code === 'halted') n += 1; } setImmediate(step); }; step(); process.on('message', () => process.send(n));`], { stdio: ['ignore', 'pipe', 'ignore', 'ipc'] }));
    try {
      await Promise.all(writers.map((p) => new Promise((ok) => { p.stdout.once('data', ok); })));
      const jobs = [1, 2, 3].map((i) => {
        const s = w.session('writer', 'python-ml-engineer', 'implement', `task.w${i}`); const who = { session: s.session, actor: { id: 'writer', role: 'python-ml-engineer', kind: 'model' }, task_id: `task.w${i}`, purpose: 'implement' };
        const wt = openLeasedWorktree({ broker: w.broker, runner, who, repo, sha, worktree_id: `wt-${i}`, ttl_ms: 60_000 }); return { wt, running: wt.execute(['/bin/sh', '-c', 'for i in 1 2 3 4; do /usr/bin/sleep 60 & done; wait']) };
      });
      await sleep(1500); assert.equal(runner.leftovers().cgroups.length, jobs.length, 'all jobs run');
      const stopped = await emergencyStop({ broker: w.broker, by: 'owner', reason: 'drill', stateDir }); const t = performance.now(); const ended = await Promise.all(jobs.map((j) => j.running)); const ended_after_ms = Math.round(stopped.ms + performance.now() - t);
      assert.equal(stopped.ok, true); assert.ok(ended.every((e) => !e.ok)); for (const j of jobs) assert.throws(() => j.wt.finish(), /halted/);
      assert.deepEqual(runner.leftovers(), { jobs: [], mounts: [], cgroups: [] });
      const refused = await Promise.all(writers.map((p) => new Promise((ok) => { p.once('message', ok); p.send('count'); }))); assert.ok(refused.every((n) => n > 0) || w.authority.meta().halted === 1);
      const s = status(w.authority); assert.deepEqual([s.halted, s.stopping, s.sessions, s.leases, s.unsettled.grants, s.audit.ok, s.refusals_not_in_audit], [true, false, 0, 0, 0, true, false]);
      return { jobs: jobs.length, processes_each: 5, busy_writers: writers.length, first_kill_ms: stopped.first_kill_ms, halted_and_killed_ms: stopped.ms, last_job_reported_after_ms: ended_after_ms };
    } finally { await Promise.all(writers.map((p) => new Promise((ok) => { p.once('close', ok); p.kill('SIGKILL'); }))); w.authority.close(); runner.close(); }
  },
};
