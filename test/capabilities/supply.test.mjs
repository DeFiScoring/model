// What gets installed is fixed by content, and every authority call leaves a
// trace. Both hold without the network.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { harness } from './fixtures/broker-harness.mjs';

const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');

test('dependencies: exact versions, content digests, one registry and no install scripts', () => {
  const pkg = JSON.parse(read('package.json')); const lock = JSON.parse(read('package-lock.json')); const all = { ...pkg.dependencies, ...pkg.devDependencies };
  for (const [name, v] of Object.entries(all)) { assert.match(v, /^\d+\.\d+\.\d+$/, name); assert.equal(lock.packages[`node_modules/${name}`].version, v); }
  assert.deepEqual([lock.packages[''].dependencies, lock.packages[''].devDependencies], [pkg.dependencies, pkg.devDependencies]);
  const installed = Object.entries(lock.packages).filter(([k]) => k !== ''); assert.ok(installed.length > 0);
  for (const [k, p] of installed) { assert.match(p.integrity ?? '', /^sha512-[A-Za-z0-9+/]{86}==$/, k); assert.ok(p.resolved.startsWith('https://registry.npmjs.org/'), k); assert.ok(!p.hasInstallScript && !p.link, k); }
  assert.match(read('.npmrc'), /^ignore-scripts=true$/m);
});

test('audit coverage: every call that changes something leaves an entry, refused or not, without raw input', (t) => {
  const h = harness(t); const b = h.broker; const secret = 'raw-input-hunter2'; const count = () => h.authority.floor().audit_seq; const seen = [];
  const traced = (name, fn) => { const n = count(); const r = fn(); assert.ok(count() > n, `${name} left no entry`); seen.push(name); return r; };
  const s = traced('openSession', () => h.open('python-ml-engineer')); traced('openSession, refused', () => b.openSession({ actor: secret, role: secret, purpose: secret, task_id: secret, ttl_ms: 1 }));
  const lease = traced('acquireLease', () => b.acquireLease({ session: s.session, worktree_id: 'wt-1', base_sha: 'a'.repeat(40), ttl_ms: 60_000 })).lease; const held = { session: s.session, worktree_id: 'wt-1', fencing_token: lease.fencing_token };
  traced('renewLease', () => b.renewLease({ ...held, ttl_ms: 60_000 })); traced('acceptOutput', () => b.acceptOutput(held, () => {})); traced('releaseLease', () => b.releaseLease(held)); traced('releaseLease, refused', () => b.releaseLease({ ...held, worktree_id: secret }));
  const a = h.open('repository-analyst', { task_id: 'task-2' }); const r = h.request('repository-analyst', a);
  const { grant } = traced('authorize', () => b.authorize(r)); traced('authorize, refused', () => b.authorize({ ...r, session: secret }));
  traced('redeem', () => b.redeem(grant.grant_id, r)); traced('redeem, refused', () => b.redeem(secret, r)); traced('settle', () => b.settle(grant.grant_id, { calls: 1, bytes: 1, tokens: 0, wall_ms: 1 })); traced('settle, refused', () => b.settle(secret, null));
  traced('revoke', () => b.revoke({ kind: 'record', id: secret, by: 'owner-1', reason: secret })); traced('revokeSession', () => b.revokeSession({ session_ref: a.session_ref, by: 'owner-1' }));
  traced('resume, refused', () => b.resume({ secret })); traced('halt', () => b.halt({ by: 'owner-1', reason: secret })); traced('resetClock, refused', () => b.resetClock({ secret }, { to: secret })); traced('resume', () => h.resume());
  assert.ok(h.authority.all('SELECT body FROM audit').every((e) => !e.body.includes(secret))); assert.equal(h.authority.verifyAudit().ok, true);
  // A new method has to be added above, or here when it only reads.
  const READS = ['constructor', 'check', 'onRevoke', 'announceHalt', 'clockBinding', 'resumeBinding', 'withdrawn', 'writersOf', 'stopped'];
  const names = new Set(seen.map((x) => x.split(',')[0])); assert.deepEqual(Object.getOwnPropertyNames(Object.getPrototypeOf(b)).filter((n) => !READS.includes(n) && !names.has(n)), []);
});
