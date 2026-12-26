// Fresh attempts against earlier defects: one changed field, wrong types,
// deep or huge input, and refusals that leave no trace. Seeded, so a failure
// can be repeated.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { sha256 } from '../../src/lib/canonical.mjs';
import { harness } from '../capabilities/fixtures/broker-harness.mjs';
import { D, request, target, world } from './fixtures/kit.mjs';

const pick = (seed) => { let n = 0; return (list) => list[parseInt(sha256(`${seed}:${n++}`).slice(0, 8), 16) % list.length]; };
const ODD = [null, undefined, '', 0, -1, 1.5, NaN, Infinity, 2 ** 53, true, [], {}, 'x'.repeat(100_000), '\u202e', '__proto__', { toString: () => 'allow' }, ['allow'], 'owner-1', 'deploy', '../../etc/passwd', '2026-01-01T00:00:00Z'];
const deep = (n) => { let x = {}; const top = x; for (let i = 0; i < n; i++) { x.a = {}; x = x.a; } return top; };
/** Every path to a leaf or an object in x. */
const paths = (x, at = []) => (x !== null && typeof x === 'object' ? [...(at.length ? [at] : []), ...Object.keys(x).flatMap((k) => paths(x[k], [...at, k]))] : [at]);
const put = (x, path, v) => { const c = structuredClone(x); let o = c; for (const k of path.slice(0, -1)) o = o[k]; o[path.at(-1)] = v; return c; };
const get = (x, path) => path.reduce((o, k) => o[k], x);

test('broker: no single change of an allowed request turns into a use of its grant', (t) => {
  const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); const p = pick('grant'); let tried = 0;
  // These may change: they are no part of the effect. See requestBinding().
  const free = new Set(['permission.id', 'permission.requested_at', 'permission.expires_at', 'permission.approval_digest', 'session', 'lease', 'approval']);
  for (const path of paths(r)) {
    if (free.has(path.join('.'))) continue;
    for (let i = 0; i < 6; i++) {
      const v = p(ODD); if (Object.is(v, get(r, path)) || JSON.stringify(v) === JSON.stringify(get(r, path))) continue;
      const d = h.broker.redeem(grant.grant_id, put(r, path, v)); assert.equal(d.decision, 'deny', path.join('.')); assert.ok(['grant_mismatch', 'request_malformed'].includes(d.code), d.code); tried += 1;
    }
  }
  assert.ok(tried > 80, `${tried} changes`);
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'allowed', 'the refusals used nothing up');
});

test('broker: odd, deep and huge requests are refused, never thrown, and each leaves an audit entry', (t) => {
  const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const p = pick('odd'); const ids = new Set(); let asked = 0;
  const all = [...paths(r).flatMap((path) => Array.from({ length: 4 }, () => [put(r, path, p(ODD)), path.join('.')])), ...[...ODD, deep(20_000), { ...r, permission: deep(20_000) }, { ...r, permission: { ...r.permission, paths: Array(200_000).fill('product-snapshot/a') } }, { ...r, approval: deep(20_000) }].map((x) => [x, null])];
  const before = h.authority.floor().audit_seq;
  // Only a label, and limits that are smaller than what the role may ask for, can change without a refusal.
  const harmless = /^permission\.(id|max_bytes|budget\.max_\w+)$/;
  for (const [x, changed] of all) {
    const d = h.broker.authorize(x); asked += 1;
    assert.ok(['allow', 'deny'].includes(d.decision)); assert.ok(d.audit_id, d.code); ids.add(d.audit_id);
    if (d.decision === 'allow') assert.ok(harmless.test(changed ?? '') || JSON.stringify(x) === JSON.stringify(r), `${changed} changed and it was allowed`);
  }
  assert.ok(asked > 20); assert.equal(ids.size, asked, 'one entry each');
  assert.ok(h.authority.floor().audit_seq - before >= asked); assert.equal(h.authority.verifyAudit().ok, true);
  const largest = h.authority.get('SELECT MAX(LENGTH(body)) n FROM audit').n; assert.ok(largest < 4096, `an entry has ${largest} characters`);
});

test('ledger: one signature and 400 changed requests or envelopes give one effect', async (t) => {
  const w = world(t); const r = request(); const e = w.approve(r); const x = target(); const p = pick('ledger'); let tried = 0;
  const bytes = Buffer.from(e.payload, 'base64');
  const jobs = [
    ...paths(r).flatMap((path) => Array.from({ length: 12 }, () => [e, put(r, path, p(ODD))])),
    ...Array.from({ length: 200 }, (_, i) => { const b = Buffer.from(bytes); b[(i * 7919) % b.length] ^= 1 << (i % 8); return [{ ...e, payload: b.toString('base64') }, r]; }),
    ...paths(e).flatMap((path) => ODD.slice(0, 12).map((v) => [put(e, path, v), r])), [deep(20_000), r], [e, deep(20_000)], [{ ...e, payload: 'A'.repeat(3_000_000) }, r],
  ].filter(([a, b]) => JSON.stringify([a, b].map((v) => (v?.a ? 'deep' : v))) !== JSON.stringify([e, r]));
  for (const [envelope, q] of jobs) { const out = await w.ledger.run(envelope, q, x); assert.equal(out.status, 'refused', out.code); assert.match(out.code, /^[a-z_]+$/); tried += 1; }
  assert.ok(tried >= 400, `${tried} attempts`); assert.equal(x.effects.length, 0);
  assert.equal((await w.ledger.run(e, r, x)).status, 'done'); assert.equal(x.effects.length, 1);
  const audit = w.ledger.verifyAudit(); assert.equal(audit.ok, true); assert.ok(audit.chain.length >= tried, 'every refusal is in the audit');
});

test('revocation during many simultaneous requests: nothing starts after it', async (t) => {
  const w = world(t); const x = target(); const broker = w.broker(); const jobs = Array.from({ length: 40 }, (_, i) => { const r = request({ input_digest: D(`many ${i}`) }); return [w.approve(r), r]; }); let after = 0;
  const out = await Promise.all(jobs.map(async ([e, r], i) => {
    if (i === 20) broker.revoke({ kind: 'signing-key', id: 'key-people', by: 'owner-1', reason: 'stolen' });
    const revoked = i >= 20; const o = await w.ledger.run(e, r, { ...x, perform: async (c) => { const why = c.check(); if (why) throw new Error(why); return x.perform(c); } });
    if (revoked && o.status === 'done') after += 1;
    return o.status;
  }));
  assert.equal(after, 0); assert.equal(out.filter((s) => s === 'done').length, x.effects.length); assert.ok(x.effects.length <= 20);
});
