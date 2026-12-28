// Four kinds of evidence stay four kinds, and nobody reviews the own change.
import assert from 'node:assert/strict';
import { generateKeyPairSync } from 'node:crypto';
import { test } from 'node:test';
import { digest } from '../../src/lib/canonical.mjs';
import { buildBundle } from '../../src/review/bundle.mjs';
import { evidenceReport, handoff, KINDS } from '../../src/review/evidence.mjs';
import { reviewOutcome } from '../../src/review/verify.mjs';
import { signReceipt } from '../../src/review/receipt.mjs';
import { fix, PLAN, reviewHarness, stubRunner } from './fixtures/review-harness.mjs';

const IDENTITY = { 'agent-a': 'writer', 'agent-a2': 'writer', 'agent-b': 'verifier', 'agent-c': 'second', 'reviewer-code': 'code', 'reviewer-security': 'security', 'reviewer-both': 'code', 'model-review': 'model' };
const identityOf = (id) => IDENTITY[id] ?? null;
const key = () => { const k = generateKeyPairSync('ed25519'); return { privateKey: k.privateKey, public_key: k.publicKey.export({ type: 'spki', format: 'pem' }) }; };

async function setup(t) {
  const h = reviewHarness(t); const c = h.candidate(); const r = await h.verify(c, { identityOf }); const second = key(); const reviews = h.reviewsFor(c);
  const verifiers = { ...h.verifiers, 'agent-c': { role: 'independent-code-reviewer', kind: 'model', public_key: second.public_key } };
  const again = signReceipt({ ...r.envelope.receipt, verifier: { ...r.envelope.receipt.verifier, id: 'agent-c' } }, second.privateKey);
  const report = (over = {}) => evidenceReport({ candidate: c, receipts: [r.envelope], verifiers, reviews, reviewers: h.reviewers, author: h.author, epoch: h.authority.meta().epoch, identityOf, withdrawn: h.withdrawn, now: h.clock.t, ...over });
  return { h, c, r, again, second, reviews, report, verifiers };
}
const kinds = (x) => x.evidence.map((i) => [i.kind, i.counts, i.code]);

test('evidence: each kind is named, and what is missing stays missing', async (t) => {
  const { r, again, report } = await setup(t);
  const one = report();
  assert.deepEqual(kinds(one), [['automated-test', true, null], ['human-review', true, null], ['human-review', true, null]]);
  assert.deepEqual([one.missing, one.reproduced, one.qualified], [['human-approval', 'second-verifier'], false, false]);
  assert.equal(report({ receipts: [r.envelope, r.envelope] }).reproduced, false, 'the same verifier twice is one opinion');
  const two = report({ receipts: [r.envelope, again] }); assert.deepEqual([two.reproduced, two.missing], [true, ['human-approval']]);
  const request = { operation: 'pr_submit', patch_digest: one.candidate_digest }; const ledger = (why) => ({ standing: () => why });
  const signed = report({ receipts: [r.envelope, again], approval: { ledger: ledger(null), request } });
  assert.deepEqual([signed.missing, signed.qualified], [[], false], 'complete is still not qualified');
  for (const approval of [{ status: 'done', assurance: 'human-approval' }, { ledger: ledger('reviewer_withdrawn'), request }, { ledger: ledger(null), request: { ...request, patch_digest: 'b'.repeat(64) } }, { ledger: ledger(null), request: { ...request, operation: 'knowledge_admit' } }]) assert.ok(report({ approval }).missing.includes('human-approval'));
  for (const i of signed.evidence) assert.ok(KINDS[i.kind]);
});

test('evidence: a model review is only independent when it is signed by somebody else', async (t) => {
  const { h, c, reviews, report } = await setup(t); const k = key();
  const reviewers = { ...h.reviewers, 'model-review': { role: 'security-reviewer', kind: 'model', public_key: k.public_key }, 'agent-a2': { role: 'security-reviewer', kind: 'model', public_key: k.public_key } };
  const by = (id) => h.review('security', c, { decided_by: { id, role: 'security-reviewer', kind: 'model' } }, k.privateKey);
  const see = (review) => { const x = report({ reviewers, reviews: { ...reviews, 'review.security': review } }); return [...kinds(x)[2], x.missing.includes('review.security')]; };
  assert.deepEqual(see(by('model-review')), ['independent-agent-review', true, null, false]);
  assert.deepEqual(see(by('agent-a2')), ['model-review', false, 'reviewer_not_independent', true], 'the author under a second name');
  assert.deepEqual(see({ text: 'Looks good to me' }), ['model-review', false, 'review_malformed', true]);
  assert.deepEqual(see(h.review('security', c, { decided_by: { id: 'model-review', role: 'security-reviewer', kind: 'model' } })), ['model-review', false, 'review_signature', true]);
  const only = report({ reviewers, reviews: { 'review.security': by('model-review') } });
  assert.deepEqual(only.missing, ['human-approval', 'human-review', 'review.code', 'second-verifier'], 'agents do not replace a person');
});

test('evidence: receipts of the author, for other bytes or without a pass do not count', async (t) => {
  const { h, c, r, second, report } = await setup(t); const verifiers = { ...h.verifiers, 'agent-a2': { role: 'independent-code-reviewer', kind: 'model', public_key: second.public_key } };
  const own = signReceipt({ ...r.envelope.receipt, verifier: { ...r.envelope.receipt.verifier, id: 'agent-a2' } }, second.privateKey);
  const other = await h.verify(h.candidate(fix('export const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));\n')), { identityOf });
  const failed = await h.verify(c, { identityOf, runner: stubRunner(() => ({ stdout: 'x\n' })) });
  for (const [envelope, code] of [[own, 'verifier_is_author'], [other.envelope, 'receipt_for_another_patch'], [failed.envelope, 'verification_failed'], [{ ...r.envelope, signature: own.signature }, 'receipt_signature']]) {
    const x = report({ receipts: [envelope], verifiers });
    assert.deepEqual([x.evidence[0].code, x.verdict_digest, x.missing.includes('automated-test')], [code, null, true]);
  }
  const split = report({ receipts: [r.envelope, signReceipt({ ...r.envelope.receipt, checks: r.envelope.receipt.checks.slice(1), verifier: { ...r.envelope.receipt.verifier, id: 'agent-c' } }, second.privateKey)] });
  assert.ok(!split.reproduced && split.missing.includes('second-verifier'));
});

test('independence is by registered identity: second names and one person in two roles', async (t) => {
  const { h, c } = await setup(t); const k = key(); const reviews = h.reviewsFor(c);
  await assert.rejects(h.verify(c, { identityOf: (id) => (id === 'agent-b' ? 'writer' : identityOf(id)) }), { code: 'verifier_is_author' });
  await assert.rejects(h.verify(c, { identityOf: (id) => (id === 'agent-a' ? null : identityOf(id)) }), { code: 'identity_not_registered' });
  const reviewers = { ...h.reviewers, 'reviewer-both': { role: 'security-reviewer', kind: 'human', public_key: k.public_key }, unknown: { role: 'security-reviewer', kind: 'human', public_key: k.public_key } };
  for (const [id, code] of [['reviewer-both', 'reviewer_counted_twice'], ['unknown', 'identity_not_registered']]) {
    const r = await h.verify(c, { identityOf, reviewers, reviews: { ...reviews, 'review.security': h.review('security', c, { decided_by: { id, role: 'security-reviewer', kind: 'human' } }, k.privateKey) } });
    assert.deepEqual([r.findings['review.security'][0].code, r.envelope.receipt.result], [code, 'failed']);
  }
});

test('handoff: digests and the revision, never the plan', async (t) => {
  const { h, report } = await setup(t); const x = handoff(report(), { task: h.task, plan: PLAN, toolPin: h.runner.toolPin() });
  assert.deepEqual([x.base_sha, x.inputs.plan, x.qualified], [h.task.target.base_sha, digest(PLAN), false]);
  const text = JSON.stringify(x); for (const secret of [PLAN.canary, PLAN.cases[0].expect.stdout.trim(), 'clamp']) assert.ok(!text.includes(secret), secret);
  assert.throws(() => handoff(report(), { task: { ...h.task, target: { ...h.task.target, base_sha: 'b'.repeat(40) } }, plan: PLAN, toolPin: h.runner.toolPin() }), { code: 'handoff_does_not_match' });
});

test('review: whoever was withdrawn no longer counts, in the verdict, the report and the bundle', async (t) => {
  const { h, c, r, report } = await setup(t); const gone = (id) => h.broker.revoke({ kind: 'actor', id, by: 'owner-1', reason: 'left' });
  gone('reviewer-code'); const v = await h.verify(c, { identityOf }); assert.deepEqual([h.outcome(v, 'review.code'), v.findings['review.code'][0].code], ['failed', 'identity_withdrawn']);
  assert.deepEqual(kinds(report())[1], ['model-review', false, 'identity_withdrawn']);
  const bundle = () => buildBundle(h.parts(c, r), { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn }); assert.equal(bundle().ready, true);
  gone('agent-b'); assert.deepEqual(kinds(report())[0], ['automated-test', false, 'identity_withdrawn']); assert.deepEqual(bundle().blockers, ['identity_withdrawn']);
  await assert.rejects(h.verify(c, { identityOf }), { code: 'verifier_withdrawn' });
  assert.throws(() => report({ withdrawn: undefined }), { code: 'withdrawal_check_required' });
});

test('review: a stolen key no longer counts, whoever holds the name', async (t) => {
  const { h, c, r, report, verifiers } = await setup(t); const named = (list) => Object.fromEntries(Object.entries(list).map(([id, who]) => [id, { ...who, key_id: `key-${id}` }]));
  const reviewers = named(h.reviewers); const known = named(verifiers); const steal = (id) => h.broker.revoke({ kind: 'signing-key', id: `key-${id}`, reason: 'stolen', by: 'owner-1' });
  const bundle = () => buildBundle(h.parts(c, r), { verifiers: named(h.verifiers), now: h.clock.t, withdrawn: h.withdrawn }).blockers; const all = () => report({ reviewers, verifiers: known, withdrawn: (...a) => h.broker.withdrawn(...a) });
  assert.deepEqual([kinds(all()).slice(0, 2).map((k) => k[1]), bundle()], [[true, true], []]);
  steal('reviewer-code'); assert.equal(kinds(all())[1][2], 'key_withdrawn'); const v = await h.verify(c, { reviewers }); assert.equal(v.findings['review.code'][0].code, 'key_withdrawn');
  steal('agent-b'); assert.equal(kinds(all())[0][2], 'identity_withdrawn'); assert.deepEqual(bundle(), ['identity_withdrawn']);
});

test('without a registry of identities nobody verifies, reviews or reports', async (t) => {
  const { h, c, report } = await setup(t); const code = 'identity_registry_required';
  for (const none of [undefined, null, {}]) {
    await assert.rejects(h.verify(c, { identityOf: none }), { code }); assert.throws(() => report({ identityOf: none }), { code });
    assert.throws(() => reviewOutcome(h.reviewsFor(c)['review.code'], 'independent-code-reviewer', { withdrawn: () => false, now: h.clock.t, identityOf: none }), { code });
  }
});

test('a registry that gives no plain name knows nobody', async (t) => {
  const { h, c, report } = await setup(t); let n = 0;
  for (const odd of [async (id) => id, (id) => ({ id }), () => undefined, () => true, () => ' ', () => '\u200b', () => (n += 1)]) {
    await assert.rejects(h.verify(c, { identityOf: odd }), { code: 'identity_not_registered' });
    const e = report({ identityOf: odd }); assert.ok(!e.evidence.some((i) => i.counts), 'nothing counts'); assert.equal(e.evidence[0].code, 'identity_not_registered');
  }
  // One spelling: the author is still the author with another case or a blank.
  for (const same of [' Writer', 'wri\u200bter', '\uff57riter']) await assert.rejects(h.verify(c, { identityOf: (id) => (id === 'agent-b' ? same : identityOf(id)) }), { code: 'verifier_is_author' });
  const e = report({ identityOf: (id) => (id === 'agent-a' ? null : identityOf(id)) }); assert.ok(!e.evidence.some((i) => i.counts), 'an unknown author');
});

test('review: without a time nothing is current', async (t) => {
  const { h, c, r, report } = await setup(t); for (const now of [undefined, NaN, null]) {
    assert.throws(() => report({ now }), { code: 'time_required' }); assert.throws(() => buildBundle(h.parts(c, r), { verifiers: h.verifiers, now }), { code: 'time_required' });
    assert.throws(() => reviewOutcome(h.reviewsFor(c)['review.code'], 'independent-code-reviewer', { withdrawn: () => false, now }), { code: 'time_required' });
  }
});

test('review: one key is one signer, under whatever names', async (t) => {
  const h = reviewHarness(t); const c = h.candidate(); const both = (key, k) => ({ reviewers: Object.fromEntries(Object.entries(h.reviewers).map(([id, w]) => [id, { ...w, public_key: key }])), reviews: { 'review.code': h.review('code', c, {}, k), 'review.security': h.review('security', c, {}, k) } });
  const same = await h.verify(c, both(h.keys.code.public_key, h.keys.code.privateKey)); assert.deepEqual([h.outcome(same, 'review.code'), h.outcome(same, 'review.security')], ['passed', 'failed']);
  const own = await h.verify(c, both(h.keys.verifier.public_key, h.keys.verifier.privateKey)); assert.deepEqual([h.outcome(own, 'review.code'), own.findings['review.code'][0].code], ['failed', 'reviewer_counted_twice']);
});

test('review: a wrongly named author is refused, and nothing is signed after a stop', async (t) => {
  const h = reviewHarness(t); const c = h.candidate(); h.open('python-ml-engineer', { actor: 'agent-a' });
  await assert.rejects(h.verify(c, { author: { ...h.author, id: 'agent-c' } }), { code: 'author_is_not_the_writer' });
  assert.equal((await h.verify(c)).envelope.receipt.result, 'passed'); h.broker.announceHalt();
  await assert.rejects(h.verify(h.candidate([{ path: '.github/x.yml', mode: '100644', content: 'x\n' }])), { code: 'broker_denied', detail: 'halted' });
});
