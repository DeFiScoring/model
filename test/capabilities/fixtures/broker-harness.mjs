// Synthetic principals, tools and clock for broker tests. The keys are made
// per run and authorize nothing outside the test process.
import { generateKeyPairSync } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createAuthority } from '../../../policy/capabilities/authority.mjs';
import { approvalDigest, signDecision } from '../../../policy/capabilities/approval.mjs';
import { Broker, requestBinding } from '../../../policy/capabilities/broker.mjs';
import { digest } from '../../../src/lib/canonical.mjs';
import { loadPolicy } from '../../../policy/capabilities/policy.mjs';

export const T0 = 1_900_000_000_000;
/** The role that hands work to a person, and so the only one that may submit. */
export const SUBMITTER = 'documentation-evidence-editor';
export const SHA = 'a'.repeat(40);
const TOOL_IDS = ['repo-reader', 'knowledge-reader', 'catalog-reader', 'task-ledger', 'model-gateway', 'worktree-editor', 'sandbox-runner', 'store-writer', 'store-reader', 'pr-submitter'];
export const TOOLS = Object.fromEntries(TOOL_IDS.map((id) => [id, { version: '1.0.0', digest: digest(`synthetic-tool:${id}`) }]));

export function harness(t, { tools = TOOLS, start = T0 } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'dsi-broker-'));
  const dirs = { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') };
  const clock = { t: start };
  const owner = generateKeyPairSync('ed25519');
  const agent = generateKeyPairSync('ed25519');
  const { policy } = loadPolicy();
  const principals = {
    'agent-a': { kind: 'model', roles: Object.keys(policy.roles) },
    'agent-b': { kind: 'model', roles: Object.keys(policy.roles) },
    'agent-narrow': { kind: 'model', roles: ['repository-analyst'], public_key: agent.publicKey.export({ type: 'spki', format: 'pem' }) },
    'owner-1': { kind: 'human', approves: ['pr_submit', 'authority_resume'], public_key: owner.publicKey.export({ type: 'spki', format: 'pem' }) },
  };
  const authority = createAuthority({ ...dirs, now: () => clock.t });
  const broker = new Broker({ authority, principals, tools });
  t.after(() => { try { authority.close(); } catch { /* closed by the test */ } rmSync(root, { recursive: true, force: true }); });
  const open = (role, { actor = 'agent-a', task_id = 'task-1', ttl_ms = 3_600_000 } = {}) => {
    const s = broker.openSession({ actor, role, purpose: policy.roles[role].purposes[0], task_id, ttl_ms });
    if (s.decision !== 'allow') throw new Error(`fixture session: ${s.code}`);
    return { ...s, task_id };
  };
  const utc = (ms) => new Date(ms).toISOString();
  const tool = (name) => ({ name, ...TOOLS[name] });
  // `over` changes the permission; session, lease and approval sit beside it.
  const request = (role, s, over = {}, beside = {}) => ({
    permission: {
      schema: 'dsi.permission.v1', id: 'request.one', actor: { id: 'agent-a', role, kind: 'model' }, task_id: s.task_id, purpose: policy.roles[role].purposes[0],
      operation: 'repo_read', tool: tool('repo-reader'), inputs: [], paths: ['product-snapshot/src/index.js'], host: null, max_bytes: 1000,
      budget: { max_steps: 1, max_wall_ms: 1000, max_tokens: 0, max_files: 0, max_changed_lines: 0 }, approval_digest: null, requested_at: utc(clock.t), expires_at: utc(clock.t + 60_000), ...over,
    },
    session: s.session, lease: null, approval: null, ...beside,
  });
  const submitRequest = (s, over = {}) => request(SUBMITTER, s, {
    operation: 'pr_submit', tool: tool('pr-submitter'), paths: [], host: 'github-mock', inputs: [{ digest: digest('bundle'), classification: 'public', bytes: 500 }], ...over,
  });
  const decision = (subject, over = {}) => ({
    schema: 'dsi.decision.v1', id: 'approval.one', kind: 'human-approval', subject, outcome: 'allow', reason: 'reviewed', decided_by: { id: 'owner-1', role: 'human-owner', kind: 'human' },
    policy_digest: broker.policyDigest, evidence_ids: [], decided_at: utc(clock.t), expires_at: utc(clock.t + 600_000), ...over,
  });
  const approve = (r, over = {}, { key = owner.privateKey, epoch = authority.meta().epoch } = {}) => signDecision(decision({ kind: 'permission', digest: requestBinding(r.permission) }, over), epoch, key);
  const withApproval = (r, approval) => ({ ...r, permission: { ...r.permission, approval_digest: approvalDigest(approval) }, approval });
  const resume = (id = 'resume.one', b = broker) => { const e = b.resumeBinding(); return b.resume(signDecision(decision(e.subject, { id, expires_at: utc(clock.t + 60_000) }), e.epoch, owner.privateKey)); };
  return { root, dirs, clock, authority, broker, principals, policy, owner, agent, open, request, tool, utc, submitRequest, decision, approve, withApproval, resume };
}
