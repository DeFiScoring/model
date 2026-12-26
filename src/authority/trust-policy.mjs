// The owner's trust policy: which issuer may speak for which reviewer, who is
// the same person behind two names, and who may approve what. The table
// OPERATIONS is code, so an edited policy cannot turn a human approval into a
// model review.
import { digest } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { utcMillis } from '../contracts/index.mjs';
import { hasExactKeys, isCount, isId, isObject } from '../../policy/capabilities/shapes.mjs';
import { publicKeyFrom } from './envelope.mjs';

// person: only a registered human may sign, also when the decision is a review and not an approval.
const op = (audience, subjects, { kind = 'human-approval', outcomes = ['allow'], person = kind === 'human-approval' } = {}) => Object.freeze({ audience, subjects, kind, outcomes, person });
export const OPERATIONS = Object.freeze({
  pr_submit: op('review', ['permission']),
  rights_grant: op('knowledge', ['evidence']),
  knowledge_admit: op('knowledge', ['evidence']),
  experience_admit: op('memory', ['evidence']),
  task_review: op('scheduler', ['patch', 'evidence'], { kind: 'review', outcomes: ['allow', 'deny'] }),
  task_resolve: op('scheduler', ['patch', 'evidence', 'task'], { outcomes: ['allow', 'deny'] }),
  store_adopt: op('scheduler', ['evidence']),
  gap_close: op('research', ['evidence'], { kind: 'review', person: true }),
  hosted_send: op('hosted', ['permission']),
  // Says that a reviewer will not judge this. A separate operation, so it can never be read as a review.
  review_abstain: op('scheduler', ['patch', 'evidence'], { kind: 'review', outcomes: ['abstain'] }),
  // Simulated lifecycle only (#51). Nothing here releases or deploys anything. One operation for each consequence: the
  // person who signs sees which one it is, and the policy can give each to other people.
  release_decide: op('operations', ['release'], { outcomes: ['allow', 'deny'] }),
  workflow_restart: op('operations', ['task']),
  workflow_rollback: op('operations', ['task']),
  workflow_close: op('operations', ['task']),
  lifecycle_restart: op('operations', ['task']),
  lifecycle_adopt: op('operations', ['task']),
  authority_resume: op('authority', ['permission']),
  clock_reset: op('authority', ['permission']),
  operation_resolve: op('authority', ['receipt']),
  trust_policy_update: op('authority', ['contract']),
});
/** The operation for each step of the simulated lifecycle that a person decides, by the name that #51 uses. */
export const LIFECYCLE = Object.freeze({ release: 'release_decide', resume: 'workflow_restart', rollback: 'workflow_rollback', close: 'workflow_close', resume_all: 'lifecycle_restart', adopt: 'lifecycle_adopt' });
/** What a decision is worth. It follows from the registered principal, never from the decision itself. */
export const ASSURANCE = Object.freeze({ human: 'human-approval', model: 'model-review', tool: 'automated-check' });
const DAY = 86_400_000;

/** Codes with a location, never a value from the file. */
export function trustPolicyProblems(p) {
  if (!hasExactKeys(p, ['schema', 'epoch', 'environment', 'principals', 'issuers', 'operations']) || p.schema !== 'dsi.trust-policy.v1' || !isCount(p.epoch) || p.epoch < 1 || ![p.principals, p.issuers, p.operations].every(isObject)) return ['policy_shape'];
  // Real reviewers need an owner decision and an independent review first (#47).
  if (p.environment !== 'test') return ['only_test_identities_are_enabled'];
  const out = []; const lower = new Set(); const kinds = new Map();
  for (const [i, [id, who]] of Object.entries(p.principals).entries()) {
    const at = `principals[${i}]`;
    if (!isId(id) || !hasExactKeys(who, ['identity', 'kind', 'roles', 'status']) || !isId(who.identity) || !Object.hasOwn(ASSURANCE, who.kind) || !Array.isArray(who.roles) || !who.roles.every((r) => typeof r === 'string') || !['active', 'withdrawn'].includes(who.status)) { out.push(`${at}:shape`); continue; }
    if (lower.has(id.toLowerCase())) out.push(`${at}:name_differs_only_in_case`);
    lower.add(id.toLowerCase());
    const identity = who.identity.toLowerCase();
    if ((kinds.get(identity) ?? who.kind) !== who.kind) out.push(`${at}:one_identity_two_kinds`);
    kinds.set(identity, who.kind);
    if (who.roles.includes('human-owner') && who.kind !== 'human') out.push(`${at}:owner_is_not_human`);
  }
  const keyIds = new Set(); const material = new Set();
  for (const [i, [id, iss]] of Object.entries(p.issuers).entries()) {
    const at = `issuers[${i}]`;
    if (!isId(id) || !hasExactKeys(iss, ['principals', 'audiences', 'keys']) || ![iss.principals, iss.audiences, iss.keys].every(Array.isArray)) { out.push(`${at}:shape`); continue; }
    if (iss.principals.some((x) => !Object.hasOwn(p.principals, x))) out.push(`${at}:unknown_principal`);
    for (const k of iss.keys) {
      if (!hasExactKeys(k, ['keyid', 'public_key', 'not_before', 'not_after', 'status']) || !isId(k.keyid) || !['active', 'withdrawn'].includes(k.status) || !(utcMillis(String(k.not_before)) < utcMillis(String(k.not_after)))) { out.push(`${at}:key_shape`); continue; }
      if (!publicKeyFrom(k.public_key)) out.push(`${at}:key_weak_or_malformed`);
      // One key under two names would hide that one signer holds both.
      if (keyIds.has(k.keyid) || material.has(k.public_key)) out.push(`${at}:key_reused`);
      keyIds.add(k.keyid); material.add(k.public_key);
    }
  }
  for (const [i, [name, o]] of Object.entries(p.operations).entries()) {
    if (!Object.hasOwn(OPERATIONS, name) || !hasExactKeys(o, ['reviewer_roles', 'purposes', 'max_age_ms', 'max_run_ms']) || ![o.reviewer_roles, o.purposes].every((l) => Array.isArray(l) && l.length && l.every((x) => typeof x === 'string'))
      || ![o.max_age_ms, o.max_run_ms].every((n) => isCount(n) && n > 0 && n <= DAY)) out.push(`operations[${i}]:shape`);
  }
  return out;
}

/** Freezes a checked copy. Later changes to the caller's object have no effect. */
export function loadTrustPolicy(value) {
  const list = trustPolicyProblems(value);
  if (list.length) throw new DsiError('refused', 'trust_policy_invalid', list.slice(0, 8).join(', '));
  const policy = structuredClone(value);
  const keys = new Map();
  for (const [issuer, iss] of Object.entries(policy.issuers)) for (const k of iss.keys) keys.set(k.keyid, { ...k, issuer, key: publicKeyFrom(k.public_key), from: utcMillis(k.not_before), to: utcMillis(k.not_after) });
  const principal = (id) => (typeof id === 'string' && Object.hasOwn(policy.principals, id) ? policy.principals[id] : null);
  const aliasesOf = (id) => { const x = principal(id)?.identity.toLowerCase(); return x ? Object.keys(policy.principals).filter((k) => policy.principals[k].identity.toLowerCase() === x) : [id]; };
  return Object.freeze({
    policy, digest: digest(policy), epoch: policy.epoch, principal,
    keyOf: (id) => keys.get(id) ?? null,
    identityOf: (id) => principal(id)?.identity.toLowerCase() ?? null,
    aliasesOf,
    /** Registrations for the capability broker, so that one file names everybody. Approvals go through the ledger. */
    brokerPrincipals: () => Object.fromEntries(Object.entries(policy.principals).filter(([, w]) => w.status === 'active').map(([id, w]) => [id, w.kind === 'human' ? { kind: 'human', roles: [], approves: [], names: aliasesOf(id) } : { kind: w.kind, roles: [...w.roles], names: aliasesOf(id) }])),
  });
}
