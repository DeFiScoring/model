// Synthetic principals, tools and clock for broker tests. The keys are made
// per run and authorize nothing outside the test process.
import { generateKeyPairSync } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createAuthority } from '../../../policy/capabilities/authority.mjs';
import { signApproval } from '../../../policy/capabilities/approval.mjs';
import { Broker, requestBinding } from '../../../policy/capabilities/broker.mjs';
import { digestOf } from '../../../policy/capabilities/canonical.mjs';
import { loadPolicy } from '../../../policy/capabilities/policy.mjs';

export const T0 = 1_900_000_000_000;
export const SHA = 'a'.repeat(40);
const TOOL_IDS = ['repo-reader', 'knowledge-reader', 'catalog-reader', 'task-ledger', 'model-gateway', 'worktree-editor', 'sandbox-runner', 'store-writer', 'store-reader', 'pr-submitter'];
export const TOOLS = Object.fromEntries(TOOL_IDS.map((id) => [id, { version: '1.0.0', digest: digestOf(`synthetic-tool:${id}`) }]));

export function harness(t, { tools = TOOLS, start = T0 } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'dsi-broker-'));
  const dirs = { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') };
  const clock = { t: start };
  const owner = generateKeyPairSync('ed25519');
  const agent = generateKeyPairSync('ed25519');
  const { policy } = loadPolicy();
  const principals = {
    'agent-a': { kind: 'agent', roles: Object.keys(policy.roles) },
    'agent-b': { kind: 'agent', roles: Object.keys(policy.roles) },
    'agent-narrow': { kind: 'agent', roles: ['repository-analyst'], public_key: agent.publicKey.export({ type: 'spki', format: 'pem' }) },
    'owner-1': { kind: 'human', approves: ['pr.submit', 'authority.resume'], public_key: owner.publicKey.export({ type: 'spki', format: 'pem' }) },
  };
  const authority = createAuthority({ ...dirs, now: () => clock.t });
  const broker = new Broker({ authority, principals, tools });
  t.after(() => { try { authority.close(); } catch { /* closed by the test */ } rmSync(root, { recursive: true, force: true }); });
  const open = (role, { actor = 'agent-a', task_id = 'task-1', ttl_ms = 3_600_000 } = {}) => {
    const s = broker.openSession({ actor, role, purpose: policy.roles[role].purposes[0], task_id, ttl_ms });
    if (s.decision !== 'allow') throw new Error(`fixture session: ${s.code}`);
    return s;
  };
  const request = (role, s, over = {}) => ({
    schema: 'dsi.capability-request.v1', request_id: 'req-1', session: s.session, actor: 'agent-a', role, purpose: policy.roles[role].purposes[0],
    operation: 'repo.read', tool: { id: 'repo-reader', ...TOOLS['repo-reader'] }, paths: [{ workspace: 'product-snapshot', path: 'src/index.js', mode: 'read' }],
    destination: null, payload: null, cost: { calls: 1, bytes: 1000, tokens: 0, cpu_ms: 0, wall_ms: 1000 }, lease: null, approval: null, expires_at: clock.t + 60_000, ...over,
  });
  const tool = (id) => ({ id, ...TOOLS[id] });
  const submitRequest = (s, over = {}) => request('pr-submitter', s, {
    operation: 'pr.submit', tool: tool('pr-submitter'), paths: [], destination: 'github-mock', payload: { bytes: 500, data_class: 'public', digest: digestOf('bundle') }, ...over,
  });
  const approve = (r, over = {}, key = owner.privateKey) => signApproval({
    approval_id: 'approval-1', approver: 'owner-1', actor: r.actor, operation: r.operation, destination: r.destination, binding: requestBinding(r),
    epoch: authority.meta().epoch, approved_at: clock.t, expires_at: clock.t + 600_000, ...over,
  }, key);
  const resume = (id = 'resume-1') => broker.resume(signApproval({ approval_id: id, approver: 'owner-1', ...broker.resumeBinding(), approved_at: clock.t, expires_at: clock.t + 60_000 }, owner.privateKey));
  return { root, dirs, clock, authority, broker, principals, policy, owner, agent, open, request, tool, submitRequest, approve, resume };
}
