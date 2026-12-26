import assert from 'node:assert/strict';
import { chmodSync, existsSync, linkSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { signDecision } from '../../policy/capabilities/approval.mjs';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { createBackup, removePartials } from '../../ops/runbooks/backup.mjs';
import { main } from '../../ops/runbooks/dsi-ops.mjs';
import { partition, putEvidence, readEvidence } from '../../ops/runbooks/evidence-store.mjs';
import { emergencyStop } from '../../ops/runbooks/emergency.mjs';
import { evidence, people, utc } from '../../ops/runbooks/synthetic.mjs';

const REV = 'a'.repeat(40);
function place(t) {
  const root = mkdtempSync(join(tmpdir(), 'dsi-ops-')); t.after(() => rmSync(root, { recursive: true, force: true }));
  const at = (...p) => join(root, ...p);
  const run = async (...argv) => { let text = ''; const exit = await main(argv, (s) => { text += s; }); return { exit, ...JSON.parse(text) }; };
  const state = ['--authority', at('authority'), '--anchor', at('anchor')];
  return { root, at, run, state };
}

test('operator path: init, revoke, back up, lose everything, restore, resume', async (t) => {
  const { at, run, state } = place(t); const knowledge = at('knowledge');
  assert.equal((await run('init', ...state)).exit, 0);
  putEvidence(knowledge, evidence('claim.kept')); putEvidence(knowledge, evidence('claim.gone'));
  const b = await run('backup', '--out', at('backup'), '--anchor', at('anchor'), '--revision', REV, '--store', `authority:authority=${at('authority')}`, '--store', `knowledge:evidence=${knowledge}`, '--rebuild', 'code-index');
  assert.equal(b.exit, 0);
  assert.deepEqual((await run('verify', '--backup', at('backup'))).rebuild, ['code-index']);
  assert.equal((await run('revoke', ...state, '--kind', 'record', '--id', 'claim.gone', '--by', 'owner', '--reason', 'withdrawn')).exit, 0);
  rmSync(at('authority'), { recursive: true }); rmSync(knowledge, { recursive: true });

  const r = await run('restore', '--backup', at('backup'), '--to', at('restored'), '--anchor', at('anchor'));
  assert.deepEqual([r.exit, r.withheld.knowledge, r.halted], [0, 1, true]);
  assert.deepEqual([...readEvidence(at('restored/knowledge')).keys()], ['claim.kept']);
  const now = ['--authority', at('restored/authority'), '--anchor', at('anchor')];
  assert.equal((await run('status', ...now)).halted, true);

  const who = people(); const ask = await run('resume-request', ...now); const t0 = Date.now();
  const decision = (epoch) => signDecision({ schema: 'dsi.decision.v1', id: 'approval.resume', kind: 'human-approval', subject: ask.subject, outcome: 'allow', reason: 'restore_checked', decided_by: { id: 'owner', role: 'human-owner', kind: 'human' }, policy_digest: ask.policy_digest, evidence_ids: [], decided_at: utc(t0), expires_at: utc(t0 + 60_000) }, epoch, who.ownerKey);
  writeFileSync(at('people.json'), JSON.stringify(who.principals)); const args = ['resume', ...now, '--principals', at('people.json'), '--decision', at('decision.json')];
  writeFileSync(at('decision.json'), JSON.stringify(decision(ask.epoch + 1)));
  assert.deepEqual([(await run(...args)).code], ['approval_stale_epoch']);
  writeFileSync(at('decision.json'), JSON.stringify(decision(ask.epoch)));
  assert.equal((await run(...args)).exit, 0);
  assert.equal((await run('status', ...now)).halted, false);
  assert.equal((await run(...args)).exit, 3, 'a signature resumes once');
});

test('operator errors use the shared exit codes and keep paths out', async (t) => {
  const { at, run, state } = place(t);
  assert.equal((await run('nonsense')).exit, 2); assert.equal((await run('status')).exit, 2); assert.equal((await run('status', '--unknown', 'x')).exit, 2);
  const missing = await run('status', ...state);
  assert.deepEqual([missing.exit, missing.error], [6, 'authority_missing']); assert.equal(JSON.stringify(missing).includes(at('')), false);
  assert.equal((await run('restore', '--backup', at('x'), '--to', at('y'), '--anchor', at('z'))).error, 'anchor_missing');
  assert.equal((await run('isolation', '--runner', at('runner'))).exit, 6, 'without a statement about the VM there is no qualification');
  assert.equal((await run('drill', '--only', 'toString')).exit, 2);
});

test('a backup never takes the anchor, a key store, a link or itself', async (t) => {
  const { at, run, state } = place(t); await run('init', ...state);
  mkdirSync(at('files')); writeFileSync(at('files/a'), 'a'); const base = { anchorDir: at('anchor'), revision: REV, out: at('b') };
  const refused = (over, code) => { assert.throws(() => createBackup({ ...base, ...over }), { code }, code); assert.equal(existsSync(at('b')), false); };
  const files = (over = {}) => [{ name: 'files', kind: 'files', dir: at('files'), ...over }];
  refused({ stores: files({ dir: at('') }) }, 'floor_inside_store');
  refused({ stores: files(), floors: [at('files/watermark.json')] }, 'floor_inside_store');
  // The task store of #16 keeps its anchor among the receipts. No --floor option is needed to notice it.
  for (const n of ['tasks.anchor.json', 'watermark.json']) { mkdirSync(at('files/sub'), { recursive: true }); writeFileSync(at('files/sub', n), '{}'); refused({ stores: files() }, 'floor_inside_store'); rmSync(at('files/sub'), { recursive: true }); }
  for (const name of ['anchor', 'release-keys', 'blind', 'watermarks', 'secrets-1']) refused({ stores: files({ name }) }, 'store_must_not_be_backed_up');
  refused({ stores: files(), out: at('anchor/b') }, 'backup_beside_anchor'); refused({ stores: files(), revision: 'main' }, 'revision_not_pinned');
  symlinkSync('/etc/passwd', at('files/l')); refused({ stores: files() }, 'backup_special_file'); rmSync(at('files/l'));
  linkSync(at('files/a'), at('files/h')); refused({ stores: files() }, 'backup_special_file'); rmSync(at('files/h'));
  writeFileSync(at('files/.env'), 'x'); refused({ stores: files() }, 'backup_path_refused');
});

test('the stop throws service switches and reports one that stays enabled', async (t) => {
  const { at } = place(t); const broker = { halt: () => ({ audit_id: 'a' }) }; const stop = (...switches) => emergencyStop({ broker, by: 'owner', reason: 'x', switches, stateDir: at('none') });
  writeFileSync(at('gateway'), 'enabled\n');
  assert.deepEqual((({ ok, switches_thrown }) => ({ ok, switches_thrown }))(await stop(at('gateway'), at('missing'))), { ok: true, switches_thrown: 2 });
  assert.equal(readFileSync(at('gateway'), 'utf8'), 'stopped\n'); assert.equal(existsSync(at('missing')), false);
  mkdirSync(at('odd')); const r = await stop(at('odd')); assert.deepEqual([r.ok, r.switches_thrown], [false, 0]);
});

test('partial directories are removed by exact name only', (t) => {
  const { at } = place(t);
  for (const n of ['r.partial-0123456789ab', 'r.partial-notes', 'r', 'rr.partial-0123456789ab']) mkdirSync(at(n));
  assert.equal(removePartials(at('r')), 1);
  for (const n of ['r.partial-notes', 'r', 'rr.partial-0123456789ab']) assert.ok(existsSync(at(n)), n);
});

test('withheld evidence: missing parents, cycles and candidates', () => {
  const rights = { isRevoked: () => false }; const all = (...r) => new Map(r.map((x) => [x.id, x]));
  const p = partition(all(evidence('a.one'), evidence('a.two', { parents: ['a.lost'] }), evidence('a.three', { parents: ['a.four'] }), evidence('a.four', { parents: ['a.three', 'a.five'] }), evidence('a.five', { admission: 'candidate' })), rights);
  assert.deepEqual(p.usable.map((r) => r.id), ['a.one']); assert.equal(p.withheld.get('a.three'), 'depends_on_withheld');
});

test('the runbooks name only commands and drills that exist', async () => {
  const text = readFileSync(new URL('../../ops/runbooks/README.md', import.meta.url), 'utf8') + readFileSync(new URL('../../ops/runbooks/INCIDENT.md', import.meta.url), 'utf8');
  const used = new Set([...text.matchAll(/dsi-ops\.mjs ([a-z-]+)/g)].map((m) => m[1])); assert.ok(used.size >= 9);
  for (const name of used) { let out = ''; await main([name, '--unknown'], (s) => { out += s; }); assert.doesNotMatch(out, /commands:/, name); }
});

test('stop: works on running processes also when the authority cannot be opened', { timeout: 60_000 }, async (t) => {
  const { at, run, state } = place(t); await run('init', ...state); const a = openAuthority({ dir: at('authority'), anchorDir: at('anchor') }); t.after(() => a.close());
  assert.equal(a.stopping(), false); chmodSync(at('authority'), 0o750);
  const r = await run('stop', ...state, '--by', 'owner', '--reason', 'drill', '--runner', at('none')); assert.deepEqual([r.ok, r.halted, r.announced, r.authority], [false, false, true, 'authority_permissions']);
  assert.equal(a.stopping(), true, 'a process that was already open refuses from now on'); assert.throws(() => a.tx(() => {}), { code: 'halted' });
  chmodSync(at('authority'), 0o700); const again = await run('stop', ...state, '--by', 'owner', '--reason', 'drill', '--runner', at('none')); assert.deepEqual([again.halted, a.stopping(), a.meta().halted], [true, false, 1]);
});

test('restore: plain files need a check or an explicit word, and unfinished writes do not come back', async (t) => {
  const { at, run, state } = place(t); await run('init', ...state); mkdirSync(at('notes')); writeFileSync(at('notes/a'), 'a'); putEvidence(at('knowledge'), evidence('claim.kept')); writeFileSync(at('knowledge/.tmp-0011'), 'withdrawn text');
  assert.throws(() => putEvidence(at('knowledge'), evidence('claim.kept', { admission: 'revoked' })), { code: 'withdraw_with_revoke' });
  await run('backup', '--out', at('backup'), '--anchor', at('anchor'), '--revision', REV, '--store', `authority:authority=${at('authority')}`, '--store', `knowledge:evidence=${at('knowledge')}`, '--store', `notes:files=${at('notes')}`);
  const restore = (...more) => run('restore', '--backup', at('backup'), '--to', at('restored'), '--anchor', at('anchor'), ...more);
  assert.equal((await restore()).error, 'store_needs_a_check'); assert.equal(existsSync(at('restored')), false);
  assert.deepEqual((await restore('--unchecked', 'notes')).unchecked, ['notes']); assert.equal(existsSync(at('restored/knowledge/.tmp-0011')), false);
});
