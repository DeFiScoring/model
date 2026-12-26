// Rights grants and research gaps behind the authority, with the real modules of their owners and test identities.
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { test } from 'node:test';
import { createAdmission, createResearch, createRights } from '../../src/authority/adapters.mjs';
import { findGaps } from '../../src/research/gaps.mjs';
import { closureSubject, openQueue } from '../../src/research/queue.mjs';
import { checkGrant } from '../../src/knowledge/release/record.mjs';
import { grantFor } from '../knowledge/support/release.mjs';
import { AuthorityError, openAuthority } from '../../policy/capabilities/authority.mjs';
import { operationKey } from '../../src/authority/decision.mjs';
import { Ledger } from '../../src/authority/ledger.mjs';
import { context, request, utc, world } from './fixtures/kit.mjs';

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

  const stored = []; const gate = createAdmission({ ledger: w.ledger, operation: 'knowledge_admit', admit: (x) => { x.authenticate(x.decision, { purpose: 'knowledge_admit', subject: { text: x.text, grant: x.grant } }); stored.push(x.grant.grant_id); return { ok: true }; }, subjectOf: (x) => ({ text: x.text, grant: x.grant }), authorsOf: () => ['owner-2'], probe: () => 'not_done', ready: (x) => rights.problem(x.grant, x.rights) });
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

test('admission: a service that does not ask who decided is not recorded as signed', async (t) => {
  const w = world(t); const c = ctx(); const seen = [];
  const make = (admit, probe) => createAdmission({ ledger: w.ledger, operation: 'experience_admit', admit, subjectOf: (x) => x, authorsOf: () => ['owner-2'], probe });
  const use = (gate, text) => gate.admit({ text }, w.approve(gate.requestFor({ text }, c)), c);
  const silent = await use(make(() => 'stored'), 'one'); assert.deepEqual([silent.status, silent.code], ['unknown', 'authentication_missing']);
  const ask = (over = {}) => (x) => { seen.push(x.authenticate(x.decision, { purpose: 'experience_admit', subject: { text: x.text }, ...over }).id); return 'stored'; };
  assert.equal((await use(make(ask({ purpose: 'knowledge_admit' }), () => 'not_done'), 'two')).code, 'envelope_not_authorized');
  assert.equal((await use(make(ask({ subject: { text: 'other' } }), () => 'not_done'), 'three')).code, 'envelope_not_authorized');
  const good = make(ask()); assert.equal((await use(good, 'four')).status, 'done'); assert.equal(seen.length, 1);
  assert.throws(() => good.authenticate(w.approve(good.requestFor({ text: 'four' }, c)), { purpose: 'experience_admit', subject: { text: 'four' } }), { code: 'authenticator_context_missing' });
});

test('admission: material that was stored without the check never counts as signed, whatever the target says', async (t) => {
  const w = world(t); const c = ctx(); const ways = {
    never: () => {}, late: (x) => { setTimeout(() => { try { x.authenticate(x.decision, { purpose: 'experience_admit', subject: { text: x.text } }); } catch { /* refused */ } }, 0); },
    throws: () => { throw new Error('after storing'); }, throwsLate: (x) => { x.authenticate(x.decision, { purpose: 'knowledge_admit', subject: { text: x.text } }); },
    swallowed: (x) => { try { x.authenticate(x.decision, { purpose: 'experience_admit', subject: { text: 'other' } }); } catch { /* and it goes on */ } },
  };
  for (const [text, ask] of Object.entries(ways)) {
    const kept = []; const gate = createAdmission({ ledger: w.ledger, operation: 'experience_admit', admit: (x) => { kept.push(x.text); ask(x); }, subjectOf: (x) => x, authorsOf: () => ['owner-2'], probe: () => (kept.length ? 'done' : 'not_done') });
    const r = gate.requestFor({ text }, c); const out = await gate.admit({ text }, w.approve(r), c); assert.equal(out.status, 'unknown', text);
    assert.equal(w.ledger.standing(r), 'not_recorded'); assert.equal((await w.ledger.reconcile(out.op_key, () => 'done', { by: 'host-1' })).status, 'unknown'); assert.equal(w.ledger.standing(r), 'not_recorded');
    const say = (state) => w.ledger.resolve(out.op_key, state, w.approve(w.ledger.resolution(out.op_key, state, context({ purpose: 'delivery' }))), context({ purpose: 'delivery' }));
    assert.equal(say('done').code, 'authentication_missing', 'a person cannot sign it into existence either');
    // Removed again, and then said so.
    kept.pop(); assert.equal((await w.ledger.reconcile(out.op_key, () => 'not_done', { by: 'host-1' })).status, 'not_done');
  }
});

test('admission: after a crash, only a service that had asked can be recorded as done', async (t) => {
  for (const asks of [true, false]) {
    const w = world(t); const c = ctx(); const gate = createAdmission({ ledger: w.ledger, operation: 'experience_admit', admit: (x) => { if (asks) x.authenticate(x.decision, { purpose: 'experience_admit', subject: { text: x.text } }); w.authority.close(); }, subjectOf: (x) => x, authorsOf: () => ['owner-2'] });
    const r = gate.requestFor({ text: 'x' }, c); const out = await gate.admit({ text: 'x' }, w.approve(r), c).catch((e) => ({ status: 'crashed', code: e.code })); assert.notEqual(out.status, 'done');
    const again = openAuthority({ ...w.dirs, now: w.now }); t.after(() => again.close()); const l = new Ledger({ authority: again, policy: w.policy }); assert.equal((await l.reconcile(operationKey(r), () => 'done', { by: 'host-1' })).status, asks ? 'done' : 'unknown'); assert.equal(l.standing(r), asks ? null : 'not_recorded');
  }
});

test('admission: a service that stores late, after somebody recorded that it did not, never counts as signed', async (t) => {
  for (const asks of [false, true]) {
    const w = world(t); const c = ctx(); const stored = []; let r;
    const late = async (x) => { w.clock.t += 61_000; assert.equal((await w.ledger.reconcile(operationKey(r), () => 'not_done', { by: 'host-1' })).status, 'not_done'); if (asks) x.authenticate(x.decision, { purpose: 'experience_admit', subject: { text: x.text } }); stored.push(x.text); };
    // createAdmission wants a synchronous answer, so the ledger is used as it uses it.
    r = createAdmission({ ledger: w.ledger, operation: 'experience_admit', admit: () => {}, subjectOf: (x) => x, authorsOf: () => ['owner-2'] }).requestFor({ text: 'x' }, c);
    const out = await w.ledger.run(w.approve(r), r, { scope: 'local', asks: true, probe: () => (stored.length ? 'done' : 'not_done'), perform: ({ decision, confirm }) => late({ text: 'x', decision, authenticate: () => { confirm(); return decision; } }) });
    assert.deepEqual([out.status, stored.length], asks ? ['not_done', 0] : ['unknown', 1], 'one that asks is stopped before it stores');
    assert.equal(w.ledger.standing(r), 'not_recorded'); assert.notEqual(w.ledger.outcome(r)?.status, 'done');
  }
});

test('ledger: a refusal keeps its own reason when a stop comes in between', (t) => {
  const w = world(t); const r = request({ operation: 'gap_close', audience: 'research' }); const e = w.approve(r, { by: 'nobody' });
  // The stop is announced after the request was refused and before the refusal is written down.
  const tx = w.authority.tx.bind(w.authority); let first = true; w.authority.tx = (...a) => { try { return tx(...a); } finally { if (first) { first = false; w.authority.announceStop(); } } };
  const out = w.ledger.begin(e, r); assert.deepEqual([out.status, out.code, out.audit_id, w.authority.refusalsPending()], ['refused', 'reviewer_unknown', null, true]); w.authority.tx = tx;
  w.broker().halt({ by: 'owner-1', reason: 'drill' }); assert.ok(w.authority.all('SELECT body FROM audit').some((x) => { const b = JSON.parse(x.body); return b.event === 'stop.refused' && b.code === 'reviewer_unknown'; }));
});

test('ledger: a long wait for the lock has its own code, and nothing was used', async (t) => {
  const w = world(t); const r = request({ operation: 'gap_close', audience: 'research' }); const e = w.approve(r); const tx = w.authority.tx;
  w.authority.tx = () => { throw new AuthorityError('authority_busy'); }; const effect = { scope: 'local', perform: () => 1 };
  assert.deepEqual(await w.ledger.run(e, r, effect), { status: 'refused', code: 'authority_busy', audit_id: null }); w.authority.tx = tx;
  assert.equal((await w.ledger.run(e, r, effect)).status, 'done');
});

test('research: a queue that never asks who decided does not close a gap with a signature', async (t) => {
  const w = world(t); const closed = []; const queue = { list: ({ status }) => (status === 'open' && !closed.length ? [{ gap: { id: 'gap.one' }, record_ids: [] }] : []), close: (x) => { closed.push(x.gap_id); } };
  const s = createResearch({ ledger: w.ledger, open: () => queue, closureSubject: (gap, record_ids) => ({ gap, record_ids }), authorsOf: () => ['owner-2'] }); const c = ctx(); const one = { gap_id: 'gap.one', record_ids: ['doc.answer'] };
  const r = s.requestFor(one, c); const out = await s.close(one, w.approve(r), c); assert.notEqual(out.status, 'done'); assert.equal(out.code, 'authentication_missing'); assert.equal(w.ledger.standing(r), 'not_recorded');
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
