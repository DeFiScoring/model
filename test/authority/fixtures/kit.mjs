// Ephemeral identities and a synthetic trust policy. Keys are made per run
// and approve nothing outside the test process.
import { generateKeyPairSync } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createAuthority } from '../../../policy/capabilities/authority.mjs';
import { Broker } from '../../../policy/capabilities/broker.mjs';
import { statementFor } from '../../../src/authority/decision.mjs';
import { sealStatement } from '../../../src/authority/envelope.mjs';
import { Ledger } from '../../../src/authority/ledger.mjs';
import { OPERATIONS } from '../../../src/authority/trust-policy.mjs';
import { digest } from '../../../src/lib/canonical.mjs';

export const T0 = 1_900_000_000_000;
export const utc = (ms) => new Date(ms).toISOString();
export const D = (s) => digest(`synthetic:${s}`);
export const SHA = 'a'.repeat(40);
export const REPO = 'synthetic-owner/synthetic-repo';

export function identity() {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  return { privateKey, x: publicKey.export({ format: 'jwk' }).x, pem: publicKey.export({ type: 'spki', format: 'pem' }) };
}
const person = (id, kind, roles, over = {}) => ({ identity: id, kind, roles, status: 'active', ...over });
export const keyEntry = (keyid, x, over = {}) => ({ keyid, public_key: x, not_before: '2026-01-01T00:00:00Z', not_after: utc(T0 + 30 * 86_400_000), status: 'active', ...over });

export function trustPolicy(keys, over = {}) {
  const audiences = [...new Set(Object.values(OPERATIONS).map((o) => o.audience))];
  const principals = {
    'owner-1': person('owner-1', 'human', ['human-owner']), 'owner-2': person('owner-2', 'human', ['human-owner']),
    // The same person as owner-1 under a second name, and a writer who is also an owner elsewhere.
    'owner-1b': person('owner-1', 'human', ['human-owner']), 'writer-human': person('owner-2', 'human', ['python-ml-engineer']),
    'model-writer': person('model-w', 'model', ['python-ml-engineer']), 'model-reviewer': person('model-r', 'model', ['independent-code-reviewer']),
    'tool-verifier': person('tool-v', 'tool', ['test-simulation-engineer']), 'tool-security': person('tool-s', 'tool', ['security-reviewer']), 'host-1': person('host-1', 'tool', ['lead-orchestrator']),
    ...over.principals,
  };
  const people = Object.keys(principals).filter((p) => principals[p].kind === 'human');
  return {
    schema: 'dsi.trust-policy.v1', epoch: 1, environment: 'test', principals,
    issuers: {
      'issuer-people': { principals: people, audiences, keys: [keyEntry('key-people', keys.people.x)] },
      'issuer-model': { principals: ['model-reviewer'], audiences: ['scheduler', 'review'], keys: [keyEntry('key-model', keys.model.x)] },
      'issuer-tool': { principals: ['tool-verifier'], audiences: ['scheduler', 'review'], keys: [keyEntry('key-tool', keys.tool.x)] },
      'issuer-security': { principals: ['tool-security'], audiences: ['scheduler', 'review'], keys: [keyEntry('key-security', keys.security.x)] },
    },
    operations: Object.fromEntries(Object.keys(OPERATIONS).map((o) => [o, { reviewer_roles: OPERATIONS[o].kind === 'review' ? ['independent-code-reviewer', 'test-simulation-engineer', 'security-reviewer'] : ['human-owner'], purposes: ['delivery', 'recovery', 'submit'], max_age_ms: 3_600_000, max_run_ms: 60_000 }])),
    ...over.top,
  };
}
export const context = (over = {}) => ({ purpose: 'recovery', actor: 'host-1', task_id: 'task.recovery', issue: 47, repo: REPO, revision: SHA, authors: ['host-1'], ...over });
export const request = (over = {}) => ({
  operation: 'knowledge_admit', audience: 'knowledge', purpose: 'delivery', actor: 'host-1', task_id: 'task.one', issue: 47, repo: REPO, revision: SHA,
  input_digest: D('input'), patch_digest: D('patch'), subject: { kind: 'evidence', digest: D('subject') }, authors: ['model-writer'], ...over,
});

/** approve(request, changes): `s` changes the statement and `d` the decision, after which the signature is made. */
export function signer({ ledger, clock, keys }) {
  let n = 0;
  return (r, { d = {}, s = {}, by = 'owner-1', role = 'human-owner', kind = 'human', signer: who = 'people', keyid = `key-${who}`, issuer = `issuer-${who}`, trust = ledger.trust, epoch = ledger.authority.meta().epoch } = {}) => {
    n += 1;
    const decision = { schema: 'dsi.decision.v1', id: `decision.n${n}`, kind: OPERATIONS[r.operation]?.kind ?? 'human-approval', outcome: 'allow', reason: 'reviewed', decided_by: { id: by, role, kind }, evidence_ids: [], decided_at: utc(clock.t), expires_at: utc(clock.t + 600_000) };
    const st = statementFor(r, { issuer, trust, authority_epoch: epoch, decision });
    return sealStatement({ ...st, ...s, decision: { ...st.decision, ...d } }, { keyid, privateKey: keys[who].privateKey });
  };
}
export const makeKeys = () => ({ people: identity(), model: identity(), tool: identity(), security: identity(), stranger: identity() });

export function world(t, { start = T0, policy: over = {}, tools = {} } = {}) {
  const root = mkdtempSync(join(tmpdir(), 'dsi-authority-'));
  const dirs = { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') }; const clock = { t: start };
  const keys = makeKeys();
  const policy = trustPolicy(keys, over); const now = () => clock.t;
  const authority = createAuthority({ ...dirs, now }); const ledger = Ledger.install({ authority, policy });
  t.after(() => { try { authority.close(); } catch { /* closed by the test */ } rmSync(root, { recursive: true, force: true }); });
  const approve = signer({ ledger, clock, keys });
  const broker = (o = {}) => new Broker({ authority, principals: ledger.trust.brokerPrincipals(), tools, approvals: ledger.brokerApprovals({ resume: context({ task_id: 'authority.resume' }) }), ...o });
  return { root, dirs, clock, now, keys, policy, authority, ledger, approve, broker };
}
/** A simulated target that counts what reaches it. */
export function target({ fail = null } = {}) {
  const x = { effects: [], scope: 'simulated', async perform({ idempotency_key }) { if (fail === 'before') throw new Error('synthetic'); x.effects.push(idempotency_key); if (fail === 'after') throw new Error('synthetic secret=hunter2hunter2'); return { n: x.effects.length }; }, probe: async () => (x.effects.length ? 'done' : 'not_done') };
  return x;
}
