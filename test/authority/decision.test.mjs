import assert from 'node:assert/strict';
import { sign } from 'node:crypto';
import { test } from 'node:test';
import { checkDecision, operationKey } from '../../src/authority/decision.mjs';
import { isEnvelope, MAX_PAYLOAD_CHARS, PAYLOAD_TYPE, publicKeyFrom } from '../../src/authority/envelope.mjs';
import { loadTrustPolicy, OPERATIONS, trustPolicyProblems } from '../../src/authority/trust-policy.mjs';
import { D, keyEntry, makeKeys, REPO, request, T0, target, trustPolicy, utc, world } from './fixtures/kit.mjs';

const codeFor = (w, envelope, r = request(), over = {}) => checkDecision(envelope, r, { trust: w.ledger.trust, authorityEpoch: w.authority.meta().epoch, now: w.clock.t, revoked: (k, i) => w.authority.isRevoked(k, i), ...over }).code;

test('a valid decision is accepted and every bound field is compared', (t) => {
  const w = world(t); const r = request(); const e = w.approve(r);
  assert.equal(codeFor(w, e), null);
  // Each row changes one fact about the operation after the person has signed.
  const rows = {
    purpose: ['submit', 'wrong_purpose'], actor: ['tool-verifier', 'wrong_actor'], task_id: ['task.two', 'wrong_task'], repo: ['synthetic-owner/other', 'wrong_repository'],
    revision: ['b'.repeat(40), 'revision_changed'], input_digest: [D('other'), 'input_changed'], patch_digest: [D('other'), 'patch_changed'], issue: [18, 'issue_out_of_scope'], subject: [{ kind: 'evidence', digest: D('other') }, 'subject_changed'],
  };
  for (const [k, [v, code]] of Object.entries(rows)) assert.equal(codeFor(w, e, request({ [k]: v })), code, k);
  assert.equal(codeFor(w, e, request({ patch_digest: null })), 'patch_changed');
  assert.equal(codeFor(w, e, request({ operation: 'experience_admit', audience: 'memory' })), 'wrong_operation');
  assert.equal(codeFor(w, w.approve(r, { s: { audience: 'memory' } })), 'wrong_audience');
});

test('issuer, key and signature', (t) => {
  const w = world(t); const r = request(); const e = w.approve(r);
  assert.equal(codeFor(w, w.approve(r, { signer: 'stranger' })), 'issuer_unknown');
  assert.equal(codeFor(w, w.approve(r, { signer: 'stranger', keyid: 'key-people', issuer: 'issuer-people' })), 'signature_invalid');
  assert.equal(codeFor(w, w.approve(r, { issuer: 'issuer-tool' })), 'issuer_not_allowed');
  assert.equal(codeFor(w, w.approve(r, { signer: 'tool' })), 'issuer_not_allowed', 'the tool issuer has no knowledge audience');
  for (const at of [0, 40, e.payload.length - 5]) {
    const c = e.payload[at] === 'A' ? 'B' : 'A';
    assert.equal(codeFor(w, { ...e, payload: e.payload.slice(0, at) + c + e.payload.slice(at + 1) }), 'signature_invalid');
  }
  // The type is inside the signature: raw bytes signed for something else do not verify.
  const body = Buffer.from(e.payload, 'base64');
  // The encoding of the DSSE specification, written out by hand: another tool must be able to sign for us.
  const pae = Buffer.concat([Buffer.from(`DSSEv1 41 application/vnd.dsi.authorization.v1+json ${body.length} `), body]);
  assert.equal(codeFor(w, { ...e, signatures: [{ keyid: 'key-people', sig: sign(null, pae, w.keys.people.privateKey).toString('base64') }] }), null);
  assert.equal(codeFor(w, { ...e, signatures: [{ keyid: 'key-people', sig: sign(null, body, w.keys.people.privateKey).toString('base64') }] }), 'signature_invalid');
  assert.equal(codeFor(w, e, request(), { now: T0 + 31 * 86_400_000 }), 'key_outside_window');
  w.broker().revoke({ kind: 'signing-key', id: 'key-people', reason: 'lost', by: 'operator' });
  assert.equal(codeFor(w, e), 'key_withdrawn');
});

test('malformed and oversized envelopes are refused before decoding', (t) => {
  const w = world(t); const e = w.approve(request());
  for (const bad of [{}, [], 'x', 7, { ...e, extra: 1 }, { ...e, payloadType: 'application/json' }, { ...e, signatures: [] }, { ...e, signatures: [e.signatures[0], e.signatures[0]] }, { ...e, payload: 'A'.repeat(MAX_PAYLOAD_CHARS + 4) }, { ...e, signatures: [{ keyid: 'key-people', sig: 'A' }] }]) assert.equal(codeFor(w, bad), 'envelope_malformed');
  assert.equal(codeFor(w, null), 'decision_required');
  const huge = w.approve(request(), { s: { issues: Array.from({ length: 9000 }, (_, i) => i + 1) } });
  assert.equal(isEnvelope(huge), false);
  assert.equal(codeFor(w, w.approve(request(), { s: { extra: true } })), 'statement_malformed');
  assert.equal(codeFor(w, w.approve(request(), { d: { decided_at: '2030-02-30T00:00:00Z' } })), 'statement_malformed');
  // Signed, but not canonical: two parsers could read it in two ways.
  const text = Buffer.from(e.payload, 'base64').toString().replace('{', '{ ');
  const raw = Buffer.from(text); const pae = Buffer.concat([Buffer.from(`DSSEv1 ${PAYLOAD_TYPE.length} ${PAYLOAD_TYPE} ${raw.length} `), raw]);
  assert.equal(codeFor(w, { ...e, payload: raw.toString('base64'), signatures: [{ keyid: 'key-people', sig: sign(null, pae, w.keys.people.privateKey).toString('base64') }] }), 'signature_invalid');
  for (const bad of [null, {}, request({ authors: [] }), request({ revision: 'main' }), request({ operation: 'deploy' }), request({ audience: 'review' }), { ...request(), extra: 1 }]) assert.equal(codeFor(w, e, bad), 'request_malformed');
});

test('reviewers: unknown, missing, model, author and alias', (t) => {
  const w = world(t); const r = request();
  assert.equal(codeFor(w, w.approve(r, { by: 'nobody' })), 'reviewer_unknown');
  assert.equal(codeFor(w, w.approve(r, { d: { decided_by: null } })), 'statement_malformed');
  assert.equal(codeFor(w, w.approve(r, { by: 'model-reviewer' })), 'reviewer_unknown', 'a model cannot be presented as a person');
  assert.equal(codeFor(w, w.approve(r, { by: 'writer-human', role: 'python-ml-engineer' })), 'reviewer_not_allowed');
  assert.equal(codeFor(w, w.approve(r), request({ authors: ['owner-1'] })), 'reviewer_is_author');
  assert.equal(codeFor(w, w.approve(r, { by: 'owner-1b' }), request({ authors: ['owner-1'] })), 'reviewer_is_author', 'a second name of the author');
  assert.equal(codeFor(w, w.approve(r, { by: 'owner-2' }), request({ authors: ['writer-human'] })), 'reviewer_is_author', 'the writer owns something else');
  const self = request({ actor: 'owner-1b' });
  assert.equal(codeFor(w, w.approve(self), self), 'reviewer_is_author', 'the person who runs it');
  assert.equal(codeFor(w, w.approve(r), request({ authors: ['unregistered'] })), 'author_unknown');
  w.broker().revoke({ kind: 'actor', id: 'owner-1b', reason: 'left', by: 'operator' });
  assert.equal(codeFor(w, w.approve(r)), 'reviewer_withdrawn', 'a revocation covers every name of the person');
  assert.equal(codeFor(w, w.approve(r, { by: 'owner-2' })), null);
});

test('kind, outcome, times and epochs', (t) => {
  const w = world(t); const r = request(); const e = w.approve(r);
  assert.equal(codeFor(w, w.approve(r, { d: { kind: 'review' } })), 'wrong_decision_kind');
  assert.equal(codeFor(w, w.approve(r, { d: { outcome: 'deny' } })), 'not_allowed');
  assert.equal(codeFor(w, w.approve(r, { d: { decided_at: utc(T0 + 1000) } })), 'decision_not_yet_valid');
  assert.equal(codeFor(w, w.approve(r, { d: { expires_at: utc(T0 + 3_600_001) } })), 'decision_lifetime');
  assert.equal(codeFor(w, e, r, { now: T0 + 599_999 }), null);
  assert.equal(codeFor(w, e, r, { now: T0 + 600_000 }), 'decision_expired');
  assert.equal(codeFor(w, e, r, { authorityEpoch: 2 }), 'authority_epoch_changed');
  assert.equal(codeFor(w, w.approve(r, { s: { trust_epoch: 2 } })), 'trust_policy_changed');
  assert.equal(codeFor(w, w.approve(r, { d: { policy_digest: null } })), 'trust_policy_changed');
});

test('a review says what it is worth: model, tool and person stay apart', (t) => {
  const w = world(t); const r = request({ operation: 'task_review', audience: 'scheduler', subject: { kind: 'patch', digest: D('patch') } });
  const see = (o) => { const e = w.approve(r, o); return checkDecision(e, r, { trust: w.ledger.trust, authorityEpoch: 1, now: w.clock.t }); };
  assert.equal(see({ by: 'model-reviewer', role: 'independent-code-reviewer', kind: 'model', signer: 'model' }).assurance, 'model-review');
  assert.equal(see({ by: 'tool-verifier', role: 'test-simulation-engineer', kind: 'tool', signer: 'tool' }).assurance, 'automated-check');
  assert.equal(see({ by: 'model-reviewer', role: 'independent-code-reviewer', kind: 'human', signer: 'model' }).code, 'reviewer_unknown');
  for (const [name, o] of Object.entries(OPERATIONS)) assert.equal(o.person, !['task_review', 'review_abstain'].includes(name), name);
});

test('the trust policy refuses weak, shared and production identities', () => {
  const keys = makeKeys(); const bad = (fn) => { const p = trustPolicy(keys); fn(p); return trustPolicyProblems(p); };
  assert.deepEqual(trustPolicyProblems(trustPolicy(keys)), []);
  assert.deepEqual(bad((p) => { p.environment = 'production'; }), ['only_test_identities_are_enabled']);
  assert.match(bad((p) => { p.issuers['issuer-tool'].keys = [keyEntry('key-tool', keys.model.x)]; }).join(), /key_reused/);
  assert.match(bad((p) => { p.principals['Owner-1'] = p.principals['owner-1']; }).join(), /shape/);
  assert.match(bad((p) => { p.principals['model-Writer'] = p.principals['model-writer']; }).join(), /differs_only_in_case/);
  assert.match(bad((p) => { p.principals['model-writer'].identity = 'owner-1'; }).join(), /one_identity_two_kinds/);
  assert.match(bad((p) => { p.principals['model-writer'].roles = ['human-owner']; }).join(), /owner_is_not_human/);
  assert.match(bad((p) => { p.operations.deploy = p.operations.pr_submit; }).join(), /operations/);
  assert.match(bad((p) => { p.issuers['issuer-tool'].keys[0].public_key = Buffer.alloc(32).toString('base64url'); }).join(), /key_weak/);
  assert.equal(publicKeyFrom(Buffer.from([1, ...Array(31).fill(0)]).toString('base64url')), null, 'the neutral point accepts forged signatures');
  const p = trustPolicy(keys); const trust = loadTrustPolicy(p); p.principals['owner-1'].status = 'withdrawn';
  assert.equal(trust.principal('owner-1').status, 'active', 'later edits of the object do not count');
  assert.throws(() => loadTrustPolicy({ ...p, epoch: 0, leaked: 'password=hunter2hunter2' }), (e) => e.code === 'trust_policy_invalid' && !e.message.includes('hunter2'));
});

test('an operation key names the effect, not the approval', () => {
  const k = operationKey(request());
  assert.equal(operationKey(request({ authors: ['host-1'], issue: 3, purpose: 'submit', actor: 'tool-verifier' })), k);
  for (const change of [{ input_digest: D('x') }, { patch_digest: D('x') }, { revision: 'b'.repeat(40) }, { task_id: 'task.two' }, { repo: `${REPO}2` }]) assert.notEqual(operationKey(request(change)), k);
});

test('a real effect is refused before the decision is used', async (t) => {
  const w = world(t); const r = request(); const e = w.approve(r); const x = target();
  for (const scope of [undefined, 'live', 'external']) assert.equal((await w.ledger.run(e, r, { ...x, scope })).code, 'real_effect_not_authorized');
  assert.equal((await w.ledger.run(e, r, x)).status, 'done');
});
