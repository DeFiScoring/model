// More recovery drills: what an old backup must not bring back, and what an
// interruption must not turn into a pass. Synthetic state and keys made per
// run. drills.mjs runs them together with its own.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { generateKeyPairSync } from 'node:crypto';
import { chmodSync, cpSync, existsSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { setTimeout as sleep } from 'node:timers/promises';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { statementFor } from '../../src/authority/decision.mjs';
import { sealStatement } from '../../src/authority/envelope.mjs';
import { Ledger } from '../../src/authority/ledger.mjs';
import { digest } from '../../src/lib/canonical.mjs';
import { hostFacts } from '../../src/isolation/host.mjs';
import { openLeasedWorktree } from '../../src/isolation/leased-job.mjs';
import { hostRefusals, prepareRunner } from '../../src/isolation/runner.mjs';
import { makeCandidate } from '../../src/review/candidate.mjs';
import { verifyCandidate } from '../../src/review/verify.mjs';
import { createBackup, removePartials, restoreBackup } from './backup.mjs';
import { emergencyStop } from './emergency.mjs';
import { putEvidence, readEvidence } from './evidence-store.mjs';
import { known, evidence, open, REPO, repository, utc } from './synthetic.mjs';

const REVISION = 'a'.repeat(40); const DAY = 86_400_000;
const code = (fn) => { try { fn(); } catch (e) { return e.code; } return null; };
const timed = async (fn) => { const t = performance.now(); const value = await fn(); return { value, ms: Math.round(performance.now() - t) }; };
const signerKey = () => { const k = generateKeyPairSync('ed25519'); return { privateKey: k.privateKey, x: k.publicKey.export({ format: 'jwk' }).x, pem: k.publicKey.export({ type: 'spki', format: 'pem' }) }; };

/** Two reviewers with one key each, and a host that acts. */
function trustPolicy(keys, epoch = 1, over = {}) {
  const who = (identity, kind, role) => ({ identity, kind, roles: [role], status: 'active' }); const from = utc(Date.now() - DAY); const to = utc(Date.now() + DAY);
  return {
    schema: 'dsi.trust-policy.v1', epoch, environment: 'test',
    principals: { ada: who('ada', 'human', 'human-owner'), ben: who('ben', 'human', 'human-owner'), writer: who('writer', 'model', 'python-ml-engineer'), host: who('host', 'tool', 'lead-orchestrator') },
    issuers: Object.fromEntries(['ada', 'ben'].map((id) => [`issuer-${id}`, { principals: [id], audiences: ['knowledge', 'authority'], keys: [{ keyid: `key-${id}`, public_key: keys[id].x, not_before: from, not_after: to, status: 'active', ...over[id] }] }])),
    operations: Object.fromEntries(['knowledge_admit', 'trust_policy_update'].map((o) => [o, { reviewer_roles: ['human-owner'], purposes: ['delivery'], max_age_ms: 3_600_000, max_run_ms: 60_000 }])),
  };
}
const context = { purpose: 'delivery', actor: 'host', task_id: 'task.drill', issue: 31, repo: REPO, revision: REVISION, authors: ['writer'] };
const admission = (name) => ({ operation: 'knowledge_admit', audience: 'knowledge', ...context, input_digest: digest(`drill ${name}`), patch_digest: null, subject: { kind: 'evidence', digest: digest(`drill ${name}`) } });
let n = 0;
const sign = (ledger, keys, by, request) => {
  n += 1; const now = Date.now();
  const decision = { schema: 'dsi.decision.v1', id: `decision.drill-${n}`, kind: 'human-approval', outcome: 'allow', reason: 'synthetic_drill', decided_by: { id: by, role: 'human-owner', kind: 'human' }, evidence_ids: [], decided_at: utc(now - 1000), expires_at: utc(now + 1_800_000) };
  return sealStatement(statementFor(request, { issuer: `issuer-${by}`, trust: ledger.trust, authority_epoch: ledger.authority.meta().epoch, decision }), { keyid: `key-${by}`, privateKey: keys[by].privateKey });
};

/** One restore at one size. Returns the time and what came back, and what must not have. */
async function restoreAtSize(root, records, entries) {
  const dirs = { dir: join(root, 'live/authority'), anchorDir: join(root, 'anchor') }; const store = join(root, 'live/knowledge'); mkdirSync(store, { recursive: true });
  const s = open({ dirs }); for (let i = 0; i < records; i += 1) putEvidence(store, evidence(`claim.n${i}`));
  s.authority.tx((at) => { for (let i = 0; i < entries; i += 1) s.authority.audit({ at, event: 'synthetic', code: 'allowed' }); });
  const kept = s.authority.floor().audit_seq;
  const saved = await timed(() => createBackup({ stores: [{ name: 'authority', kind: 'authority', dir: dirs.dir }, { name: 'knowledge', kind: 'evidence', dir: store }], out: join(root, 'backup'), anchorDir: dirs.anchorDir, revision: REVISION }));
  const gone = Math.ceil(records / 10); for (let i = 0; i < gone; i += 1) s.broker.revoke({ kind: 'record', id: `claim.n${i}`, by: 'owner', reason: 'withdrawn' });
  s.authority.close();
  const back = await timed(() => restoreBackup({ backup: join(root, 'backup'), target: join(root, 'restored'), anchorDir: dirs.anchorDir }));
  const got = readEvidence(join(root, 'restored/knowledge')); const a = openAuthority({ dir: join(root, 'restored/authority'), anchorDir: dirs.anchorDir });
  const checked = await timed(() => a.verifyAudit()); const audit = checked.value; const seen = a.get('SELECT COUNT(*) n FROM audit').n; a.close();
  assert.equal(got.size, records - gone, 'every record that is still allowed came back'); assert.ok([...got.keys()].every((id) => Number(id.slice('claim.n'.length)) >= gone));
  // The recovery itself adds one entry. The entries after the backup are counted as lost.
  assert.equal(audit.ok, true); assert.deepEqual([seen, audit.gaps, back.value.lost_audit_entries], [kept + 1, [{ after: kept, lost: gone }], gone]);
  return { records, audit_entries: entries, bytes: saved.value.bytes, backup_ms: saved.ms, restore_ms: back.ms, audit_check_ms: checked.ms, records_expected: records - gone, records_restored: got.size, withdrawn_and_absent: gone };
}

export const AUTHORITY_DRILLS = {
  /** The backup is older than every change of rights. None of the old rights may work again. */
  async 'outdated-permissions'(root) {
    const keys = { ada: signerKey(), ben: signerKey() }; const dirs = { dir: join(root, 'live/authority'), anchorDir: join(root, 'anchor') };
    const w = open({ dirs }); const first = trustPolicy(keys); const ledger = Ledger.install({ authority: w.authority, policy: first });
    let effects = 0; const effect = { scope: 'simulated', perform: () => { effects += 1; return { effects }; } };
    const unused = sign(ledger, keys, 'ada', admission('unused')); const early = sign(ledger, keys, 'ada', admission('early'));
    assert.equal((await ledger.run(early, admission('early'), effect)).status, 'done');
    const writer = w.session('writer', 'python-ml-engineer', 'implement', 'task.write');
    const held = w.broker.acquireLease({ session: writer.session, worktree_id: 'wt-1', base_sha: REVISION, ttl_ms: 600_000 }).lease;
    createBackup({ stores: [{ name: 'authority', kind: 'authority', dir: dirs.dir }], out: join(root, 'backup'), anchorDir: dirs.anchorDir, revision: REVISION });

    // After the backup: an approval is used, a reviewer leaves, a key is withdrawn by a new policy, an operation is cut off.
    const late = sign(ledger, keys, 'ada', admission('late')); assert.equal((await ledger.run(late, admission('late'), effect)).status, 'done');
    w.broker.revoke({ kind: 'actor', id: 'ben', by: 'owner', reason: 'left' });
    const second = trustPolicy(keys, 2, { ben: { status: 'withdrawn' } });
    assert.equal(ledger.adoptPolicy(second, sign(ledger, keys, 'ada', ledger.policyUpdate(second, context)), context).status, 'done');
    const cut = sign(ledger, keys, 'ada', admission('cut')); assert.equal(ledger.begin(cut, admission('cut')).status, 'started');
    const known = w.authority.get('SELECT COUNT(*) n FROM anchor.operations').n; w.authority.close();

    const back = await timed(() => restoreBackup({ backup: join(root, 'backup'), target: join(root, 'restored'), anchorDir: dirs.anchorDir }));
    const r = open({ dirs: { dir: join(root, 'restored/authority'), anchorDir: dirs.anchorDir }, who: w.who, create: openAuthority });
    try {
      assert.equal(code(() => new Ledger({ authority: r.authority, policy: first })), 'trust_policy_not_current', 'the policy from the time of the backup');
      const l = new Ledger({ authority: r.authority, policy: second }); const run = async (e, name) => { const x = await l.run(e, admission(name), effect); return x.code ?? x.status; };
      assert.equal(await run(unused, 'unused'), 'halted'); assert.equal(r.resume().code, 'allowed');
      assert.deepEqual([await run(unused, 'unused'), await run(early, 'early'), await run(late, 'late'), await run(cut, 'cut')], ['trust_policy_changed', 'trust_policy_changed', 'trust_policy_changed', 'authority_epoch_changed']);
      assert.equal(await run(sign(l, keys, 'ben', admission('new')), 'new'), 'key_withdrawn');
      // New signatures for old effects find the records, which the backup never held.
      assert.deepEqual([await run(sign(l, keys, 'ada', admission('early')), 'early'), await run(sign(l, keys, 'ada', admission('late')), 'late'), await run(sign(l, keys, 'ada', admission('cut')), 'cut')], ['already_done', 'already_done', 'in_progress']);
      assert.equal(effects, 2, 'nothing ran again');
      const again = r.session('writer', 'python-ml-engineer', 'implement', 'task.write');
      assert.equal(r.broker.acceptOutput({ session: again.session, worktree_id: 'wt-1', fencing_token: held.fencing_token }, () => assert.fail('accepted')).code, 'lease_not_current');
      const after = r.authority.get('SELECT COUNT(*) n FROM anchor.operations').n; assert.equal(after, known);
      assert.equal(l.verifyAudit().ok, true);
      return { restore_ms: back.ms, operations_known_before: known, operations_known_after: after, effects_repeated: 0 };
    } finally { r.authority.close(); }
  },

  /** The restored audit ends before the anchor's mark. The gap is counted, and nobody can shrink or hide it. */
  async 'stale-audit-watermark'(root) {
    const dirs = { dir: join(root, 'live/authority'), anchorDir: join(root, 'anchor') }; const w = open({ dirs });
    const write = (count) => w.authority.tx((at) => { for (let i = 0; i < count; i += 1) w.authority.audit({ at, event: 'synthetic', code: 'allowed' }); });
    write(700); createBackup({ stores: [{ name: 'authority', kind: 'authority', dir: dirs.dir }], out: join(root, 'backup'), anchorDir: dirs.anchorDir, revision: REVISION }); write(41); w.authority.close();
    // Putting the old file back by hand is refused outright.
    const byHand = join(root, 'by-hand'); cpSync(join(root, 'backup/stores/authority'), byHand, { recursive: true }); chmodSync(byHand, 0o700);
    assert.equal(code(() => openAuthority({ dir: byHand, anchorDir: dirs.anchorDir })), 'authority_rolled_back');
    const out = restoreBackup({ backup: join(root, 'backup'), target: join(root, 'restored'), anchorDir: dirs.anchorDir }); assert.equal(out.lost_audit_entries, 41);
    const at = { dir: join(root, 'restored/authority'), anchorDir: dirs.anchorDir };
    const look = () => { const a = openAuthority(at); try { return a.verifyAudit(); } finally { a.close(); } };
    assert.deepEqual(look(), { ok: true, length: 742, gaps: [{ after: 700, lost: 41 }] });
    const edit = (sql) => { const db = new DatabaseSync(join(at.dir, 'authority.sqlite')); db.exec(sql); db.close(); };
    edit('CREATE TABLE keep AS SELECT * FROM audit'); let refused = 0;
    for (const sql of ["UPDATE audit SET body = replace(body, ':41,', ':40,') WHERE seq = 742", 'DELETE FROM audit WHERE seq = 742', 'UPDATE audit SET seq = 701 WHERE seq = 742', 'DELETE FROM audit WHERE seq = 700']) {
      edit(sql); assert.equal(look().ok, false, sql); refused += 1; edit('DELETE FROM audit; INSERT INTO audit SELECT * FROM keep');
    }
    assert.equal(look().ok, true);
    return { lost_and_counted: 41, manipulations_found: refused };
  },

  /** The restoring process is killed for real, not only stopped by an exception. */
  async 'killed-restore'(root) {
    const dirs = { dir: join(root, 'live/authority'), anchorDir: join(root, 'anchor') }; const store = join(root, 'live/knowledge'); mkdirSync(store, { recursive: true });
    const w = open({ dirs }); putEvidence(store, evidence('claim.kept')); putEvidence(store, evidence('claim.gone'));
    createBackup({ stores: [{ name: 'authority', kind: 'authority', dir: dirs.dir }, { name: 'knowledge', kind: 'evidence', dir: store }], out: join(root, 'backup'), anchorDir: dirs.anchorDir, revision: REVISION });
    w.broker.revoke({ kind: 'record', id: 'claim.gone', by: 'owner', reason: 'withdrawn' }); w.authority.close();
    const args = { backup: join(root, 'backup'), target: join(root, 'restored'), anchorDir: dirs.anchorDir }; const url = new URL('./backup.mjs', import.meta.url).href;
    const stages = ['copied:authority', 'copied:knowledge', 'recovered', 'before-switch'];
    for (const stage of stages) {
      const child = spawn(process.execPath, ['--no-warnings', '--input-type=module', '-e', `import { restoreBackup } from ${JSON.stringify(url)}; restoreBackup({ ...${JSON.stringify(args)}, faults: (s) => { if (s === ${JSON.stringify(stage)}) process.kill(process.pid, 'SIGKILL'); } });`], { stdio: 'ignore' });
      assert.equal(await new Promise((ok) => { child.once('close', (_c, signal) => ok(signal)); }), 'SIGKILL', stage); assert.equal(existsSync(args.target), false, stage);
    }
    assert.equal(removePartials(args.target), stages.length);
    const back = await timed(() => restoreBackup(args));
    assert.deepEqual([...readEvidence(join(root, 'restored/knowledge')).keys()], ['claim.kept']);
    const a = openAuthority({ dir: join(root, 'restored/authority'), anchorDir: dirs.anchorDir }); assert.deepEqual([a.meta().halted, a.verifyAudit().ok], [1, true]); a.close();
    return { killed_at: stages.length, restore_ms: back.ms };
  },

  /** Time and completeness at two sizes, so that growth is visible. */
  async 'restore-at-size'(root) {
    const sizes = []; for (const [name, records, entries] of [['small', 50, 1000], ['large', 1000, 50_000]]) { const at = join(root, name); mkdirSync(at); sizes.push(await restoreAtSize(at, records, entries)); }
    return { sizes };
  },

  /** A writer's lease runs out while its job runs. The job ends and its output is not taken. */
  async 'expired-lease'(root, disposable) {
    const no = hostRefusals(hostFacts(), disposable); if (no.length) return { not_run: no.join(', ') };
    const { repo, sha } = repository(root, { 'src/a.mjs': 'export const v = 1;\n' }); const runner = await prepareRunner({ stateDir: join(root, 'runner'), disposable });
    let ahead = 0; const now = () => Date.now() + ahead; // time passes when the drill says so, however busy the host is
    const w = open({ now, dirs: { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') }, tools: { 'sandbox-runner': runner.toolPin() } });
    try {
      const s = w.session('writer', 'python-ml-engineer', 'implement', 'task.write'); const who = { session: s.session, actor: { id: 'writer', role: 'python-ml-engineer', kind: 'model' }, task_id: 'task.write', purpose: 'implement' };
      const wt = openLeasedWorktree({ broker: w.broker, runner, who, repo, sha, worktree_id: 'wt-1', ttl_ms: 20_000, now });
      const running = wt.execute(['/usr/bin/sleep', '25']); await sleep(300); ahead = 20_001;
      const ran = await timed(() => running);
      assert.equal(ran.value.ok, false); assert.equal(ran.value.status, 'cancelled'); assert.ok(ran.ms < 10_000, `ended after ${ran.ms} ms`);
      assert.throws(() => wt.finish(), /lease_not_current/);
      assert.deepEqual(runner.leftovers(), { jobs: [], mounts: [], cgroups: [] });
      return { job_ended_after_ms: ran.ms };
    } finally { w.authority.close(); runner.close(); }
  },

  /** Everything is stopped while a verifier runs a patch. That must never look like a pass. */
  async 'stop-during-verification'(root, disposable) {
    const no = hostRefusals(hostFacts(), disposable); if (no.length) return { not_run: no.join(', ') };
    const { repo, sha } = repository(root, { 'src/a.mjs': 'export const v = 1;\n' }); const runner = await prepareRunner({ stateDir: join(root, 'runner'), disposable });
    const w = open({ dirs: { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') }, tools: { 'sandbox-runner': runner.toolPin() } });
    try {
      const s = w.session('verifier', 'independent-code-reviewer', 'review', 'task.patch'); const mark = 'synthetic-drill-marker'; const now = utc(Date.now());
      const task = {
        schema: 'dsi.task.v1', id: 'task.patch', parent: null, title: 'Drill', goal: 'Change one file', profile: 'python-ml-engineer', mode: 'write', state: 'scoped', target: { repo: REPO, base_sha: sha }, scope: { read: ['src/'], write: ['src/'], exclude: [] },
        depends_on: [], evidence_ids: [], missing_evidence: [], budget: { max_steps: 10, max_wall_ms: 60_000, max_tokens: 0, max_files: 1, max_changed_lines: 10 }, lease: null, checkpoint: null, terminal_reason: null, created_at: now, updated_at: now,
      };
      const plan = { id: 'plan.drill', canary: mark, repeats: 2, files: [{ path: '.dsi-verify/slow.mjs', content: `// ${mark}\nimport { v } from '../src/a.mjs';\nsetTimeout(() => console.log(v), 5000);\n` }], cases: [{ id: 'slow', kind: 'regression', argv: ['/usr/bin/node', '/work/.dsi-verify/slow.mjs'], required: true, expect: { exit_code: 0, stdout: '2\n' } }] };
      const running = verifyCandidate({
        task, candidate: makeCandidate({ repo: REPO, base_sha: sha, files: [{ path: 'src/a.mjs', mode: '100644', content: 'export const v = 2;\n' }] }), author: { id: 'writer', role: 'python-ml-engineer', kind: 'model' }, plan, repoDir: repo, broker: w.broker, epoch: w.authority.meta().epoch, runner,
        privateKey: signerKey().privateKey, identityOf: known('writer', 'verifier'), who: { session: s.session, actor: { id: 'verifier', role: 'independent-code-reviewer', kind: 'tool' }, task_id: 'task.patch', purpose: 'review' },
      }).then((r) => r.envelope.receipt.result, (e) => e.code);
      await sleep(700); const stopped = await emergencyStop({ broker: w.broker, by: 'owner', reason: 'drill', stateDir: join(root, 'runner') });
      const outcome = await running;
      assert.equal(stopped.ok, true); assert.equal(stopped.jobs_killed, 1); assert.equal(outcome, 'broker_denied', 'no receipt at all');
      assert.deepEqual(runner.leftovers(), { jobs: [], mounts: [], cgroups: [] });
      return { stop_ms: stopped.ms, first_kill_ms: stopped.first_kill_ms, verification_ended_with: outcome };
    } finally { w.authority.close(); runner.close(); }
  },
};
