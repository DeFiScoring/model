// The services that live beside this module: broker, independent review and
// submission, emergency stop, backup and restore.
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { createBackup, restoreBackup } from '../../ops/runbooks/backup.mjs';
import { emergencyStop } from '../../ops/runbooks/emergency.mjs';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { directKeys, submissionRequest, submitBundle } from '../../src/authority/adapters.mjs';
import { Ledger } from '../../src/authority/ledger.mjs';
import { buildBundle } from '../../src/review/bundle.mjs';
import { MockGitHub } from '../../src/review/mock-github.mjs';
import { digest } from '../../src/lib/canonical.mjs';
import { submissionPermission } from '../../src/review/submit.mjs';
import { SUBMITTER, TOOLS } from '../capabilities/fixtures/broker-harness.mjs';
import { REPO, reviewHarness } from '../review/fixtures/review-harness.mjs';
import { context, D, makeKeys, request, SHA, signer, target, trustPolicy, world } from './fixtures/kit.mjs';

async function submission(t) {
  const h = reviewHarness(t); const c = h.candidate(); const r = await h.verify(c); const parts = h.parts(c, r); const keys = makeKeys();
  const model = (id, roles) => ({ identity: id, kind: 'model', roles, status: 'active' });
  const ledger = Ledger.install({ authority: h.authority, policy: trustPolicy(keys, { principals: { 'agent-a': model('agent-a', ['python-ml-engineer', SUBMITTER]), 'agent-b': model('agent-b', ['independent-code-reviewer']), 'agent-c': model('agent-c', [SUBMITTER]), 'agent-d': model('agent-a', [SUBMITTER]) } }) });
  const broker = new Broker({ authority: h.authority, principals: ledger.trust.brokerPrincipals(), tools: TOOLS, approvals: ledger.brokerApprovals() });
  const github = new MockGitHub({ heads: { [REPO]: { main: h.sha } } }); const approve = signer({ ledger, clock: h.clock, keys });
  const bundle = buildBundle(parts, { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn }); let n = 0;
  const prepare = (o = {}, actor = 'agent-c') => {
    n += 1; const session = broker.openSession({ actor, role: SUBMITTER, purpose: 'submit', task_id: 'task-1', ttl_ms: 600_000 });
    const p = submissionPermission({ bundle, who: { actor: { id: actor, role: SUBMITTER, kind: 'model' }, task_id: 'task-1', purpose: 'submit' }, tool: { name: 'pr-submitter', ...TOOLS['pr-submitter'] }, id: `submit.n${n}`, requested_at: h.utc(h.clock.t), expires_at: h.utc(h.clock.t + 60_000) });
    const envelope = approve(submissionRequest({ bundle, parts, permission: p, issue: 18 }), o);
    return { envelope, permission: { ...p, approval_digest: digest(envelope) }, session: session.session };
  };
  const submit = (s, over = {}) => submitBundle({ ledger, issue: 18, parts, verifiers: h.verifiers, transport: github, broker, now: h.clock.t, ...s, ...over });
  return { h, ledger, broker, github, bundle, parts, prepare, submit, approve };
}

test('submission: one signature covers ledger and broker, once', async (t) => {
  const { h, ledger, broker, github, bundle, parts, prepare, submit } = await submission(t); const s = prepare();
  // The broker alone does not accept it: the ledger has to start the operation first.
  assert.equal(broker.authorize({ permission: s.permission, session: s.session, lease: null, approval: s.envelope }).code, 'approval_mismatch');
  const out = await submit(s);
  assert.deepEqual([out.status, out.result, out.assurance, out.scope, out.qualified], ['done', { status: 'submitted', number: 1 }, 'human-approval', 'simulated', false]);
  assert.equal((await submit(s)).status, 'already_done');
  assert.equal((await submit(prepare())).status, 'already_done', 'another approval for the same bundle');
  const asked = submissionRequest({ bundle, parts, permission: s.permission, issue: 18 });
  assert.equal(ledger.standing(asked), null, 'the evidence report of #18 can rely on it');
  h.authority.announceStop(); assert.equal(ledger.standing(asked), 'halted'); h.authority.endStop(h.authority.stops());
  assert.equal(broker.authorize({ permission: s.permission, session: s.session, lease: null, approval: s.envelope }).decision, 'deny');
  assert.equal(github.pulls.length, 1);
  assert.equal(ledger.verifyAudit().ok, true);
});

test('broker: a started operation covers exactly the permission that was signed', async (t) => {
  const { h, ledger, broker, bundle, parts, prepare } = await submission(t); const s = prepare();
  const ask = (over = {}) => broker.authorize({ permission: { ...s.permission, ...over }, session: s.session, lease: null, approval: s.envelope });
  const { ticket } = ledger.begin(s.envelope, submissionRequest({ bundle, parts, permission: s.permission, issue: 18 }));
  assert.equal(ask({ max_bytes: 1_048_575 }).code, 'approval_mismatch');
  assert.equal(ask({ inputs: [{ ...s.permission.inputs[0], digest: D('other') }] }).code, 'approval_mismatch');
  h.clock.t += 60_000 - 1; assert.equal(ask().decision, 'allow');
  assert.equal(ask({ id: 'submit.again' }).code, 'approval_reused');
  ledger.finish(ticket, 'not_done');
  assert.equal(ask({ id: 'submit.later' }).code, 'approval_mismatch');
});

test('submission: author, verifier, other bundle and lost replies', async (t) => {
  const { ledger, github, prepare, submit } = await submission(t);
  assert.equal((await submit(prepare({ by: 'nobody' }))).code, 'reviewer_unknown');
  assert.equal((await submit(prepare(), { issue: 14 })).code, 'issue_out_of_scope');
  const s = prepare(); const p = { ...s.permission, max_bytes: 5 };
  assert.equal((await submit({ ...s, permission: p })).code, 'subject_changed');
  assert.equal((await submit(s, { transport: { kind: 'mock' } })).code, 'live_transport_disabled');
  github.failNext('createDraft', 'reject');
  assert.deepEqual([(await submit(s)).status, github.pulls.length], ['not_done', 0]);
  assert.equal((await submit(s)).code, 'decision_used');
  github.failNext('createDraft', 'lost_reply');
  const again = await submit(prepare());
  assert.deepEqual([again.status, again.result?.status, github.pulls.length], ['done', 'reconciled', 1]);
  assert.deepEqual(ledger.report().open, []);
});

test('submission: the writer cannot be the submitter', async (t) => {
  const { github, prepare, submit } = await submission(t);
  assert.notEqual((await submit(prepare({}, 'agent-a'))).status, 'done');
  assert.equal(github.pulls.length, 0);
});

test('emergency stop ends authority, also when it was interrupted', async (t) => {
  const w = world(t); const r = request(); const x = target(); const broker = w.broker(); const sw = join(w.root, 'switch'); writeFileSync(sw, 'enabled\n');
  const { ticket } = w.ledger.begin(w.approve(r), r);
  // Interrupted after the halt and before the switches: authority is already gone.
  broker.halt({ by: 'op', reason: 'drill' });
  assert.equal(w.ledger.check(ticket), 'halted');
  const other = request({ input_digest: D('two') });
  assert.equal((await w.ledger.run(w.approve(other), other, x)).code, 'halted');
  // Running it again completes it.
  const done = await emergencyStop({ broker, by: 'op', reason: 'drill', switches: [sw], stateDir: w.root });
  assert.deepEqual([done.halted, done.still_enabled ?? 0, done.switches_thrown], [true, 0, 1]);
  assert.equal(w.ledger.finish(ticket, 'not_done'), 'not_done', 'an outcome can still be recorded');
  // Restart: signed, for this epoch, by a person who does not run it, and once.
  const sign = (o, epoch) => { const b = broker.resumeBinding().subject.digest; return w.approve({ operation: 'authority_resume', audience: 'authority', ...context({ task_id: 'authority.resume' }), input_digest: b, patch_digest: null, subject: { kind: 'permission', digest: b } }, { ...o, ...(epoch ? { epoch } : {}) }); };
  assert.equal(broker.resume(null).code, 'approval_required');
  assert.equal(broker.resume(sign({}, 1)).code, 'approval_mismatch');
  assert.equal(broker.resume(sign({ d: { id: 'decision.other' }, by: 'nobody' })).code, 'approval_mismatch');
  const good = sign({});
  assert.equal(broker.resume(good).decision, 'allow');
  assert.equal(broker.resume(good).decision, 'deny');
  assert.equal((await w.ledger.run(w.approve(other), other, x)).status, 'done');
  assert.equal(x.effects.length, 1);
});

test('restore, twice: used and unused decisions stay dead and nothing repeats', async (t) => {
  const w = world(t); const x = target(); const backup = join(w.root, 'backup');
  createBackup({ stores: [{ name: 'authority', kind: 'authority', dir: w.dirs.dir }], out: backup, anchorDir: w.dirs.anchorDir, revision: SHA, now: w.now });
  // After the backup: one effect, one operation cut off by the loss, one approval never used.
  const r = request(); const e = w.approve(r); const cut = request({ input_digest: D('cut') }); const unused = request({ input_digest: D('unused') }); const eUnused = w.approve(unused);
  assert.equal((await w.ledger.run(e, r, x)).status, 'done');
  w.ledger.begin(w.approve(cut), cut); w.authority.close();
  for (let i = 1; i <= 2; i += 1) {
    const dir = join(w.root, `restored-${i}`);
    assert.equal(restoreBackup({ backup, target: dir, anchorDir: w.dirs.anchorDir, now: w.now }).halted, true);
    const authority = openAuthority({ dir: join(dir, 'authority'), anchorDir: w.dirs.anchorDir, now: w.now }); const ledger = new Ledger({ authority, policy: w.policy });
    const broker = new Broker({ authority, principals: ledger.trust.brokerPrincipals(), tools: {}, approvals: ledger.brokerApprovals({ resume: context({ task_id: 'authority.resume' }) }) });
    const approve = signer({ ledger, clock: w.clock, keys: w.keys }); const id = (n) => ({ d: { id: `decision.r${i}n${n}` } });
    assert.equal((await ledger.run(eUnused, unused, x)).code, 'halted');
    const b = broker.resumeBinding().subject.digest;
    assert.equal(broker.resume(approve({ operation: 'authority_resume', audience: 'authority', ...context({ task_id: 'authority.resume' }), input_digest: b, patch_digest: null, subject: { kind: 'permission', digest: b } }, id(1))).decision, 'allow');
    assert.equal((await ledger.run(e, r, x)).code, 'authority_epoch_changed');
    assert.equal((await ledger.run(eUnused, unused, x)).code, 'authority_epoch_changed');
    // The restored files never knew the effect. The anchor does.
    assert.equal((await ledger.run(approve(r, id(2)), r, x)).status, 'already_done');
    assert.equal((await ledger.run(approve(cut, id(3)), cut, x)).status, 'in_progress');
    assert.equal(x.effects.length, 1);
    const audit = ledger.verifyAudit();
    assert.deepEqual([audit.ok, audit.lost.length], [true, 2], 'the lost audit entries are counted, not hidden');
    authority.close();
  }
});

test('receipt keys come from the same policy', (t) => {
  const w = world(t); const keys = directKeys(w.ledger.trust, w.clock.t);
  assert.deepEqual(Object.keys(keys), ['model-reviewer', 'tool-verifier', 'tool-security'], 'a key that speaks for several people signs no receipt');
  assert.equal(keys['tool-verifier'].public_key, w.keys.tool.pem);
  assert.deepEqual(directKeys(w.ledger.trust, w.clock.t + 31 * 86_400_000), {});
  const { key_id } = keys['tool-verifier']; const b = w.broker(); assert.equal(b.withdrawn('tool-verifier', key_id), false);
  b.revoke({ kind: 'signing-key', id: key_id, by: 'owner-1', reason: 'stolen' }); assert.deepEqual([b.withdrawn('tool-verifier', key_id), b.withdrawn('tool-verifier')], [true, false]);
});

test('submission: the author under a second name does not submit, also when nobody recorded who wrote', async (t) => {
  const s = await submission(t); const out = await s.submit(s.prepare({}, 'agent-d'));
  assert.deepEqual([out.status, out.code, s.github.pulls.length], ['not_done', 'submitter_not_independent', 0]);
});
