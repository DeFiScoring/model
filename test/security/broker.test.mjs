import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { CODES, requestBinding } from '../../policy/capabilities/broker.mjs';
import { loadPolicy, NEVER_OPERATIONS, policyProblems } from '../../policy/capabilities/policy.mjs';
import { harness, SHA, TOOLS } from './fixtures/broker-harness.mjs';

const table = JSON.parse(readFileSync(new URL('../../policy/capabilities/vectors.v1.json', import.meta.url), 'utf8'));
const setPath = (o, path, v) => { const k = path.split('.'); const last = k.pop(); k.reduce((x, y) => x[y], o)[last] = v; };

test('decision vectors', async (t) => {
  assert.equal(new Set(table.vectors.map((v) => v.id)).size, table.vectors.length);
  for (const v of table.vectors) {
    await t.test(`${v.id} ${v.code}`, (tt) => {
      const h = harness(tt); const s = h.open(v.role);
      const r = structuredClone(h.request(v.role, s, v.tool ? { tool: h.tool(v.tool) } : {}));
      for (const [k, x] of Object.entries(v.set)) setPath(r, k, x);
      const d = h.broker.authorize(r);
      assert.equal(d.code, v.code);
      assert.equal(d.decision, v.code === 'allowed' ? 'allow' : 'deny');
      assert.ok(CODES.includes(d.code));
      assert.match(d.audit_id, /^audit-\d+-[0-9a-f]{12}$/);
      if (d.decision === 'deny') assert.deepEqual(Object.keys(d).sort(), ['audit_id', 'code', 'decision']);
    });
  }
});

test('no role can reach a forbidden operation, even with a signed approval', (t) => {
  const h = harness(t);
  for (const role of Object.keys(h.policy.roles)) {
    const s = h.open(role, { task_id: `t-${role}` });
    for (const operation of NEVER_OPERATIONS) {
      const r = h.request(role, s, { operation });
      assert.equal(h.broker.authorize({ ...r, approval: h.approve(r) }).code, 'operation-forbidden');
    }
  }
});

test('policy edits that weaken fixed limits are refused', () => {
  const base = JSON.parse(readFileSync(new URL('../../policy/capabilities/policy.v1.json', import.meta.url), 'utf8'));
  assert.deepEqual(policyProblems(base), []);
  const edits = {
    'forbidden operation': (p) => { p.operations['wallet.sign'] = { tools: ['x'], modes: [], workspaces: [] }; },
    'forbidden data class': (p) => { p.data_classes.push('customer-data'); },
    'live network': (p) => { p.destinations['github-draft-pr'].enabled = true; },
    'no approval on network': (p) => { p.destinations['hosted-model'].approval = false; },
    'write and verify together': (p) => { p.conflicting_duties = [['write', 'submit']]; },
    'role mode beyond workspace': (p) => { p.roles['repository-analyst'].workspaces['product-snapshot'].push('write'); },
    'unknown field': (p) => { p.extra = 1; },
    'missing limit': (p) => { delete p.roles['repository-analyst'].limits.tokens; },
    'long approval': (p) => { p.approval.max_age_ms = 1e12; },
  };
  for (const [name, edit] of Object.entries(edits)) {
    const p = structuredClone(base); edit(p);
    assert.throws(() => loadPolicy(p), { code: 'policy-invalid' }, name);
  }
});

test('approval: one exact use', (t) => {
  const h = harness(t); const s = h.open('pr-submitter');
  const r = h.submitRequest(s);
  const signed = h.approve(r);
  const d = h.broker.authorize({ ...r, approval: signed });
  assert.equal(d.code, 'allowed');
  assert.equal(h.broker.authorize({ ...r, request_id: 'req-2', approval: signed }).code, 'approval-reused');
});

test('approval: every mismatch is refused and does not consume it', (t) => {
  const h = harness(t); const s = h.open('pr-submitter'); const r = h.submitRequest(s);
  const other = { ...r, payload: { ...r.payload, digest: `sha256:${'3'.repeat(64)}` } };
  const good = h.approve(r);
  const cases = [
    [{ ...other, approval: good }, 'approval-mismatch'],
    [{ ...r, approval: { ...good, expires_at: good.expires_at + 1 } }, 'approval-signature'],
    [{ ...r, approval: { ...good, note: 'x' } }, 'approval-malformed'],
    [{ ...r, approval: h.approve(r, { approver: 'agent-a' }) }, 'approver-not-authorized'],
    [{ ...r, approval: h.approve(r, { approver: 'agent-narrow' }, h.agent.privateKey) }, 'approver-not-authorized'],
    [{ ...r, approval: h.approve(r, {}, h.agent.privateKey) }, 'approval-signature'],
    [{ ...r, approval: h.approve(r, { epoch: 99 }) }, 'approval-stale-epoch'],
    [{ ...r, approval: h.approve(r, { expires_at: h.clock.t + 3_600_001 }) }, 'approval-lifetime'],
    [{ ...r, approval: h.approve(r, { approved_at: h.clock.t + 1000 }) }, 'approval-not-yet-valid'],
    [{ ...r, approval: h.approve(r, { approved_at: h.clock.t - 1000, expires_at: h.clock.t }) }, 'approval-expired'],
  ];
  for (const [req, code] of cases) assert.equal(h.broker.authorize(req).code, code);
  assert.equal(h.broker.authorize({ ...r, approval: good }).code, 'allowed');
});

test('approval: turning the clock back does not revive it', (t) => {
  const h = harness(t); const s = h.open('pr-submitter'); const r = h.submitRequest(s);
  const a = h.approve(r, { expires_at: h.clock.t + 1000 });
  h.clock.t += 2500;
  assert.equal(h.broker.authorize({ ...r, approval: a }).code, 'approval-expired');
  h.clock.t -= 2400;
  assert.equal(h.broker.authorize({ ...r, approval: a }).code, 'clock-invalid');
  h.clock.t += 500; // inside the tolerated skew: the highest time seen still applies
  assert.equal(h.broker.authorize({ ...r, approval: a }).code, 'approval-expired');
});

test('separation of duties per task, in both directions', (t) => {
  const h = harness(t);
  const open = (actor, role, task_id) => h.broker.openSession({ actor, role, purpose: h.policy.roles[role].purposes[0], task_id, ttl_ms: 1000 }).code;
  assert.equal(open('agent-a', 'ml-engineer', 't1'), 'allowed');
  assert.equal(open('agent-a', 'code-reviewer', 't1'), 'separation-of-duties');
  assert.equal(open('agent-a', 'pr-submitter', 't1'), 'separation-of-duties');
  assert.equal(open('agent-b', 'code-reviewer', 't1'), 'allowed');
  assert.equal(open('agent-b', 'worker-engineer', 't1'), 'separation-of-duties');
  assert.equal(open('agent-a', 'code-reviewer', 't2'), 'allowed');
  assert.equal(open('agent-narrow', 'code-reviewer', 't3'), 'role-not-held');
  assert.equal(open('owner-1', 'code-reviewer', 't3'), 'role-not-held');
  assert.equal(h.broker.openSession({ actor: 'agent-a', role: 'root', purpose: 'x', task_id: 't', ttl_ms: 1 }).code, 'role-unknown');
});

test('a session that read internal data cannot send, whatever class it declares', (t) => {
  const h = harness(t); const p = structuredClone(h.policy);
  // The shipped roles never combine internal reads with submission. Give the
  // submitter such a read to test the control itself.
  const s = h.open('pr-submitter');
  h.authority.tx(() => h.authority.run('UPDATE sessions SET taint = ? WHERE session_ref = ?', p.data_classes.indexOf('internal'), s.session_ref));
  const r = h.submitRequest(s);
  assert.equal(h.broker.authorize({ ...r, approval: h.approve(r) }).code, 'session-tainted');
});

test('reading internal data taints the session', (t) => {
  const h = harness(t); const s = h.open('repository-analyst');
  const r = h.request('repository-analyst', s, { operation: 'knowledge.read', tool: h.tool('knowledge-reader'), paths: [{ workspace: 'knowledge-release', path: 'a.json', mode: 'read' }] });
  assert.equal(h.broker.authorize(r).code, 'allowed');
  assert.equal(h.authority.get('SELECT taint FROM sessions').taint, h.policy.data_classes.indexOf('internal'));
});

test('grant: bound to the exact request, single use, checked while running', (t) => {
  const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s);
  const { grant } = h.broker.authorize(r);
  assert.equal(h.broker.redeem(grant.grant_id, { ...r, paths: [{ ...r.paths[0], path: 'src/other.js' }] }).code, 'grant-mismatch');
  assert.equal(h.broker.check(grant.grant_id, h.clock.t).code, 'grant-not-active');
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'allowed');
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'grant-not-issued');
  assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, true);
  assert.equal(h.broker.check(grant.grant_id, h.clock.t + 60_001).code, 'grant-expired');
  assert.equal(h.broker.redeem('g-guess', r).code, 'grant-unknown');
});

test('budget: reservations count until settled; settlement is idempotent and never frees an overrun', (t) => {
  const h = harness(t); const s = h.open('repository-analyst');
  const cost = { calls: 1, bytes: 0, tokens: 300_000, cpu_ms: 0, wall_ms: 0 };
  const r = h.request('repository-analyst', s, { cost });
  const { grant } = h.broker.authorize(r);
  assert.equal(h.broker.authorize(r).code, 'budget-exhausted');
  h.broker.redeem(grant.grant_id, r);
  assert.equal(h.broker.settle(grant.grant_id, { ...cost, tokens: 1000 }).code, 'allowed');
  assert.equal(h.broker.settle(grant.grant_id, { ...cost, tokens: 0 }).code, 'grant-not-active');
  const second = h.broker.authorize(r);
  assert.equal(second.code, 'allowed');
  h.broker.settle(second.grant.grant_id, { ...cost, tokens: 900_000 });
  assert.equal(h.broker.authorize({ ...r, cost: { ...cost, tokens: 0 } }).code, 'budget-exhausted');
});

test('an unpinned tool is refused', (t) => {
  const { 'repo-reader': _, ...tools } = TOOLS;
  const h = harness(t, { tools }); const s = h.open('repository-analyst');
  assert.equal(h.broker.authorize(h.request('repository-analyst', s)).code, 'tool-unpinned');
});

test('leases: one writer, fencing token rises, a late writer is refused', (t) => {
  const h = harness(t);
  const a = h.open('ml-engineer'); const b = h.open('worker-engineer', { actor: 'agent-b' });
  const ask = (s) => h.broker.acquireLease({ session: s.session, worktree_id: 'wt-1', base_sha: SHA, ttl_ms: 1000 });
  const first = ask(a);
  assert.equal(first.code, 'allowed');
  assert.equal(ask(b).code, 'lease-not-current');
  assert.equal(ask(a).code, 'lease-not-current', 'the holder cannot fork its own lease');
  h.clock.t += 1001;
  const second = ask(b);
  assert.ok(second.lease.fencing_token > first.lease.fencing_token);
  const late = { session: a.session, worktree_id: 'wt-1', fencing_token: first.lease.fencing_token };
  let accepted = 0;
  assert.equal(h.broker.acceptOutput(late, () => { accepted += 1; }).code, 'lease-not-current');
  assert.equal(h.broker.renewLease({ ...late, ttl_ms: 1000 }).code, 'lease-not-current');
  assert.equal(h.broker.releaseLease(late).code, 'lease-not-current');
  assert.equal(h.broker.acceptOutput({ ...late, fencing_token: second.lease.fencing_token }, () => { accepted += 1; }).code, 'lease-not-current', 'a stolen token needs its own session');
  assert.equal(accepted, 0);
  assert.equal(h.broker.acceptOutput({ session: b.session, worktree_id: 'wt-1', fencing_token: second.lease.fencing_token }, () => { accepted += 1; }).code, 'allowed');
  assert.equal(accepted, 1);
  const reviewer = h.open('code-reviewer', { task_id: 't9' });
  assert.equal(h.broker.acquireLease({ session: reviewer.session, worktree_id: 'wt-2', base_sha: SHA, ttl_ms: 1000 }).code, 'operation-not-allowed');
});

test('a worktree write works with the current lease and stops with it', (t) => {
  const h = harness(t); const s = h.open('ml-engineer');
  const { lease } = h.broker.acquireLease({ session: s.session, worktree_id: 'wt-1', base_sha: SHA, ttl_ms: 1000 });
  const r = h.request('ml-engineer', s, { operation: 'worktree.write', tool: h.tool('worktree-editor'), paths: [{ workspace: 'worktree', path: 'src/a.js', mode: 'write' }], lease: { worktree_id: 'wt-1', fencing_token: lease.fencing_token } });
  const { grant, code } = h.broker.authorize(r);
  assert.equal(code, 'allowed');
  h.clock.t += 1001;
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'lease-not-current');
});

test('binding covers everything that changes the effect', (t) => {
  const h = harness(t); const r = h.request('repository-analyst', h.open('repository-analyst'));
  const base = requestBinding(r);
  for (const change of [{ role: 'x' }, { purpose: 'x' }, { operation: 'x' }, { destination: 'x' }, { payload: { bytes: 1 } }, { paths: [] }, { tool: { id: 'x' } }, { actor: 'x' }]) assert.notEqual(requestBinding({ ...r, ...change }), base);
});
