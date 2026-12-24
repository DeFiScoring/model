// Human approvals. The approval itself is a shared dsi.decision.v1 of kind
// "human-approval"; the envelope adds the authority epoch and an Ed25519
// signature. A decision without a valid signature approves nothing.
import { createPublicKey, sign, verify } from 'node:crypto';
import { problems, utcMillis } from '../../src/contracts/index.mjs';
import { canonical, digest } from '../../src/lib/canonical.mjs';
import { hasExactKeys, isCount } from './shapes.mjs';

const payload = (decision, epoch) => Buffer.from(`dsi.signed-decision.v1\n${canonical({ decision, epoch })}`);
export const approvalDigest = (a) => digest(a);

/** For the human's own tool and for tests. No agent process holds this key. */
export function signDecision(decision, epoch, privateKey) {
  return { schema: 'dsi.signed-decision.v1', decision, epoch, signature: sign(null, payload(decision, epoch), privateKey).toString('base64') };
}

/** Null when `a` approves `expected`, otherwise a denial code. Single use is the caller's transaction. */
export function approvalProblem(a, { principals, expected, epoch, now, maxAgeMs, policyDigest }) {
  if (a === null || a === undefined) return 'approval_required';
  if (!hasExactKeys(a, ['schema', 'decision', 'epoch', 'signature']) || a.schema !== 'dsi.signed-decision.v1' || !isCount(a.epoch) || typeof a.signature !== 'string'
    || problems('decision', a.decision).length) return 'approval_malformed';
  const d = a.decision;
  const who = Object.hasOwn(principals, d.decided_by.id) ? principals[d.decided_by.id] : null;
  if (!who || who.kind !== 'human' || d.decided_by.role !== 'human-owner' || !who.approves?.includes(expected.operation)) return 'approver_not_authorized';
  if (d.decided_by.id === expected.actor) return 'approver_is_actor';
  let good;
  try {
    const key = createPublicKey(who.public_key);
    good = key.asymmetricKeyType === 'ed25519' && verify(null, payload(d, a.epoch), key, Buffer.from(a.signature, 'base64'));
  } catch { good = false; }
  if (!good) return 'approval_signature';
  if (d.kind !== 'human-approval' || d.outcome !== 'allow' || d.subject.kind !== expected.subject_kind || d.subject.digest !== expected.binding || d.policy_digest !== policyDigest) return 'approval_mismatch';
  if (a.epoch !== epoch) return 'approval_stale_epoch';
  const from = utcMillis(d.decided_at); const to = utcMillis(d.expires_at);
  if (to <= from || to - from > maxAgeMs) return 'approval_lifetime';
  if (now < from) return 'approval_not_yet_valid';
  if (now >= to) return 'approval_expired';
  return null;
}
