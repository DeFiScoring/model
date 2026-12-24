// Verifies one signed authorization against the operation that is about to
// run. The request comes from the code that performs the operation, built
// from its own facts. Every bound field is compared; the first difference in
// a fixed order gives the code.
import { problems, utcMillis } from '../contracts/index.mjs';
import { digest } from '../lib/canonical.mjs';
import { DIGEST, hasExactKeys, isCount, isId, REVISION } from '../../policy/capabilities/shapes.mjs';
import { isEnvelope, openEnvelope } from './envelope.mjs';
import { ASSURANCE, OPERATIONS } from './trust-policy.mjs';

const REPO = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/;
const PURPOSE = /^[a-z][a-z0-9_-]{0,79}$/;
const BOUND = ['operation', 'audience', 'purpose', 'actor', 'task_id', 'repo', 'revision', 'input_digest', 'patch_digest'];
const STATEMENT = ['schema', 'issuer', ...BOUND, 'issues', 'trust_epoch', 'authority_epoch', 'decision'];
const DIFFERENT = { operation: 'wrong_operation', audience: 'wrong_audience', purpose: 'wrong_purpose', actor: 'wrong_actor', task_id: 'wrong_task', repo: 'wrong_repository', revision: 'revision_changed', input_digest: 'input_changed', patch_digest: 'patch_changed' };
const isIssue = (n) => isCount(n) && n > 0;

/**
 * request: { operation, audience, purpose, actor, task_id, issue, repo, revision, input_digest, patch_digest,
 *            subject: { kind, digest }, authors: [principal ids] }
 * patch_digest is null when the operation has no patch. authors made what is being decided on.
 */
export function isRequest(r) {
  return hasExactKeys(r, [...BOUND, 'issue', 'subject', 'authors']) && Object.hasOwn(OPERATIONS, r.operation) && OPERATIONS[r.operation].audience === r.audience && PURPOSE.test(r.purpose)
    && isId(r.actor) && isId(r.task_id) && isIssue(r.issue) && REPO.test(r.repo) && REVISION.test(r.revision) && DIGEST.test(r.input_digest) && (r.patch_digest === null || DIGEST.test(r.patch_digest))
    && hasExactKeys(r.subject, ['kind', 'digest']) && OPERATIONS[r.operation].subjects.includes(r.subject.kind) && DIGEST.test(r.subject.digest)
    && Array.isArray(r.authors) && r.authors.length > 0 && r.authors.length <= 32 && r.authors.every(isId);
}

/**
 * Names the effect, not the approval: two approvals for one effect share it. The subject is left out, because it can
 * hold details of the approval such as an expiry. input_digest therefore has to cover everything that makes an effect.
 */
export const operationKey = ({ operation, audience, task_id, repo, revision, input_digest, patch_digest }) => digest({ schema: 'dsi.operation-key.v1', operation, audience, task_id, repo, revision, input_digest, patch_digest });

/** What the approver signs for this request. `decision` is the shared dsi.decision.v1 without subject and policy digest. */
export function statementFor(request, { issuer, issues = [request.issue], trust, authority_epoch, decision }) {
  return {
    schema: 'dsi.authorization.v1', issuer, ...Object.fromEntries(BOUND.map((k) => [k, request[k]])), issues, trust_epoch: trust.epoch, authority_epoch,
    decision: { ...decision, subject: request.subject, policy_digest: trust.digest },
  };
}

const wellFormed = (s) => hasExactKeys(s, STATEMENT) && s.schema === 'dsi.authorization.v1' && isCount(s.trust_epoch) && isCount(s.authority_epoch)
  && Array.isArray(s.issues) && s.issues.length > 0 && s.issues.length <= 64 && s.issues.every(isIssue) && problems('decision', s.decision).length === 0;

/**
 * Returns { code, statement, keyid }; code is null when the envelope authorizes exactly this request now.
 * trust: a loaded trust policy. revoked(kind, id) reads the durable revocations.
 */
export function checkDecision(envelope, request, { trust, authorityEpoch, now, revoked = () => false }) {
  const no = (code) => ({ code, statement: null, keyid: null });
  if (!isRequest(request)) return no('request_malformed');
  if (envelope === null || envelope === undefined) return no('decision_required');
  if (!isEnvelope(envelope)) return no('envelope_malformed');
  const { keyid } = envelope.signatures[0]; const key = trust.keyOf(keyid);
  if (!key) return no('issuer_unknown');
  if (key.status !== 'active' || revoked('signing-key', keyid) || revoked('actor', key.issuer)) return no('key_withdrawn');
  if (now < key.from || now >= key.to) return no('key_outside_window');
  const s = openEnvelope(envelope, key.key);
  if (s === null) return no('signature_invalid');
  if (!wellFormed(s)) return no('statement_malformed');
  const issuer = trust.policy.issuers[key.issuer]; const rule = OPERATIONS[request.operation]; const limits = Object.hasOwn(trust.policy.operations, request.operation) ? trust.policy.operations[request.operation] : null;
  const d = s.decision;
  if (s.issuer !== key.issuer || !issuer.audiences.includes(request.audience)) return no('issuer_not_allowed');
  if (!limits) return no('operation_not_enabled');
  if (s.trust_epoch !== trust.epoch || d.policy_digest !== trust.digest) return no('trust_policy_changed');
  if (s.authority_epoch !== authorityEpoch) return no('authority_epoch_changed');
  for (const k of BOUND) if (s[k] !== request[k]) return no(DIFFERENT[k]);
  if (!limits.purposes.includes(request.purpose)) return no('wrong_purpose');
  if (!s.issues.includes(request.issue)) return no('issue_out_of_scope');
  if (d.subject.kind !== request.subject.kind || d.subject.digest !== request.subject.digest) return no('subject_changed');
  if (d.kind !== rule.kind) return no('wrong_decision_kind');
  if (!rule.outcomes.includes(d.outcome)) return no('not_allowed');

  const by = d.decided_by; const who = trust.principal(by.id);
  if (!who || who.kind !== by.kind || !who.roles.includes(by.role) || !issuer.principals.includes(by.id)) return no('reviewer_unknown');
  if (who.status !== 'active' || trust.aliasesOf(by.id).some((id) => revoked('actor', id))) return no('reviewer_withdrawn');
  if (!limits.reviewer_roles.includes(by.role) || (rule.kind === 'human-approval' && who.kind !== 'human')) return no('reviewer_not_allowed');
  // An unregistered author could be the reviewer under another name.
  const others = [...request.authors, request.actor];
  if (others.some((id) => trust.identityOf(id) === null)) return no('author_unknown');
  if (trust.principal(request.actor).status !== 'active' || trust.aliasesOf(request.actor).some((id) => revoked('actor', id))) return no('actor_withdrawn');
  if (others.some((id) => trust.identityOf(id) === trust.identityOf(by.id))) return no('reviewer_is_author');

  const from = utcMillis(d.decided_at); const to = utcMillis(d.expires_at);
  if (to <= from || to - from > limits.max_age_ms) return no('decision_lifetime');
  if (now < from) return no('decision_not_yet_valid');
  if (now >= to) return no('decision_expired');
  if (revoked('approval', d.id)) return no('decision_revoked');
  return { code: null, statement: s, keyid, assurance: ASSURANCE[who.kind] };
}
