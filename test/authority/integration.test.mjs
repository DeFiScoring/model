// The real modules of other issues behind the authority. A module that is
// not on this branch yet is reported as skipped with its pull request; a
// skipped test shows nothing about that module.
import assert from 'node:assert/strict';
import { copyFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { createAdmission, createHostedGate, createScheduler, directKeys } from '../../src/authority/adapters.mjs';
import { digest } from '../../src/lib/canonical.mjs';
import { DsiError } from '../../src/lib/errors.mjs';
import { signReceipt } from '../../src/review/receipt.mjs';
import { context, utc, world } from './fixtures/kit.mjs';

const at = (p) => new URL(`../../${p}`, import.meta.url);
const needs = (pr, ...files) => ({ skip: files.every((f) => existsSync(at(f))) ? false : `needs PR ${pr}, which is not on this branch` });
const load = (p) => import(at(p).href);
const MODEL = { by: 'model-reviewer', role: 'independent-code-reviewer', kind: 'model', signer: 'model' };
const TOOL = { by: 'tool-verifier', role: 'test-simulation-engineer', kind: 'tool', signer: 'tool' };
const SECURITY = { by: 'tool-security', role: 'security-reviewer', kind: 'tool', signer: 'security' };

async function scheduler(t, options = {}) {
  const { TaskStore, returnSubject } = await load('src/orchestration/store.mjs'); const { samples } = await load('test/support/samples.mjs');
  const w = world(t, options);
  const file = join(w.root, 'tasks', 'tasks.sqlite'); const { mkdirSync } = await import('node:fs'); mkdirSync(join(w.root, 'tasks'));
  let raw; const open = () => createScheduler({ ledger: w.ledger, returnSubject, openStore: (authenticate) => { raw = new TaskStore(file, { anchor: join(w.root, 'floor', 'tasks.json'), authenticate }); return raw; }, verifiers: directKeys(w.ledger.trust, w.clock.t), host: { actor: 'host-1', purpose: 'delivery', issueOf: () => 47 } });
  mkdirSync(join(w.root, 'floor')); let s = open(); t.after(() => raw.close());
  const now = () => utc(w.clock.t); const lead = { id: 'host-1', role: 'lead-orchestrator', kind: 'tool' }; const writer = { id: 'model-writer', role: 'typescript-cloudflare-engineer', kind: 'model' };
  const seal = (id) => {
    const x = { ...structuredClone(samples.task), id: `task.${id}`, state: 'proposed', scope: { read: ['src/'], write: [`src/${id}/`], exclude: [] } };
    s.store.propose(x, lead, now()); s.store.accept(x.id, lead, now());
    const { fencing_token: k } = s.store.lease(x.id, { worktree: `wt.${x.id}`, actor: writer, ttlMs: 60_000 }, now()); s.store.start(x.id, writer, now(), k);
    const candidate = s.store.submit(x.id, writer, k, { patch: id }, now());
    const receipt = { ...structuredClone(samples.receipt), task_id: x.id, subject: { kind: 'patch', digest: candidate }, repo: x.target.repo, base_sha: x.target.base_sha, author: writer, verifier: { id: 'tool-verifier', role: 'test-simulation-engineer', kind: 'tool' } };
    return { id: x.id, candidate, receipt, signed: signReceipt(receipt, w.keys.tool.privateKey) };
  };
  return { w, file, seal, lead, writer, now, get s() { return s; }, restart() { raw.close(); s = open(); return s; } };
}

test('scheduler: reviews need a signature, for this task, and are recorded as what they are', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t); const { w, s } = o; const a = o.seal('a'); const b = o.seal('b');
  const verify = (x, how = TOOL) => ({ envelope: w.approve(s.reviewRequest(x.id, 'verification', x.signed), how), receipt: x.signed });
  assert.throws(() => s.store.review(a.id, 'verification', verify(a), o.now()), { code: 'authenticator_context_missing' }, 'nobody goes around the ledger');
  const va = verify(a);
  assert.equal((await s.review(b.id, 'verification', va)).code, 'wrong_task');
  assert.equal((await s.review(a.id, 'verification', { ...va, receipt: a.receipt })).code, 'input_changed');
  const forged = signReceipt(a.receipt, w.keys.stranger.privateKey);
  const bad = await s.review(a.id, 'verification', { envelope: w.approve(s.reviewRequest(a.id, 'verification', forged), TOOL), receipt: forged });
  assert.deepEqual([bad.status, bad.code], ['not_done', 'receipt_signature']);
  assert.equal((await s.review(a.id, 'verification', { ...va, envelope: w.approve(s.reviewRequest(a.id, 'verification', a.signed), { by: 'model-writer', role: 'python-ml-engineer', kind: 'model', signer: 'model' }) })).code, 'reviewer_unknown');
  const done = await s.review(a.id, 'verification', va);
  assert.deepEqual([done.status, done.assurance], ['done', 'automated-check']);
  assert.equal((await s.review(a.id, 'verification', va)).status, 'already_done');
  assert.deepEqual(s.store.reviews(a.id).map((r) => [r.kind, r.authenticated]), [['verification', true]]);
  assert.equal(o.restart().store.reviews(a.id).length, 1);
});

test('scheduler: a receipt of a verifier whose key or name was withdrawn counts for nobody', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  for (const gone of [{ kind: 'signing-key', id: 'key-tool' }, { kind: 'actor', id: 'tool-verifier' }]) {
    const o = await scheduler(t); const { w, s } = o; const a = o.seal('a'); assert.equal(directKeys(w.ledger.trust, w.clock.t)['tool-verifier'].key_id, 'key-tool');
    // Somebody else signs the review, so only the receipt is at fault.
    const envelope = w.approve(s.reviewRequest(a.id, 'verification', a.signed), SECURITY); w.broker().revoke({ ...gone, by: 'owner-1', reason: 'stolen' });
    const out = await s.review(a.id, 'verification', { envelope, receipt: a.signed }); assert.deepEqual([out.status, out.code], ['not_done', 'verifier_withdrawn'], gone.kind); assert.equal(s.store.reviews(a.id).length, 0);
  }
});

test('scheduler: two names of one reviewer are still one review', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t, { policy: { principals: { 'tool-security': { identity: 'tool-v', kind: 'tool', roles: ['security-reviewer'], status: 'active' } } } }); const { w, s } = o; const a = o.seal('a');
  const go = (kind, how, receipt = null) => s.review(a.id, kind, { envelope: w.approve(s.reviewRequest(a.id, kind, receipt), how), receipt });
  assert.equal((await go('verification', TOOL, a.signed)).status, 'done');
  const second = await go('security', SECURITY); assert.deepEqual([second.status, second.code, s.store.get(a.id).state], ['not_done', 'reviewer_counted_twice', 'running']);
});

test('scheduler: only a person settles a disagreement, once', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t); const { w, s } = o; const a = o.seal('a'); const reviewed = (kind, how, x) => s.review(a.id, kind, { envelope: w.approve(s.reviewRequest(a.id, kind, x), how), receipt: x });
  assert.equal((await s.resolve(a.id, { envelope: w.approve(s.resolveRequest(a.id)) })).code, 'wrong_state', 'nothing to settle yet');
  await reviewed('verification', TOOL, a.signed);
  assert.deepEqual([(await reviewed('security', MODEL)).code, s.store.get(a.id).state], ['role_cannot_review', 'running'], 'the rules of the store still apply');
  assert.equal((await reviewed('security', { ...SECURITY, d: { outcome: 'deny' } })).status, 'done');
  assert.equal(s.store.get(a.id).state, 'awaiting_human');
  const r = s.resolveRequest(a.id); const go = (how) => s.resolve(a.id, { envelope: w.approve(r, how) });
  assert.equal((await go({ ...SECURITY, d: { kind: 'review' } })).code, 'wrong_decision_kind');
  assert.equal((await go({ signer: 'stranger', keyid: 'key-people', issuer: 'issuer-people' })).code, 'signature_invalid');
  const e = w.approve(r); const done = await s.resolve(a.id, { envelope: e });
  assert.deepEqual([done.status, done.assurance, s.store.get(a.id).state], ['done', 'human-approval', 'verified']);
  assert.equal((await s.resolve(a.id, { envelope: e })).status, 'refused');
});

test('scheduler: a reviewer does not settle their own disagreement under a second name', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  // owner-1 reviewed as "sec-human", which the policy knows as the same person.
  const o = await scheduler(t, { policy: { principals: { 'sec-human': { identity: 'owner-1', kind: 'human', roles: ['security-reviewer'], status: 'active' } } } }); const { w, s } = o; const a = o.seal('a');
  const review = (kind, how, x = null) => s.review(a.id, kind, { envelope: w.approve(s.reviewRequest(a.id, kind, x), how), receipt: x });
  assert.equal((await review('verification', TOOL, a.signed)).status, 'done'); assert.equal((await review('security', { by: 'sec-human', role: 'security-reviewer', d: { outcome: 'deny' } })).status, 'done');
  const settle = (by) => s.resolve(a.id, { envelope: w.approve(s.resolveRequest(a.id), { by }) });
  for (const by of ['owner-1', 'owner-1b']) { const out = await settle(by); assert.deepEqual([out.status, out.code, s.store.get(a.id).state], ['refused', 'reviewer_is_author', 'awaiting_human'], by); }
  assert.equal((await settle('owner-2')).status, 'done'); assert.equal(s.store.get(a.id).state, 'verified');
});

test('scheduler: a person signs what happened to an unfinished write, and nobody can state it otherwise', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  for (const happened of [true, false]) {
    const o = await scheduler(t); const { samples } = await load('test/support/samples.mjs'); const { w, s } = o; const id = 'task.crash';
    s.store.propose({ ...structuredClone(samples.task), id, state: 'proposed', scope: { read: ['src/'], write: ['src/crash/'], exclude: [] } }, o.lead, o.now()); s.store.accept(id, o.lead, o.now());
    const { fencing_token: k } = s.store.lease(id, { worktree: 'wt.crash', actor: o.writer, ttlMs: 60_000 }, o.now()); s.store.start(id, o.writer, o.now(), k);
    // The writer announced a write and crashed. Its second attempt cannot know whether the first one arrived.
    s.store.beginEffect(id, o.writer, k, 'write-1', { n: 1 }, o.now()); assert.throws(() => s.store.beginEffect(id, o.writer, k, 'write-1', { n: 1 }, o.now()), { code: 'effect_uncertain' });
    const effects = { 'write-1': { done: happened } }; const signed = w.approve(s.resolveRequest(id, effects));
    const other = await s.resolve(id, { envelope: signed, effects: { 'write-1': { done: !happened } } }); assert.equal(other.status, 'refused'); assert.ok(['input_changed', 'subject_changed'].includes(other.code), other.code);
    const silent = await s.resolve(id, { envelope: w.approve(s.resolveRequest(id)) }); assert.deepEqual([silent.status, silent.code, s.store.get(id).state], ['not_done', 'effect_outcome_required', 'awaiting_human']);
    assert.equal((await s.resolve(id, { envelope: signed, effects })).status, 'done'); assert.equal(s.store.get(id).state, 'scoped');
  }
});

test('scheduler: a settlement that somebody else overtook is not recorded as this one', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t); const { samples } = await load('test/support/samples.mjs'); const { w, s } = o; const id = 'task.crash';
  s.store.propose({ ...structuredClone(samples.task), id, state: 'proposed', scope: { read: ['src/'], write: ['src/crash/'], exclude: [] } }, o.lead, o.now()); s.store.accept(id, o.lead, o.now());
  const { fencing_token: k } = s.store.lease(id, { worktree: 'wt.crash', actor: o.writer, ttlMs: 60_000 }, o.now()); s.store.start(id, o.writer, o.now(), k);
  s.store.beginEffect(id, o.writer, k, 'write-1', { n: 1 }, o.now()); assert.throws(() => s.store.beginEffect(id, o.writer, k, 'write-1', { n: 1 }, o.now()), { code: 'effect_uncertain' });
  const effects = { 'write-1': { done: true } }; const request = s.resolveRequest(id, effects); const envelope = w.approve(request);
  // Another process cancels the task after the approval was used and before the store settles.
  const check = w.ledger.check.bind(w.ledger); w.ledger.check = (x) => { const why = check(x); s.store.cancel(id, o.lead, o.now()); return why; };
  const out = await s.resolve(id, { envelope, effects }); delete w.ledger.check;
  assert.deepEqual([out.status, out.code, w.ledger.standing(request)], ['not_done', 'wrong_state', 'not_recorded']);
});

test('scheduler: a settlement by another person does not count for one that failed without a refusal', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  // The store settles for owner-2, or for owner-1 as asked, and then the call fails as it does on a held lock.
  // earlier: the same signer had settled in the same moment, before this call. late: the time does not fit. refused: the store says no.
  for (const [by, want, how = null] of [['owner-2', 'not_done'], ['owner-1', 'done'], ['owner-1', 'not_done', 'earlier'], ['owner-1', 'not_done', 'late'], ['owner-1', 'not_done', 'refused']]) {
    const o = await scheduler(t); const { samples } = await load('test/support/samples.mjs'); const { w } = o; const id = 'task.one'; const events = [];
    const task = { ...structuredClone(samples.task), id, state: 'awaiting_human' };
    const s = createScheduler({ ledger: w.ledger, verifiers: {}, host: { actor: 'host-1', purpose: 'delivery', issueOf: () => 47 }, openStore: (authenticate) => ({ get: () => task, candidate: () => null, reviews: () => [], events: () => events, resolve(_id, envelope, at) { authenticate(envelope, { purpose: 'human-approval' }); if (how === 'earlier') events.length = 0; events.push({ type: 'human_returned', actor: by, at: how === 'late' ? `${at}x` : at }); throw how === 'refused' ? new DsiError('refused', 'wrong_state') : Object.assign(new Error('busy'), { code: 'ERR_SQLITE_ERROR' }); } }) });
    if (how === 'earlier') events.push({}); const out = await s.resolve(id, { envelope: w.approve(s.resolveRequest(id)) }); assert.equal(out.status, want, `${by} ${how}`);
  }
});

test('scheduler: a restored store that somebody else adopted first is not adopted twice', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t); const { w } = o; const bak = `${o.file}.bak`; o.seal('a'); copyFileSync(o.file, bak); o.s.store.cancel('task.a', o.lead, o.now()); copyFileSync(bak, o.file);
  const s = o.restart(); const { purpose: _p, actor: _a, ...rest } = context(); const e = w.approve(s.adoptRequest(rest)); let once = true;
  const real = s.store.adoptRestored.bind(s.store); s.store.adoptRestored = (...a) => { if (once) { once = false; real(...a); } return real(...a); };
  const out = await s.adopt(e, rest); assert.deepEqual([out.status, out.code], ['not_done', 'nothing_was_restored']);
  // Adopted by somebody, and this call failed without a refusal: nobody can tell whose adoption it was.
  const o2 = await scheduler(t); const bak2 = `${o2.file}.bak`; o2.seal('a'); copyFileSync(o2.file, bak2); o2.s.store.cancel('task.a', o2.lead, o2.now()); copyFileSync(bak2, o2.file); const s2 = o2.restart(); const e2 = o2.w.approve(s2.adoptRequest(rest));
  const adopt = s2.store.adoptRestored.bind(s2.store); s2.store.adoptRestored = (...a) => { adopt(...a); throw new Error('busy'); }; assert.equal((await s2.adopt(e2, rest)).status, 'unknown');
  // It failed before anything was adopted: the store still waits.
  const o3 = await scheduler(t); const bak3 = `${o3.file}.bak`; o3.seal('a'); copyFileSync(o3.file, bak3); o3.s.store.cancel('task.a', o3.lead, o3.now()); copyFileSync(bak3, o3.file); const s3 = o3.restart(); const e3 = o3.w.approve(s3.adoptRequest(rest));
  s3.store.adoptRestored = () => { throw new Error('busy'); }; assert.equal((await s3.adopt(e3, rest)).status, 'not_done');
});

test('scheduler: a store that was opened without the check never yields a signed review', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t); const { w } = o; const a = o.seal('a');
  const deaf = createScheduler({ ledger: w.ledger, openStore: () => new Proxy(o.s.store, { get: (x, k) => (k === 'review' ? () => 'stored' : typeof x[k] === 'function' ? x[k].bind(x) : x[k]) }), verifiers: directKeys(w.ledger.trust, w.clock.t), host: { actor: 'host-1', purpose: 'delivery', issueOf: () => 47 } });
  const r = deaf.reviewRequest(a.id, 'verification', a.signed); const out = await deaf.review(a.id, 'verification', { envelope: w.approve(r, TOOL), receipt: a.signed });
  assert.equal(out.code, 'authentication_missing'); assert.equal(w.ledger.standing(r), 'not_recorded');
});

test('scheduler: a restored task store is adopted by a signed decision', needs(39, 'src/orchestration/store.mjs'), async (t) => {
  const o = await scheduler(t); const { w } = o; const bak = `${o.file}.bak`; o.seal('a'); copyFileSync(o.file, bak); o.s.store.cancel('task.a', o.lead, o.now());
  copyFileSync(bak, o.file); const s = o.restart(); const ctx = context();
  const { purpose: _p, actor: _a, ...rest } = ctx; const e = w.approve(s.adoptRequest(rest));
  assert.throws(() => s.store.adoptRestored(e, o.now()), { code: 'authenticator_context_missing' });
  assert.equal((await s.adopt(w.approve(s.adoptRequest(rest), { by: 'nobody' }), rest)).code, 'reviewer_unknown');
  assert.equal((await s.adopt(e, rest)).status, 'done');
  assert.equal(s.store.get('task.a').state, 'awaiting_human');
  assert.equal((await s.resolve('task.a', { envelope: w.approve(s.resolveRequest('task.a')) })).code, 'review_missing');
});

test('knowledge: an unsigned or self-made admission is refused, a signed one is admitted once', needs(44, 'src/knowledge/release/record.mjs', 'src/intake/importer.mjs'), async (t) => {
  const { admissionSubject, admit } = await load('src/knowledge/release/record.mjs'); const { importExport, listCandidates, resolveCitation, currentCandidate } = await load('src/intake/importer.mjs');
  const { channel, framingFor, grantFor } = await load('test/knowledge/support/release.mjs'); const { exclusionList } = await load('src/knowledge/release/exclusion.mjs');
  const { parseMember } = await load('src/intake/parsers/index.mjs'); const { makeExport } = await load('test/intake/support/export.mjs');
  const w = world(t, { start: Date.parse('2026-02-01T00:00:00Z') }); const { intake } = channel(t);
  importExport({ store: intake, parse: (m) => ({ ok: true, result: parseMember(m) }), ...makeExport([{ path: 'a.md', data: 'Synthetic passage about limits.' }]) });
  const [candidate] = listCandidates(intake); const grant = grantFor(candidate.citation.source_id); const framing = framingFor();
  const input = { candidate, grant, framing, decision_id: 1, exclusion: exclusionList({ version: 'none' }), resolve: (x) => resolveCitation(intake, x), current: (x) => currentCandidate(intake, x), at: '2026-02-01T00:00:00Z' };
  // The host maps the names in the material to registered people.
  const gate = createAdmission({ ledger: w.ledger, operation: 'knowledge_admit', admit, subjectOf: admissionSubject, authorsOf: () => ['owner-2'], probe: () => 'not_done' }); const { authors: _x, ...ctx } = context({ purpose: 'delivery' });
  const r = gate.requestFor(input, ctx); const e = w.approve(r);
  assert.equal((await gate.admit(input, null, ctx)).code, 'decision_required');
  assert.equal((await gate.admit(input, w.approve(r, { by: 'owner-2' }), ctx)).code, 'reviewer_is_author');
  assert.equal((await gate.admit({ ...input, framing: framingFor({ title: 'Changed' }) }, e, ctx)).code, 'input_changed');
  const out = await gate.admit(input, e, ctx);
  assert.deepEqual([out.status, out.result.class], ['done', 'admitted-knowledge']);
  assert.equal((await gate.admit(input, e, ctx)).status, 'already_done');
});

test('memory: an experience is admitted once by a registered person', needs(44, 'src/memory/admission.mjs'), async (t) => {
  const { createImpactMap } = await load('src/knowledge/release/impact.mjs'); const { exclusionList } = await load('src/knowledge/release/exclusion.mjs'); const { experienceSubject } = await load('src/memory/admission.mjs'); const { openMemory } = await load('src/memory/store.mjs'); const { samples } = await load('test/support/samples.mjs');
  const start = Date.parse('2026-02-01T00:00:00Z'); const w = world(t, { start });
  let gate; const m = openMemory({ authenticate: (...a) => gate.authenticate(...a), attempts: join(w.root, 'attempts'), verified: join(w.root, 'verified'), watermarks: join(w.root, 'marks'), impact: createImpactMap(), revocations: () => ({ sequence: 1, withdrawn: [] }), exclusion: exclusionList({ version: 'none' }), now: w.now });
  const experience = { schema: 'dsi.experience.v1', id: 'exp.clock', kind: 'decision', task_id: 'task.one', repo: 'example/synthetic', proposed_by: { id: 'model-writer' }, scope: ['src/a.mjs'], counterevidence: ['None found.'], valid_from: '2026-01-03T00:00:00Z', review_expires_at: '2027-01-01T00:00:00Z', supersedes: null, parents: [], body: { statement: 'The limiter reads block time.', rationale: 'The wall clock can move.', rejected_options: [], citations: [samples.citation] } };
  const input = { experience, receipts: [], at: utc(start) };
  gate = createAdmission({ ledger: w.ledger, operation: 'experience_admit', admit: (x) => m.admit(x), subjectOf: (x) => experienceSubject(x.experience, x.receipts), authorsOf: (x) => [x.experience.proposed_by.id] }); const { authors: _x, ...ctx } = context({ purpose: 'delivery' });
  const e = w.approve(gate.requestFor(input, ctx));
  assert.equal((await gate.admit({ ...input, experience: { ...experience, scope: ['src/b.mjs'] } }, e, ctx)).code, 'input_changed');
  const out = await gate.admit(input, e, ctx);
  assert.deepEqual([out.status, out.result?.status], ['done', 'admitted']);
  const other = { ...input, experience: { ...experience, id: 'exp.other' } };
  const made = { schema: 'dsi.decision.v1', id: 'decision.made-up', kind: 'human-approval', subject: { kind: 'evidence', digest: digest(experienceSubject(other.experience, [])) }, outcome: 'allow', reason: 'fine', decided_by: { id: 'owner-1', role: 'human-owner', kind: 'human' }, policy_digest: null, evidence_ids: [], decided_at: utc(start), expires_at: utc(start + 60_000) };
  assert.throws(() => m.admit({ ...other, decision: made }), { code: 'authenticator_context_missing' }, 'a decision that the caller wrote');
  assert.throws(() => m.admit({ ...other, decision: e }), { code: 'authenticator_context_missing' }, 'a real envelope outside the ledger');
  assert.equal((await gate.admit(input, e, ctx)).status, 'already_done');
});

test('hosted stub: a consent stays used after a restart, and a timeout is not repeated', needs(37, 'src/routing/hosted.mjs'), async (t) => {
  const { consentSubject, createHosted } = await load('src/routing/hosted.mjs'); const w = world(t); const P = '1'.repeat(64);
  const req = (o = {}) => ({ destination: 'api.example.com', model_id: 'example/model-1', payload: 'Explain this synthetic function.', purpose: 'second_opinion', terms_digest: P, token_cap: 1000, cash_cap_micros: 5000, currency: 'USD', expires_at: utc(w.clock.t + 3_000_000), policy_digest: P, ...o });
  const calls = []; let reply = {};
  const transport = { stub: true, async send(x) { calls.push(x.payload); if (reply === 'hang') return new Promise(() => {}); return { model_id: x.model_id, tokens: 10, cost_micros: 5, text: 'ok', ...reply }; } };
  // A new process has a new stub with an empty memory.
  const gate = ({ transport: other = transport } = {}) => createHostedGate({ ledger: w.ledger, consentSubject, open: (guard) => createHosted({ enabled: true, transport: guard(other), policy_digest: P }) });
  const opts = { classification: 'public', price_micros_per_1k_tokens: 1000, timeout_ms: 30 }; const ctx = context(); const r = req(); const e = w.approve(gate().requestFor(r, ctx));
  assert.equal((await gate().send(req({ payload: 'Another text.' }), e, ctx, opts)).code, 'input_changed');
  const out = await gate().send(r, e, ctx, opts);
  assert.deepEqual([out.status, out.result.ok, out.scope, out.qualified], ['done', true, 'simulated', false]);
  assert.equal((await gate().send(r, e, ctx, opts)).status, 'already_done');
  const real = req({ token_cap: 900 }); const x = await gate({ transport: { send() { calls.push('real'); } } }).send(real, w.approve(gate().requestFor(real, ctx)), ctx, opts);
  assert.deepEqual([x.status, x.code], ['not_done', 'real_transfer_not_authorized']);
  reply = 'hang'; const slow = req({ token_cap: 800 }); const e2 = w.approve(gate().requestFor(slow, ctx));
  assert.deepEqual([(await gate().send(slow, e2, ctx, opts)).status, (await gate().send(slow, w.approve(gate().requestFor(slow, ctx)), ctx, opts)).status], ['unknown', 'unknown']);
  assert.equal(calls.length, 2);
  // A service that sends more than once gets one call through, and the rest is refused.
  const got = []; const twice = createHostedGate({ ledger: w.ledger, consentSubject, open: (guard) => { const g = guard({ stub: true, send: (x) => { got.push(x); return 'ok'; } }); return { async send() { g.send('one'); g.send('two'); return { ok: true, sent: true }; } }; } });
  const again = req({ token_cap: 600 }); const y = await twice.send(again, w.approve(twice.requestFor(again, ctx)), ctx, opts); assert.deepEqual([y.status, y.code, got], ['unknown', 'consent_already_used', ['one']]);
  // A decision that the caller wrote is enough for the stub itself, but it reaches no transport.
  const direct = req({ token_cap: 700 }); const at = utc(w.clock.t);
  const made = { schema: 'dsi.decision.v1', id: 'decision.made-up', kind: 'human-approval', subject: { kind: 'permission', digest: digest(consentSubject(direct)) }, outcome: 'allow', reason: 'fine', decided_by: { id: 'owner-1', role: 'human-owner', kind: 'human' }, policy_digest: null, evidence_ids: [], decided_at: at, expires_at: utc(w.clock.t + 60_000) };
  assert.deepEqual([(await gate().hosted.send(direct, { ...opts, decision: made, at })).ok, calls.length], [false, 2]);
});
