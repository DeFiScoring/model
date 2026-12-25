import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { problems } from '../../src/contracts/index.mjs';
import { CODES, requestBinding } from '../../policy/capabilities/broker.mjs';
import { loadPolicy, NEVER_OPERATIONS, policyProblems } from '../../policy/capabilities/policy.mjs';
import { harness, SHA, TOOLS, SUBMITTER } from './fixtures/broker-harness.mjs';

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
      if (d.decision === 'deny') assert.deepEqual(Object.keys(d).sort(), ['audit_id', 'code', 'decision', 'record']);
      if (d.code === 'request_malformed' && problems('permission', r.permission).length) assert.equal(d.record, null);
      else if (d.record) { assert.deepEqual(problems('decision', d.record), []); assert.deepEqual([d.record.reason, d.record.decided_by.role], [d.code, 'capability-broker']); }
    });
  }
});

test('no role can reach a forbidden operation, even with a signed approval', (t) => {
  const h = harness(t);
  for (const role of Object.keys(h.policy.roles)) {
    const s = h.open(role, { task_id: `task.${role}` });
    for (const operation of NEVER_OPERATIONS) {
      const r = h.request(role, s, { operation });
      assert.equal(h.broker.authorize(h.withApproval(r, h.approve(r))).code, 'operation_forbidden');
    }
  }
});

test('policy edits that weaken fixed limits are refused', () => {
  const base = JSON.parse(readFileSync(new URL('../../policy/capabilities/policy.v1.json', import.meta.url), 'utf8'));
  assert.deepEqual(policyProblems(base), []);
  const edits = {
    'forbidden operation': (p) => { p.operations.wallet_sign = { tools: ['x'], mode: null, workspaces: [] }; },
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
    assert.throws(() => loadPolicy(p), { code: 'policy_invalid' }, name);
  }
});

test('approval: one exact use', (t) => {
  const h = harness(t); const r = h.submitRequest(h.open(SUBMITTER)); const a = h.approve(r);
  assert.equal(h.broker.authorize(h.withApproval(r, a)).code, 'allowed');
  const again = h.withApproval(r, a); again.permission.id = 'request.two';
  assert.equal(h.broker.authorize(again).code, 'approval_reused');
});

test('approval: every mismatch is refused and does not consume it', (t) => {
  const h = harness(t); const s = h.open(SUBMITTER); const r = h.submitRequest(s); const good = h.approve(r);
  const other = h.submitRequest(s, { inputs: [{ ...r.permission.inputs[0], digest: '3'.repeat(64) }] });
  const human = (id) => ({ id, role: 'human-owner', kind: 'human' });
  const edited = structuredClone(good); edited.decision.expires_at = h.utc(h.clock.t + 700_000);
  const cases = [
    [h.withApproval(other, good), 'approval_mismatch'],
    [h.withApproval(r, edited), 'approval_signature'],
    [h.withApproval(r, { ...good, note: 'x' }), 'approval_malformed'],
    [h.withApproval(r, good.decision), 'approval_malformed'],
    [h.withApproval(r, h.approve(r, { decided_by: human('agent-a') })), 'approver_not_authorized'],
    [h.withApproval(r, h.approve(r, { decided_by: human('agent-narrow') }, { key: h.agent.privateKey })), 'approver_not_authorized'],
    [h.withApproval(r, h.approve(r, {}, { key: h.agent.privateKey })), 'approval_signature'],
    [h.withApproval(r, h.approve(r, { outcome: 'deny' })), 'approval_mismatch'],
    [h.withApproval(r, h.approve(r, { policy_digest: '4'.repeat(64) })), 'approval_mismatch'],
    [h.withApproval(r, h.approve(r, { kind: 'review' })), 'approval_mismatch'],
    [h.withApproval(r, h.approve(r, {}, { epoch: 99 })), 'approval_stale_epoch'],
    [h.withApproval(r, h.approve(r, { expires_at: h.utc(h.clock.t + 3_600_001) })), 'approval_lifetime'],
    [h.withApproval(r, h.approve(r, { decided_at: h.utc(h.clock.t + 1000) })), 'approval_not_yet_valid'],
    [h.withApproval(r, h.approve(r, { decided_at: h.utc(h.clock.t - 1000), expires_at: h.utc(h.clock.t) })), 'approval_expired'],
    [{ ...h.withApproval(r, good), permission: r.permission }, 'approval_mismatch'],
  ];
  for (const [i, [req, code]] of cases.entries()) assert.equal(h.broker.authorize(req).code, code, `case ${i}`);
  assert.equal(h.broker.authorize(h.withApproval(r, good)).code, 'allowed');
});

test('approval: turning the clock back does not revive it', (t) => {
  const h = harness(t); const r = h.submitRequest(h.open(SUBMITTER));
  const a = h.withApproval(r, h.approve(r, { expires_at: h.utc(h.clock.t + 1000) }));
  h.clock.t += 2500;
  assert.equal(h.broker.authorize(a).code, 'approval_expired');
  h.clock.t -= 2400;
  assert.equal(h.broker.authorize(a).code, 'clock_invalid');
  h.clock.t += 500; // inside the tolerated skew: the highest time seen still applies
  assert.equal(h.broker.authorize(a).code, 'approval_expired');
});

test('separation of duties per task, in both directions', (t) => {
  const h = harness(t);
  const open = (actor, role, task_id) => h.broker.openSession({ actor, role, purpose: h.policy.roles[role].purposes[0], task_id, ttl_ms: 1000 }).code;
  assert.equal(open('agent-a', 'python-ml-engineer', 't1'), 'allowed');
  assert.equal(open('agent-a', 'independent-code-reviewer', 't1'), 'separation_of_duties');
  assert.equal(open('agent-a', SUBMITTER, 't1'), 'separation_of_duties');
  assert.equal(open('agent-b', 'independent-code-reviewer', 't1'), 'allowed');
  assert.equal(open('agent-b', 'typescript-cloudflare-engineer', 't1'), 'separation_of_duties');
  assert.equal(open('agent-a', 'independent-code-reviewer', 't2'), 'allowed');
  assert.equal(open('agent-narrow', 'independent-code-reviewer', 't3'), 'role_not_held');
  assert.equal(open('owner-1', 'independent-code-reviewer', 't3'), 'role_not_held');
  assert.equal(h.broker.openSession({ actor: 'agent-a', role: 'root', purpose: 'x', task_id: 't', ttl_ms: 1 }).code, 'role_unknown');
});

test('a session that read internal data cannot send, whatever class it declares', (t) => {
  const h = harness(t); const p = structuredClone(h.policy);
  // The shipped roles never combine internal reads with submission. Give the
  // submitter such a read to test the control itself.
  const s = h.open(SUBMITTER);
  h.authority.tx(() => h.authority.run('UPDATE sessions SET taint = ? WHERE session_ref = ?', p.data_classes.indexOf('internal'), s.session_ref));
  const r = h.submitRequest(s);
  assert.equal(h.broker.authorize(h.withApproval(r, h.approve(r))).code, 'session_tainted');
});

test('reading internal data taints the session', (t) => {
  const h = harness(t); const s = h.open('repository-analyst');
  const r = h.request('repository-analyst', s, { operation: 'knowledge_read', tool: h.tool('knowledge-reader'), paths: ['knowledge-release/a.json'] });
  assert.equal(h.broker.authorize(r).code, 'allowed');
  assert.equal(h.authority.get('SELECT taint FROM sessions').taint, h.policy.data_classes.indexOf('internal'));
});

test('grant: bound to the exact request, single use, checked while running', (t) => {
  const h = harness(t); const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s);
  const { grant } = h.broker.authorize(r);
  assert.equal(h.broker.redeem(grant.grant_id, { ...r, permission: { ...r.permission, paths: ['product-snapshot/src/other.js'] } }).code, 'grant_mismatch');
  assert.equal(h.broker.check(grant.grant_id, h.clock.t).code, 'grant_not_active');
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'allowed');
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'grant_not_issued');
  assert.equal(h.broker.check(grant.grant_id, h.clock.t).ok, true);
  assert.equal(h.broker.check(grant.grant_id, h.clock.t + 60_001).code, 'grant_expired');
  assert.equal(h.broker.redeem('g-guess', r).code, 'grant_unknown');
});

test('budget: reservations count until settled; settlement is idempotent and never frees an overrun', (t) => {
  const h = harness(t); const s = h.open('repository-analyst');
  const ask = (max_tokens) => h.request('repository-analyst', s, { max_bytes: 0, budget: { max_steps: 1, max_wall_ms: 1, max_tokens, max_files: 0, max_changed_lines: 0 } });
  const used = (tokens) => ({ calls: 1, bytes: 0, tokens, wall_ms: 1 }); const r = ask(300_000);
  const { grant } = h.broker.authorize(r);
  assert.equal(h.broker.authorize(r).code, 'budget_exhausted');
  h.broker.redeem(grant.grant_id, r);
  assert.equal(h.broker.settle(grant.grant_id, { ...used(1), extra: 1 }).code, 'request_malformed');
  assert.equal(h.broker.settle(grant.grant_id, used(1000)).code, 'allowed');
  assert.equal(h.broker.settle(grant.grant_id, used(0)).code, 'grant_not_active');
  const second = h.broker.authorize(r);
  assert.equal(second.code, 'allowed');
  h.broker.settle(second.grant.grant_id, used(900_000));
  assert.equal(h.broker.authorize(ask(0)).code, 'budget_exhausted');
});

test('an unpinned tool is refused', (t) => {
  const { 'repo-reader': _, ...tools } = TOOLS;
  const h = harness(t, { tools }); const s = h.open('repository-analyst');
  assert.equal(h.broker.authorize(h.request('repository-analyst', s)).code, 'tool_unpinned');
});

test('leases: one writer, fencing token rises, a late writer is refused', (t) => {
  const h = harness(t);
  const a = h.open('python-ml-engineer'); const b = h.open('typescript-cloudflare-engineer', { actor: 'agent-b' });
  const ask = (s) => h.broker.acquireLease({ session: s.session, worktree_id: 'wt-1', base_sha: SHA, ttl_ms: 1000 });
  const first = ask(a);
  assert.equal(first.code, 'allowed');
  assert.equal(ask(b).code, 'lease_not_current');
  assert.equal(ask(a).code, 'lease_not_current', 'the holder cannot fork its own lease');
  h.clock.t += 1001;
  const second = ask(b);
  assert.ok(second.lease.fencing_token > first.lease.fencing_token);
  const late = { session: a.session, worktree_id: 'wt-1', fencing_token: first.lease.fencing_token };
  let accepted = 0;
  assert.equal(h.broker.acceptOutput(late, () => { accepted += 1; }).code, 'lease_not_current');
  assert.equal(h.broker.renewLease({ ...late, ttl_ms: 1000 }).code, 'lease_not_current');
  assert.equal(h.broker.releaseLease(late).code, 'lease_not_current');
  assert.equal(h.broker.acceptOutput({ ...late, fencing_token: second.lease.fencing_token }, () => { accepted += 1; }).code, 'lease_not_current', 'a stolen token needs its own session');
  assert.equal(accepted, 0);
  assert.equal(h.broker.acceptOutput({ session: b.session, worktree_id: 'wt-1', fencing_token: second.lease.fencing_token }, () => { accepted += 1; }).code, 'allowed');
  assert.equal(accepted, 1);
  const reviewer = h.open('independent-code-reviewer', { task_id: 't9' });
  assert.equal(h.broker.acquireLease({ session: reviewer.session, worktree_id: 'wt-2', base_sha: SHA, ttl_ms: 1000 }).code, 'operation_not_allowed');
});

test('a worktree write works with the current lease and stops with it', (t) => {
  const h = harness(t); const s = h.open('python-ml-engineer');
  const { lease } = h.broker.acquireLease({ session: s.session, worktree_id: 'wt-1', base_sha: SHA, ttl_ms: 1000 });
  const r = h.request('python-ml-engineer', s, { operation: 'worktree_write', tool: h.tool('worktree-editor'), paths: ['worktree/src/a.js'] }, { lease: { worktree_id: 'wt-1', fencing_token: lease.fencing_token } });
  const { grant, code } = h.broker.authorize(r);
  assert.equal(code, 'allowed');
  h.clock.t += 1001;
  assert.equal(h.broker.redeem(grant.grant_id, r).code, 'lease_not_current');
});

test('binding covers every field that changes the effect', (t) => {
  const h = harness(t); const p = h.request('repository-analyst', h.open('repository-analyst')).permission;
  const base = requestBinding(p); const outside = ['id', 'approval_digest', 'requested_at', 'expires_at'];
  for (const k of Object.keys(p)) assert.equal(requestBinding({ ...p, [k]: 'changed' }) === base, outside.includes(k), k);
});
