// Rights grants, research gaps and the simulated lifecycle behind the
// authority, with the real modules of their owners and test identities.
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { test } from 'node:test';
import { createAdmission, createLifecycleDecisions, createResearch, createRights } from '../../src/authority/adapters.mjs';
import { findGaps } from '../../src/research/gaps.mjs';
import { closureSubject, openQueue } from '../../src/research/queue.mjs';
import { checkGrant } from '../../src/knowledge/release/record.mjs';
import { resolutionSubject, stopSubject } from '../../src/operations/ledger.mjs';
import { setup } from '../operations/kit.mjs';
import { grantFor } from '../knowledge/support/release.mjs';
import { context, utc, world } from './fixtures/kit.mjs';

const ctx = (over = {}) => { const { authors: _a, ...c } = context({ purpose: 'delivery', ...over }); return c; };
const REVIEW = { by: 'model-reviewer', role: 'independent-code-reviewer', kind: 'model' };

test('rights: the reviewer named in a grant signs it, and a withdrawal ends it', async (t) => {
  const w = world(t); const people = { 'Rights Holder': 'owner-2', 'Reviewer One': 'owner-1' };
  const rights = createRights({ ledger: w.ledger, checkGrant, personOf: (n) => people[n] ?? null });
  const grant = grantFor(`src_${'a'.repeat(32)}`, { granted_by: 'Rights Holder', reviewer: 'Reviewer One' }); const c = ctx();
  assert.throws(() => rights.requestFor({ ...grant, granted_by: 'Somebody Else' }, c), { code: 'person_not_registered' });
  const r = rights.requestFor(grant, c);
  assert.equal(rights.problem(grant, r), 'grant_not_signed', 'the names in the text prove nothing');
  assert.equal((await rights.grant(grant, w.approve(r, { by: 'owner-2' }), c)).code, 'reviewer_is_author', 'nobody reviews the own grant');
  // The same person under a second name is not the reviewer whom the grant names.
  assert.equal((await rights.grant(grant, w.approve(r, { by: 'owner-1b' }), c)).code, 'signer_is_not_the_named_reviewer');
  const e = w.approve(r);
  const done = await rights.grant(grant, e, c); assert.deepEqual([done.status, done.assurance, rights.problem(grant, done.request)], ['done', 'human-approval', null]);
  const wider = { ...grant, purposes: [...grant.purposes, 'marketing'] };
  assert.equal(rights.problem(wider, done.request), 'grant_not_signed'); assert.equal((await rights.grant(wider, e, c)).code, 'input_changed');

  const stored = []; const gate = createAdmission({ ledger: w.ledger, operation: 'knowledge_admit', admit: (x) => { stored.push(x.grant.grant_id); return { ok: true }; }, subjectOf: (x) => ({ text: x.text, grant: x.grant }), authorsOf: () => ['owner-2'], probe: () => 'not_done', ready: (x) => rights.problem(x.grant, x.rights) });
  const use = (text, x = {}) => { const input = { text, grant, rights: done.request, ...x }; return gate.admit(input, w.approve(gate.requestFor(input, c)), c); };
  assert.equal((await use('one', { rights: null })).code, 'grant_not_signed');
  assert.equal((await use('one')).status, 'done');
  w.broker().revoke({ kind: 'actor', id: 'owner-1', by: 'owner-2', reason: 'left' });
  assert.equal(rights.problem(grant, done.request), 'reviewer_withdrawn');
  const late = { text: 'two', grant, rights: done.request };
  assert.equal((await gate.admit(late, w.approve(gate.requestFor(late, c)), c)).code, 'reviewer_withdrawn');
  assert.equal(stored.length, 1);
});

test('rights: a withdrawal between the signature check and the effect still stops the admission', async (t) => {
  const w = world(t); const c = ctx(); let asked = 0; let stored = 0;
  const gate = createAdmission({ ledger: w.ledger, operation: 'knowledge_admit', admit: () => { stored += 1; }, subjectOf: (x) => x, authorsOf: () => ['owner-2'], ready: () => (asked++ ? 'reviewer_withdrawn' : null) });
  const out = await gate.admit({ text: 'x' }, w.approve(gate.requestFor({ text: 'x' }, c)), c);
  assert.deepEqual([out.status, out.code, stored], ['not_done', 'reviewer_withdrawn', 0]);
});

test('research: only a signed decision of a person who did not write the answer closes a gap, once', async (t) => {
  const w = world(t, { start: Date.parse('2026-02-01T00:00:00Z') }); const at = utc(w.clock.t); const base = join(w.root, 'research');
  w.authority.tx((now) => w.authority.observeTime(now));
  const s = createResearch({ ledger: w.ledger, closureSubject, authorsOf: () => ['writer-human'], open: (authenticate) => openQueue({ dir: join(base, 'queue'), watermark: join(base, 'marks', 'q.json'), withdrawn: () => [], released: (id) => id !== 'doc.unreleased', authenticate }) });
  const gaps = findGaps({ at }).slice(0, 2); s.queue.submit(gaps, { at }); const [a, b] = gaps.map((g) => g.id); const c = ctx(); const one = { gap_id: a, record_ids: ['doc.answer'] };
  const r = s.requestFor(one, c); const e = w.approve(r);
  assert.throws(() => s.queue.close({ ...one, decision: e, at }), { code: 'authenticator_context_missing' }, 'nobody goes around the ledger');
  assert.equal((await s.close(one, null, c)).code, 'decision_required');
  assert.equal((await s.close(one, w.approve(r, { by: 'owner-2' }), c)).code, 'reviewer_is_author', 'the writer under another name');
  assert.equal((await s.close(one, w.approve(r, { ...REVIEW, signer: 'model' }), c)).code, 'issuer_not_allowed');
  assert.equal((await s.close({ gap_id: b, record_ids: ['doc.answer'] }, e, c)).code, 'input_changed', 'an approval for one gap does not close another');
  assert.equal((await s.close({ ...one, record_ids: ['doc.other'] }, e, c)).code, 'input_changed');
  const unreleased = { gap_id: b, record_ids: ['doc.unreleased'] }; const no = await s.close(unreleased, w.approve(s.requestFor(unreleased, c)), c);
  assert.deepEqual([no.status, no.code], ['not_done', 'closure_without_released_evidence'], 'the rules of the queue still apply');
  assert.equal((await s.close(one, e, c)).status, 'done');
  assert.equal((await s.close(one, e, c)).status, 'already_done');
  assert.deepEqual(s.queue.list({ at, status: 'closed' }).map((i) => [i.gap.id, i.authenticated]), [[a, true]]);
});

test('research: code keeps a model from closing a gap, whatever the trust policy says', async (t) => {
  const w = world(t, { policy: { top: {} } }); const policy = structuredClone(w.policy); policy.epoch = 2;
  policy.operations.gap_close.reviewer_roles = ['independent-code-reviewer']; policy.issuers['issuer-model'].audiences.push('research');
  const c = context(); const u = w.ledger.policyUpdate(policy, c); assert.equal(w.ledger.adoptPolicy(policy, w.approve(u), c).status, 'done');
  const r = { operation: 'gap_close', audience: 'research', ...context({ purpose: 'delivery' }), input_digest: 'a'.repeat(64), patch_digest: null, subject: { kind: 'evidence', digest: 'a'.repeat(64) } };
  assert.equal(w.ledger.begin(w.approve(r, { ...REVIEW, signer: 'model' }), r).code, 'reviewer_not_allowed');
});

function lifecycle(t, script) {
  const o = setup(t, script); const w = world(t, { start: o.world.clock.now(), policy: { principals: { 'writer.wes': { identity: 'wes', kind: 'model', roles: ['typescript-cloudflare-engineer'], status: 'active' } } } });
  const gate = createLifecycleDecisions({ ledger: w.ledger }); const mock = o.world.authority;
  // People decide through the ledger. The simulated reviewers and the executor keep their own stand-in.
  o.world.authority = { kind: 'mock', grants: mock.grants, authorize: (...a) => mock.authorize(...a), isRevoked: (id) => mock.isRevoked(id), verify: (e, ask) => (ask.kind === 'human-approval' ? gate.authority : mock).verify(e, ask) };
  const l = o.ledger(); const engine = o.engine(l); o.start(engine); const c = ctx();
  const decide = async (matter, act, { how, ask = matter } = {}) => { w.clock.t = o.world.clock.now(); w.authority.tx((now) => w.authority.observeTime(now)); return gate.decide(matter, w.approve(gate.requestFor(ask, c), how), c, act); };
  return { o, w, gate, l, engine, decide, mock };
}

test('lifecycle: a release needs a signature for this candidate, by somebody other than the author', async (t) => {
  const { o, l, engine, decide, gate } = lifecycle(t); const v = await o.until(engine, 'decision_pending');
  const matter = { action: 'release', subject_kind: 'release', subject: v.release_digest, generation: l.status().generation, authors: [v.author.id] };
  const act = (carrier) => engine.decide(o.wf, carrier);
  assert.throws(() => act({ decision: { outcome: 'allow', id: 'decision.x', decided_by: {} } }), { code: 'approval_not_from_the_ledger' }, 'a decision that the caller wrote');
  assert.throws(() => act(o.world.approve('release', v.release_digest)), { code: 'approval_not_from_the_ledger' }, 'the old stand-in no longer counts');
  assert.equal((await decide(matter, act, { ask: { ...matter, subject: 'b'.repeat(64) } })).code, 'input_changed');
  assert.equal((await decide(matter, act, { ask: { ...matter, action: 'resume', subject_kind: 'task' } })).code, 'wrong_operation');
  const hidden = await decide({ ...matter, authors: ['host-1'] }, act); assert.equal(hidden.code, 'approval_author_not_declared');
  const stale = await decide({ ...matter, generation: matter.generation + 1 }, act); assert.equal(stale.code, 'approval_from_an_earlier_epoch');
  // Also while the ledger holds a decision open, only the object that it handed out counts.
  assert.equal((await decide(matter, (carrier) => act(structuredClone(carrier)))).code, 'approval_not_from_the_ledger');
  assert.equal(l.view(o.wf).state, 'decision_pending');
  const out = await decide(matter, act);
  assert.deepEqual([out.status, out.assurance, out.scope, out.qualified, l.view(o.wf).state], ['done', 'human-approval', 'simulated', false, 'completed_simulation']);
  assert.equal((await decide(matter, act)).status, 'already_done', 'a second signature does not decide again');
  assert.equal(gate.authority.kind, 'mock');
});

test('lifecycle: a refusal by a person is carried through, and a rollback needs its own signature', async (t) => {
  const { o, l, engine, decide } = lifecycle(t); const v = await o.until(engine, 'decision_pending'); const generation = l.status().generation;
  const no = await decide({ action: 'release', subject_kind: 'release', subject: v.release_digest, generation, authors: [v.author.id] }, (c) => engine.decide(o.wf, c), { how: { d: { outcome: 'deny', reason: 'not_yet' } } });
  assert.deepEqual([no.status, l.view(o.wf).state, l.view(o.wf).reason], ['done', 'escalated', 'person_declined_release']);
  const matter = (action) => ({ action, subject_kind: 'task', subject: resolutionSubject(l.view(o.wf), action), generation, authors: [v.author.id] });
  assert.equal((await decide(matter('rollback'), (c) => engine.resolve(o.wf, 'rollback', c), { ask: matter('resume') })).code, 'input_changed');
  const back = await decide(matter('rollback'), (c) => engine.resolve(o.wf, 'rollback', c));
  assert.deepEqual([back.status, l.view(o.wf).state], ['done', 'rolled_back']);
});

test('lifecycle: a decision that the lifecycle left aside is not recorded as carried out', async (t) => {
  const { o, l, engine, decide } = lifecycle(t); const v = await o.until(engine, 'decision_pending');
  const matter = { action: 'release', subject_kind: 'release', subject: v.release_digest, generation: l.status().generation, authors: [v.author.id] };
  const out = await decide(matter, () => ({ status: 'stopped', state: 'escalated' }));
  assert.deepEqual([out.status, out.code], ['not_done', 'decision_not_used']);
  // From the moment it was used, a failure leaves the outcome open until somebody looks.
  const lost = await decide(matter, (c) => { engine.decide(o.wf, c); throw new Error('synthetic'); });
  assert.deepEqual([lost.status, l.view(o.wf).state], ['unknown', 'completed_simulation']);
});

test('lifecycle: only a signed decision lifts a stop', async (t) => {
  const { o, l, decide } = lifecycle(t); l.halt({ by: 'owner-1', reason: 'drill' }, o.world.clock.now());
  const matter = { action: 'resume_all', subject_kind: 'task', subject: stopSubject(l), generation: l.status().generation, authors: ['host-1'] };
  assert.throws(() => l.resumeAll({ decision: {} }, o.world.clock.now()), { code: 'approval_not_from_the_ledger' });
  assert.equal((await decide(matter, (c) => l.resumeAll(c, o.world.clock.now()), { how: { by: 'nobody' } })).code, 'reviewer_unknown');
  assert.equal(l.status().halted, true);
  assert.equal((await decide(matter, (c) => l.resumeAll(c, o.world.clock.now()))).status, 'done');
  assert.equal(l.status().halted, false);
});
