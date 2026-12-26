import assert from 'node:assert/strict';
import { test } from 'node:test';
import { approvalDigest } from '../../policy/capabilities/approval.mjs';
import { buildBundle, RECEIPT_MAX_AGE_MS } from '../../src/review/bundle.mjs';
import { MockGitHub } from '../../src/review/mock-github.mjs';
import { signReceipt } from '../../src/review/receipt.mjs';
import { submissionPermission, submitDraft } from '../../src/review/submit.mjs';
import { FIX, fix, REPO, reviewHarness, stubRunner } from './fixtures/review-harness.mjs';
import { TOOLS } from '../capabilities/fixtures/broker-harness.mjs';

async function ready(t) {
  const h = reviewHarness(t); const c = h.candidate(); const r = await h.verify(c); const parts = h.parts(c, r);
  const github = new MockGitHub({ heads: { [REPO]: { main: h.sha }, 'synthetic-owner/other': { main: h.sha } } });
  const sub = h.submitter();
  const bundle = () => buildBundle(parts, { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn });
  let n = 0;
  const signed = (b = bundle(), who = sub.who) => {
    n += 1;
    const p = submissionPermission({ bundle: b, who, tool: { name: 'pr-submitter', ...TOOLS['pr-submitter'] }, id: `submit.n${n}`, requested_at: h.utc(h.clock.t), expires_at: h.utc(h.clock.t + 60_000) });
    const approval = h.approvePermission(p, { id: `approval.n${n}` });
    return { approval, permission: { ...p, approval_digest: approvalDigest(approval) } };
  };
  const submit = (s, over = {}) => submitDraft({ parts, bundle_digest: bundle().bundle_digest, verifiers: h.verifiers, transport: github, broker: sub.broker, session: sub.session, now: h.clock.t, ...s, ...over });
  return { h, c, r, parts, github, sub, bundle, signed, submit };
}

test('a verified candidate becomes one deterministic, ready draft', async (t) => {
  const { h, bundle, parts } = await ready(t); const b = bundle();
  assert.deepEqual([b.ready, b.blockers, b.draft], [true, [], true]);
  assert.equal(b.bundle_digest, bundle().bundle_digest);
  for (const s of ['## Change', '## Reproduction', '## Evidence', '## Open risks', '## Rollback', b.candidate_digest, h.sha, 'It approves nothing']) assert.ok(b.body.includes(s), s);
  const loud = buildBundle({ ...parts, rationale: 'Thanks @octocat. Fixes #12. <!-- hidden --> closes synthetic-owner/x#3' }, { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn });
  assert.doesNotMatch(loud.body, /@octocat|Fixes #|<!--|closes synthetic/);
  assert.throws(() => buildBundle({ ...parts, rationale: `key ghp_${'A1b2'.repeat(9)}` }, { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn }), { code: 'bundle_text_sensitive' });
  assert.throws(() => buildBundle({ ...parts, title: 'a\u202eb' }, { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn }), { code: 'bundle_text_invalid' });
});

test('incomplete, failed, foreign or old evidence is never ready', async (t) => {
  const { h, c, r, parts } = await ready(t); const now = h.clock.t;
  const blocked = (over, at = now) => { const b = buildBundle({ ...parts, ...over }, { verifiers: h.verifiers, now: at, withdrawn: h.withdrawn }); assert.equal(b.ready, false); return b.blockers; };
  const missing = await h.verify(c, { reviews: {} });
  assert.deepEqual(blocked({ envelope: missing.envelope }), ['check_review_code', 'check_review_security', 'checks_not_all_passed', 'verification_incomplete']);
  const rejected = await h.verify(c, { reviews: { ...h.reviewsFor(c), 'review.security': h.review('security', c, { outcome: 'deny' }) } });
  assert.ok(blocked({ envelope: rejected.envelope }).includes('verification_failed'));
  assert.ok(blocked({ candidate: h.candidate(fix(`${FIX} `)) }).includes('receipt_for_another_patch'));
  assert.ok(blocked({ task: { ...parts.task, goal: 'Something else' } }).includes('receipt_for_another_task'));
  assert.ok(blocked({ target: { repo: 'synthetic-owner/other', base_branch: 'main' } }).includes('wrong_repository'));
  assert.deepEqual(blocked({}, now + RECEIPT_MAX_AGE_MS + 1), ['receipt_not_current']);
  assert.deepEqual(blocked({ risks: [{ code: 'x', path: 'y' }] }), ['risks_do_not_match_receipt']);
  assert.deepEqual(blocked({ envelope: null }), ['receipt_malformed']);
  assert.deepEqual(blocked({ envelope: signReceipt(r.envelope.receipt, h.keys.stranger.privateKey) }), ['receipt_signature']);
  // A registered verifier that signs a receipt without the required checks.
  const thin = structuredClone(r.envelope.receipt);
  thin.checks = thin.checks.filter((x) => x.id !== 'security.rules' && !x.id.startsWith('case.')); thin.counts.passed = thin.checks.length;
  assert.deepEqual(blocked({ envelope: signReceipt(thin, h.keys.verifier.privateKey) }), ['check_security_rules', 'no_regression_case']);
});

test('a required case that did not run keeps the bundle from being ready', async (t) => {
  const h = reviewHarness(t, { runner: stubRunner(() => ({ status: 'refused', exit_code: null, stdout: '', usage: null })) }); const c = h.candidate(); const r = await h.verify(c);
  const b = buildBundle(h.parts(c, r), { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn });
  assert.deepEqual(b.blockers, ['checks_not_all_passed', 'verification_incomplete']);
});

test('submission: one approval, one draft, no second call', async (t) => {
  const { github, signed, submit } = await ready(t); const s = signed();
  assert.deepEqual(await submit(s), { status: 'submitted', number: 1 });
  assert.deepEqual(github.calls, ['findByHead', 'branchHead', 'createDraft']);
  assert.equal(github.pulls[0].draft, true);
  assert.deepEqual(await submit(s), { status: 'already_submitted', number: 1 });
  assert.equal(github.pulls.length, 1);
  github.pulls.length = 0; // even if the draft disappears, the approval is spent
  await assert.rejects(submit(s), { message: 'broker_denied: approval_reused' });
});

test('submission: nothing is sent when anything changed', async (t) => {
  const { h, github, sub, bundle, parts, signed, submit } = await ready(t); const s = signed();
  await assert.rejects(submit(s, { bundle_digest: '0'.repeat(64) }), { code: 'bundle_changed' });
  await assert.rejects(submit(s, { parts: { ...parts, title: 'Another title' } }), { code: 'bundle_changed' });
  const altered = { ...parts, candidate: h.candidate(fix(`${FIX} `)) };
  await assert.rejects(submit(s, { parts: altered, bundle_digest: buildBundle(altered, { verifiers: h.verifiers, now: h.clock.t, withdrawn: h.withdrawn }).bundle_digest }), { code: 'bundle_not_ready' });
  const other = signed(); other.permission.inputs[0].digest = '1'.repeat(64);
  await assert.rejects(submit(other), { code: 'permission_for_another_bundle' });
  await assert.rejects(submit({ ...s, approval: null }), { message: 'broker_denied: approval_required' });
  await assert.rejects(submit({ ...s, permission: { ...s.permission, max_bytes: 900_000 } }), { message: 'broker_denied: approval_mismatch' });
  for (const actor of [h.author, h.verifierWho().actor]) await assert.rejects(submit({ ...s, permission: { ...s.permission, actor } }), { code: 'submitter_not_independent' });
  // The submitter is the author or the verifier under a second name, or nobody knows who it is.
  for (const alias of ['agent-a', 'agent-b']) await assert.rejects(submit(s, { identityOf: (id) => (id === 'agent-c' ? alias : id) }), { code: 'submitter_not_independent' });
  for (const odd of [(id) => (id === 'agent-c' ? null : id), (id) => (id === 'agent-a' ? null : id), async (id) => id, (id) => ({ id })]) await assert.rejects(submit(s, { identityOf: odd }), { code: 'identity_not_registered' });
  assert.equal(h.submitter('agent-b').code, 'separation_of_duties');
  for (const transport of [{ kind: 'mock' }, { kind: 'live' }, null]) await assert.rejects(submit(s, { transport }), { code: 'live_transport_disabled' });
  h.clock.t += 700_000;
  await assert.rejects(submit(s), { code: 'broker_denied' });
  github.moveHead(REPO, 'main', 'd'.repeat(40));
  await assert.rejects(submit(signed()), { code: 'base_moved' });
  assert.equal(github.calls.includes('createDraft'), false); assert.ok(sub.session && bundle().ready);
});

test('submission: a refusal before sending keeps the approval usable', async (t) => {
  const { h, github, signed, submit } = await ready(t); const s = signed();
  github.moveHead(REPO, 'main', 'd'.repeat(40)); await assert.rejects(submit(s), { code: 'base_moved' });
  github.moveHead(REPO, 'main', h.sha); assert.equal((await submit(s)).status, 'submitted');
});

test('submission: a lost reply is reconciled, a failure needs a new approval', async (t) => {
  const a = await ready(t);
  a.github.failNext('createDraft', 'lost_reply');
  assert.deepEqual(await a.submit(a.signed()), { status: 'reconciled', number: 1 });
  assert.equal(a.github.pulls.length, 1);
  const b = await ready(t); const s = b.signed();
  b.github.failNext('createDraft', 'reject');
  await assert.rejects(b.submit(s), { code: 'submission_failed' });
  await assert.rejects(b.submit(s), { message: 'broker_denied: approval_reused' });
  assert.equal((await b.submit(b.signed())).status, 'submitted');
  const c = await ready(t);
  c.github.failNext('createDraft', 'lost_reply'); const original = c.github.findByHead.bind(c.github); let looks = 0;
  c.github.findByHead = async (...x) => { looks += 1; if (looks > 1) throw new Error('mock_down'); return original(...x); };
  await assert.rejects(c.submit(c.signed()), { code: 'submission_outcome_unknown' });
  assert.equal(c.github.calls.filter((x) => x === 'createDraft').length, 1);
});

test('submission: a branch with other content is never adopted', async (t) => {
  const { github, bundle, signed, submit } = await ready(t); const b = bundle();
  github.pulls.push({ repo: REPO, head: b.head_branch, base: 'main', base_sha: b.base_sha, title: b.title, body: b.body, bundle_digest: b.bundle_digest, files: [], number: 9, draft: true });
  await assert.rejects(submit(signed()), { code: 'head_branch_in_use' });
});

test('a halt stops a submission that a person already approved', async (t) => {
  const { sub, signed, submit, github } = await ready(t); const s = signed();
  sub.broker.halt({ by: 'owner-1', reason: 'drill' });
  await assert.rejects(submit(s), { message: 'broker_denied: halted' });
  assert.equal(github.pulls.length, 0);
});
