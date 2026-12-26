// Which code acts on somebody's decision, and that a decision for one
// consequence is useless for every other.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import * as adapters from '../../src/authority/adapters.mjs';
import { checkDecision } from '../../src/authority/decision.mjs';
import { LIFECYCLE, OPERATIONS } from '../../src/authority/trust-policy.mjs';
import { D, request, world } from './fixtures/kit.mjs';

const root = new URL('../../', import.meta.url);
const { paths } = JSON.parse(readFileSync(new URL('src/authority/decisions.v1.json', root), 'utf8'));
const ACTS = /\bdecisionAllows\(|\bdecisionFrom\(|\bauthenticate\b|\bverifyDecision\b|\bauthority\.verify\(|\bcheckDecision\(|\bnew TaskStore\(/;
// The definitions themselves, and this module.
const NOT = /^src\/(authority\/|contracts\/index\.mjs$|intake\/kit\.mjs$)/;

test('every place that acts on a decision is listed with what it needs', () => {
  const found = ['src', 'evaluation', 'intake', 'benchmarks', 'ops', 'policy'].flatMap((d) => readdirSync(new URL(`${d}/`, root), { recursive: true }).map((f) => `${d}/${f}`))
    .filter((f) => f.endsWith('.mjs') && !NOT.test(f) && ACTS.test(readFileSync(new URL(f, root), 'utf8')));
  const listed = new Set(paths.map((p) => p.file)); assert.equal(listed.size, paths.length);
  assert.deepEqual(found.filter((f) => !listed.has(f)), [], 'add the file to src/authority/decisions.v1.json, or ask the owner of #47');
  for (const p of paths) {
    // pending: the pull request that brings the file, or that makes an existing file act on a decision.
    assert.ok(found.includes(p.file) || Number.isInteger(p.pending), `${p.file} is gone or no longer acts on a decision`);
    assert.ok(['signed', 'simulated', 'policy', 'git', 'report'].includes(p.needs), p.file);
    // Whatever needs a signature has an operation and an adapter, or says what is missing.
    if (p.needs === 'signed') assert.ok((Object.hasOwn(OPERATIONS, p.operation ?? '') && typeof adapters[p.adapter] === 'function') || p.open, p.file);
    if (p.needs === 'signed' && p.without !== 'refused') assert.ok(p.open, `${p.file} takes unsigned decisions and says why`);
  }
});

const SUBJECTS = Object.fromEntries(Object.entries(OPERATIONS).map(([name, o]) => [name, o.subjects[0]]));
const SIGN = { 'model-reviewer': { by: 'model-reviewer', role: 'independent-code-reviewer', kind: 'model', signer: 'model' } };
const ask = (operation) => request({ operation, audience: OPERATIONS[operation].audience, subject: { kind: SUBJECTS[operation], digest: D('same') } });
const how = (operation) => ({ ...(OPERATIONS[operation].person ? {} : SIGN['model-reviewer']), d: { outcome: OPERATIONS[operation].outcomes[0] } });

test('a signature for one operation never counts for another, also when everything else is the same', (t) => {
  const w = world(t); const names = Object.keys(OPERATIONS); let tried = 0;
  const check = (envelope, r) => checkDecision(envelope, r, { trust: w.ledger.trust, authorityEpoch: 1, now: w.clock.t }).code;
  for (const signed of names) {
    const e = w.approve(ask(signed), how(signed)); assert.equal(check(e, ask(signed)), null, signed);
    for (const other of names) {
      if (other === signed) continue;
      // Even with audience and subject of the signed one, so that only the operation differs.
      for (const r of [ask(other), { ...ask(signed), operation: other }]) { assert.notEqual(check(e, r), null, `${signed} used for ${other}`); tried += 1; }
    }
  }
  assert.equal(tried, 2 * names.length * (names.length - 1));
});

test('each step of the lifecycle has its own operation, and the owner can give each to other people', (t) => {
  assert.equal(new Set(Object.values(LIFECYCLE)).size, Object.keys(LIFECYCLE).length);
  for (const name of Object.values(LIFECYCLE)) assert.deepEqual([OPERATIONS[name].audience, OPERATIONS[name].person], ['operations', true], name);
  // A policy that does not name an operation does not allow it. Nothing is enabled by adding it to the code.
  const all = world(t).policy.operations; const { workflow_rollback: _r, ...some } = all; const w = world(t, { policy: { top: { operations: some } } });
  const code = (op) => w.ledger.begin(w.approve(ask(op)), ask(op));
  assert.equal(code('workflow_rollback').code, 'operation_not_enabled'); assert.equal(code('workflow_restart').status, 'started');
});

test('an abstention is signed, says nothing in favour, and cannot be passed off as a review', (t) => {
  const w = world(t); const r = ask('review_abstain'); const review = ask('task_review'); const sign = (q, outcome) => w.approve(q, { ...SIGN['model-reviewer'], d: { outcome } });
  assert.equal(w.ledger.begin(sign(review, 'abstain'), review).code, 'not_allowed');
  for (const outcome of ['allow', 'deny']) assert.equal(w.ledger.begin(sign(r, outcome), r).code, 'not_allowed');
  assert.equal(w.ledger.begin(sign(r, 'abstain'), review).code, 'wrong_operation');
  assert.equal(w.ledger.begin(sign(r, 'abstain'), r).status, 'started');
  assert.equal(w.ledger.begin(sign(review, 'allow'), review).status, 'started', 'the real review is still possible');
});
