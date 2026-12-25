// Recovery drills on synthetic state in a temporary directory. Each returns
// what it measured or throws. `node ops/runbooks/dsi-ops.mjs drill` runs all.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { setTimeout as sleep } from 'node:timers/promises';
import { approvalDigest } from '../../policy/capabilities/approval.mjs';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { hostFacts, mountTmpfs, unmountUnder } from '../../src/isolation/host.mjs';
import { openLeasedWorktree } from '../../src/isolation/leased-job.mjs';
import { hostRefusals, prepareRunner, Runner } from '../../src/isolation/runner.mjs';
import { createBackup, removePartials, restoreBackup, verifyBackup } from './backup.mjs';
import { emergencyStop, status } from './emergency.mjs';
import { answerFrom, putEvidence, readEvidence } from './evidence-store.mjs';
import { evidence, open } from './synthetic.mjs';

const REVISION = 'a'.repeat(40);
const code = (fn) => { try { fn(); } catch (e) { return e.code; } return null; };
const timed = async (fn) => { const t = performance.now(); const value = await fn(); return { value, ms: Math.round(performance.now() - t) }; };

function world(root) {
  const dirs = { dir: join(root, 'live/authority'), anchorDir: join(root, 'anchor') }; const store = join(root, 'live/knowledge'); mkdirSync(store, { recursive: true });
  const s = open({ dirs });
  putEvidence(store, evidence('claim.kept')); putEvidence(store, evidence('claim.source')); putEvidence(store, evidence('claim.derived', { parents: ['claim.source'] })); putEvidence(store, evidence('claim.second', { parents: ['claim.derived'] }));
  putEvidence(store, evidence('claim.same-text', { summary: 'Withdrawn by content.' }));
  const stores = [{ name: 'authority', kind: 'authority', dir: dirs.dir }, { name: 'knowledge', kind: 'evidence', dir: store }];
  const backup = (name = 'backup') => createBackup({ stores, derived: ['code-index'], out: join(root, name), anchorDir: dirs.anchorDir, revision: REVISION });
  const restore = (over = {}) => restoreBackup({ backup: join(root, 'backup'), target: join(root, 'restored'), anchorDir: dirs.anchorDir, ...over });
  return { ...s, dirs, store, stores, backup, restore, root };
}
const submission = (w) => {
  const e = w.session('editor', 'documentation-evidence-editor', 'submit', 'task.submit');
  const r = w.request(e, { actor: { id: 'editor', role: 'documentation-evidence-editor', kind: 'model' }, task_id: 'task.submit', purpose: 'submit', operation: 'pr_submit', tool: 'pr-submitter', host: 'github-mock', inputs: [{ digest: 'c'.repeat(64), classification: 'public', bytes: 10 }] });
  const approval = w.approve(r.permission, 'approval.pending');
  return { ...r, approval, permission: { ...r.permission, approval_digest: approvalDigest(approval) } };
};

export const DRILLS = {
  /** Everything local is lost except the anchor. Rights withdrawn after the backup stay withdrawn. */
  async 'lost-state'(root) {
    const w = world(root); const pending = submission(w);
    const writer = w.session('writer', 'python-ml-engineer', 'implement', 'task.write');
    const old = w.broker.acquireLease({ session: writer.session, worktree_id: 'wt-1', base_sha: REVISION, ttl_ms: 600_000 }).lease;
    const saved = await timed(() => w.backup());
    w.broker.revoke({ kind: 'record', id: 'claim.source', by: 'owner', reason: 'withdrawn' });
    w.broker.revoke({ kind: 'record-digest', id: evidence('x', { summary: 'Withdrawn by content.' }).content_digest, by: 'owner', reason: 'withdrawn' });
    w.broker.revoke({ kind: 'actor', id: 'reader', by: 'owner', reason: 'withdrawn' });
    putEvidence(w.store, evidence('claim.after-backup'));
    w.authority.close(); rmSync(join(root, 'live'), { recursive: true });

    const back = await timed(() => w.restore());
    const store = join(root, 'restored/knowledge');
    assert.deepEqual([...readEvidence(store).keys()], ['claim.kept'], 'withdrawn records, and all that depend on them, are gone from disk');
    const r = open({ dirs: { dir: join(root, 'restored/authority'), anchorDir: w.dirs.anchorDir }, who: w.who, create: openAuthority });
    try {
      assert.equal(r.broker.authorize(pending).code, 'halted');
      assert.equal(r.resume().code, 'allowed');
      assert.equal(r.broker.authorize(pending).code, 'session_revoked');
      const again = r.session('editor', 'documentation-evidence-editor', 'submit', 'task.submit');
      assert.equal(r.broker.authorize({ ...pending, session: again.session }).code, 'approval_stale_epoch', 'a pending approval does not survive');
      assert.equal(r.broker.acceptOutput({ session: writer.session, worktree_id: 'wt-1', fencing_token: old.fencing_token }, () => assert.fail('accepted')).decision, 'deny');
      const w2 = r.session('writer', 'python-ml-engineer', 'implement', 'task.write');
      assert.equal(r.broker.acceptOutput({ session: w2.session, worktree_id: 'wt-1', fencing_token: old.fencing_token }, () => assert.fail('accepted')).code, 'lease_not_current');
      assert.ok(r.broker.acquireLease({ session: w2.session, worktree_id: 'wt-1', base_sha: REVISION, ttl_ms: 60_000 }).lease.fencing_token > old.fencing_token);
      assert.equal(r.session('reader', 'repository-analyst', 'answer', 'task.new').code, 'actor_revoked');
      assert.equal(code(() => answerFrom(store, 'claim.source', r.authority)), 'evidence_missing');
      assert.equal(answerFrom(store, 'claim.kept', r.authority).evidence_id, 'claim.kept');
      assert.equal(status(r.authority).audit.ok, true);
      // A withdrawal after the restore works on the next read.
      r.broker.revoke({ kind: 'record', id: 'claim.kept', by: 'owner', reason: 'withdrawn' });
      assert.equal(code(() => answerFrom(store, 'claim.kept', r.authority)), 'evidence_withdrawn');
    } finally { r.authority.close(); }
    return { backup_ms: saved.ms, restore_ms: back.ms, withheld: back.value.withheld.knowledge, lost_audit_entries: back.value.lost_audit_entries };
  },

  async 'corrupt-backup'(root) {
    const w = world(root); w.backup(); const at = join(root, 'backup'); let cases = 0;
    const damage = {
      'one byte': (d) => { const f = join(d, 'stores/authority/authority.sqlite'); const b = readFileSync(f); b[b.length >> 1] ^= 1; writeFileSync(f, b); },
      'missing file': (d) => { const k = join(d, 'stores/knowledge'); rmSync(join(k, readdirSync(k)[0])); },
      'extra file': (d) => writeFileSync(join(d, 'stores/knowledge/extra.json'), '{}'),
      'extra store': (d) => mkdirSync(join(d, 'stores/other')),
      'cut manifest': (d) => writeFileSync(join(d, 'manifest.json'), readFileSync(join(d, 'manifest.json'), 'utf8').slice(0, -5)),
    };
    for (const [name, fn] of Object.entries(damage)) {
      const copy = join(root, `damaged-${cases}`); cpSync(at, copy, { recursive: true }); fn(copy);
      assert.equal(code(() => w.restore({ backup: copy })), 'backup_corrupt', name); cases += 1;
    }
    // A consistent forgery: files and manifest agree, but it was never registered.
    const forged = join(root, 'forged'); cpSync(at, forged, { recursive: true });
    const m = JSON.parse(readFileSync(join(forged, 'manifest.json'), 'utf8')); m.created_at = '2026-01-01T00:00:00.000Z';
    writeFileSync(join(forged, 'manifest.json'), JSON.stringify(m)); assert.ok(verifyBackup(forged));
    assert.equal(code(() => w.restore({ backup: forged })), 'backup_not_registered');
    assert.equal(existsSync(join(root, 'restored')), false); assert.equal(status(w.authority).halted, false, 'the state in use is untouched');
    w.authority.close();
    return { refused: cases + 1 };
  },

  /** An update that changes the schema cannot be undone by running old code on new state. */
  async 'incompatible-schema'(root) {
    const w = world(root); w.backup(); w.authority.close();
    const db = new DatabaseSync(join(w.dirs.dir, 'authority.sqlite')); db.exec('UPDATE meta SET schema_version = 2'); db.close();
    assert.equal(code(() => openAuthority(w.dirs)), 'authority_schema');
    w.backup('newer');
    assert.equal(code(() => w.restore({ backup: join(root, 'newer') })), 'authority_schema');
    const f = join(root, 'newer/manifest.json'); const m = JSON.parse(readFileSync(f, 'utf8')); m.authority_schema = 2; writeFileSync(f, JSON.stringify(m));
    assert.equal(code(() => w.restore({ backup: join(root, 'newer') })), 'backup_schema_unsupported');
    const back = await timed(() => w.restore()); // the rollback: the backup made before the update
    return { rollback_ms: back.ms };
  },

  async 'stale-revocation'(root) {
    const w = world(root); w.backup(); w.authority.close();
    const old = join(root, 'old-anchor'); cpSync(w.dirs.anchorDir, old, { recursive: true }); chmodSync(old, 0o700);
    const a = openAuthority(w.dirs); a.tx(() => a.bumpEpoch()); a.close();
    w.backup('later'); cpSync(join(w.dirs.anchorDir, 'backups.jsonl'), join(old, 'backups.jsonl'));
    assert.equal(code(() => openAuthority({ ...w.dirs, anchorDir: old })), 'anchor_rolled_back');
    assert.equal(code(() => w.restore({ backup: join(root, 'later'), anchorDir: old })), 'anchor_rolled_back');
    assert.equal(code(() => w.restore({ anchorDir: join(root, 'no-anchor') })), 'anchor_missing');
    assert.equal(existsSync(join(root, 'restored')), false);
    return { refused: 3 };
  },

  async 'interrupted-restore'(root) {
    const w = world(root); w.backup(); w.broker.revoke({ kind: 'record', id: 'claim.source', by: 'owner', reason: 'withdrawn' }); w.authority.close();
    const stages = ['copied:authority', 'copied:knowledge', 'recovered', 'before-switch'];
    for (const stage of stages) {
      const crash = Object.assign(new Error('simulated'), { simulatedCrash: true });
      assert.throws(() => w.restore({ faults: (s) => { if (s === stage) throw crash; } }), crash);
      assert.equal(existsSync(join(root, 'restored')), false, stage);
    }
    // Before the anchor moved, the old state still opened. After it, the old state is refused.
    assert.equal(code(() => openAuthority(w.dirs)), 'authority_rolled_back');
    assert.equal(removePartials(join(root, 'restored')), stages.length);
    const back = await timed(() => w.restore());
    assert.deepEqual([...readEvidence(join(root, 'restored/knowledge')).keys()].sort(), ['claim.kept', 'claim.same-text']);
    return { stages: stages.length, restore_ms: back.ms };
  },

  async 'disk-full'(root) {
    if (process.platform !== 'linux' || process.getuid() !== 0) return { not_run: 'needs root on Linux for a small test disk' };
    const small = join(root, 'small'); mkdirSync(small); mountTmpfs(small, { bytes: 65536, inodes: 100, uid: 0, name: 'dsi-drill' });
    try {
      const w = world(root);
      const full = (out) => code(() => createBackup({ stores: w.stores, out, anchorDir: w.dirs.anchorDir, revision: REVISION }));
      assert.equal(full(join(small, 'backup')), 'disk_full'); assert.deepEqual(readdirSync(small), [], 'no half backup is left');
      w.backup();
      assert.equal(code(() => w.restore({ target: join(small, 'restored') })), 'disk_full'); assert.deepEqual(readdirSync(small), []);
      assert.equal(status(w.authority).halted, false);
      w.authority.close();
      // The authority's own disk is full: no decision can be recorded, so nothing is allowed.
      const disk = join(root, 'authority-disk'); mkdirSync(disk); mountTmpfs(disk, { bytes: 1_048_576, inodes: 100, uid: 0, name: 'dsi-drill' });
      const a = open({ dirs: { dir: join(disk, 'authority'), anchorDir: join(root, 'anchor-2') } });
      try { writeFileSync(join(disk, 'fill'), Buffer.alloc(1_048_576)); } catch { /* full, as intended */ }
      assert.equal(a.session('reader', 'repository-analyst', 'answer', 'task.full').code, 'authority_unavailable');
      rmSync(join(disk, 'fill'));
      assert.equal(a.session('reader', 'repository-analyst', 'answer', 'task.full').code, 'allowed');
      a.authority.close();
      return { refused: 3 };
    } finally { unmountUnder(root); }
  },

  async 'kill-switch'(root, disposable) {
    const no = hostRefusals(hostFacts(), disposable); if (no.length) return { not_run: no.join(', ') };
    const { runner, w, job } = await runningJob(root, disposable);
    try {
      const stopped = await emergencyStop({ broker: w.broker, by: 'owner', reason: 'drill', stateDir: join(root, 'runner') });
      const out = await job.running;
      assert.equal(stopped.ok, true); assert.equal(out.ok, false); assert.ok(['cancelled', 'completed', 'refused'].includes(out.status));
      assert.throws(() => job.wt.finish(), /halted/);
      assert.deepEqual(runner.leftovers(), { jobs: [], mounts: [], cgroups: [] });
      const s = status(w.authority); assert.deepEqual([s.halted, s.sessions, s.leases], [true, 0, 0]);
      assert.equal(s.unsettled.grants, 0, 'the stopped job was still metered');
      assert.equal(w.session('writer', 'python-ml-engineer', 'implement', 'task.x').code, 'halted');
      return { stop_ms: stopped.ms, jobs_killed: stopped.jobs_killed };
    } finally { w.authority.close(); runner.close(); }
  },

  /** The stop must end running jobs even when the authority cannot record it. */
  async 'kill-switch-without-authority'(root, disposable) {
    const no = hostRefusals(hostFacts(), disposable); if (no.length) return { not_run: no.join(', ') };
    const { runner, w, job } = await runningJob(root, disposable);
    const stopped = await emergencyStop({ broker: { halt: () => { throw new Error('unusable'); } }, by: 'owner', reason: 'drill', stateDir: join(root, 'runner') });
    await job.running; w.broker.halt({ by: 'owner', reason: 'drill' }); job.wt.abandon();
    assert.deepEqual([stopped.halted, stopped.ok, stopped.jobs_killed], [false, false, 1]);
    w.authority.close(); runner.close();
    return { stop_ms: stopped.ms };
  },

  async 'abandoned-runner'(root, disposable) {
    const no = hostRefusals(hostFacts(), disposable); if (no.length) return { not_run: no.join(', ') };
    const stateDir = join(root, 'runner'); const url = new URL('../../src/isolation/runner.mjs', import.meta.url).href;
    const child = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `
      import { prepareRunner } from ${JSON.stringify(url)};
      const r = await prepareRunner({ stateDir: ${JSON.stringify(stateDir)}, disposable: ${JSON.stringify(disposable)} });
      const ws = r.createWorkspace(${JSON.stringify(repository(root))});
      setTimeout(() => console.log('running'), 300); await r.run(ws, ['/usr/bin/sleep', '60']);`], { stdio: ['ignore', 'pipe', 'ignore'] });
    try {
      await new Promise((ok, bad) => { child.stdout.once('data', ok); child.once('exit', () => bad(new Error('drill supervisor failed'))); });
      child.removeAllListeners('exit'); child.kill('SIGKILL'); await new Promise((ok) => { child.once('close', ok); });
      const r = new Runner(stateDir, hostFacts(), Date.now); assert.equal(r.leftovers().jobs.length, 1);
      const swept = await timed(() => r.sweep()); assert.equal(swept.value.removed.length, 1);
      assert.deepEqual(readdirSync(stateDir), ['jobs']); assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
      return { sweep_ms: swept.ms };
    } finally { child.kill('SIGKILL'); unmountUnder(root); }
  },
};

function repository(root) {
  const repo = join(root, 'repo'); mkdirSync(repo); writeFileSync(join(repo, 'a.txt'), 'a\n');
  const git = (...a) => execFileSync('git', ['-c', 'user.name=synthetic', '-c', 'user.email=synthetic@example.com', '-c', 'commit.gpgsign=false', '-C', repo, ...a], { encoding: 'utf8', stdio: 'pipe' }).trim();
  git('init', '-q', '-b', 'main'); git('add', '-A'); git('commit', '-q', '-m', 'synthetic');
  return { repo, sha: git('rev-parse', 'HEAD') };
}
async function runningJob(root, disposable) {
  const { repo, sha } = repository(root); const runner = await prepareRunner({ stateDir: join(root, 'runner'), disposable });
  const w = open({ dirs: { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') }, tools: { 'sandbox-runner': runner.toolPin() } });
  const s = w.session('writer', 'python-ml-engineer', 'implement', 'task.write');
  const wt = openLeasedWorktree({ broker: w.broker, runner, who: { session: s.session, actor: { id: 'writer', role: 'python-ml-engineer', kind: 'model' }, task_id: 'task.write', purpose: 'implement' }, repo, sha, worktree_id: 'wt-1', ttl_ms: 600_000 });
  const running = wt.execute(['/usr/bin/sleep', '60']); await sleep(300);
  return { runner, w, job: { wt, running } };
}

/** Runs one drill in its own directory. Outcome: passed, failed or not_run. */
export async function runDrill(id, { disposable } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'dsi-drill-'));
  try {
    const { not_run, ...measured } = await DRILLS[id](root, disposable);
    return not_run ? { id, outcome: 'not_run', reason: not_run } : { id, outcome: 'passed', measured };
  } catch (e) { return { id, outcome: 'failed', reason: String(e.stack ?? e).slice(0, 1500) }; } finally { unmountUnder(root); rmSync(root, { recursive: true, force: true }); }
}
