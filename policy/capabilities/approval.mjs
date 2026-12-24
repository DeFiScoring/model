// Human approvals: an Ed25519 signature over one exact request binding.
import { sign, verify, createPublicKey } from 'node:crypto';
import { canonicalJson, DIGEST, hasExactKeys, ID, isCount } from './canonical.mjs';

export const APPROVAL_FIELDS = Object.freeze(['schema', 'approval_id', 'approver', 'actor', 'operation', 'destination', 'binding', 'epoch', 'approved_at', 'expires_at']);
const DOMAIN = 'dsi.approval.v1\n';
const payload = (a) => Buffer.from(DOMAIN + canonicalJson(Object.fromEntries(APPROVAL_FIELDS.map((k) => [k, a[k]]))));

/** For the human's own tool and for tests. No agent process holds this key. */
export function signApproval(fields, privateKey) {
  const a = { schema: 'dsi.approval.v1', ...fields };
  return { ...a, signature: sign(null, payload(a), privateKey).toString('base64') };
}

/** Null when valid for `expected`, otherwise a denial code. Single use is the caller's transaction. */
export function approvalProblem(a, { principals, expected, epoch, now, maxAgeMs }) {
  if (a === null || a === undefined) return 'approval-required';
  if (!hasExactKeys(a, [...APPROVAL_FIELDS, 'signature']) || a.schema !== 'dsi.approval.v1' || !ID.test(a.approval_id) || typeof a.approver !== 'string'
    || !DIGEST.test(a.binding) || !isCount(a.epoch) || !isCount(a.approved_at) || !isCount(a.expires_at) || typeof a.signature !== 'string') return 'approval-malformed';
  const who = Object.hasOwn(principals, a.approver) ? principals[a.approver] : null;
  if (!who || who.kind !== 'human' || !who.approves?.includes(a.operation)) return 'approver-not-authorized';
  if (a.approver === expected.actor) return 'approver-is-actor';
  let good = false;
  try {
    const key = createPublicKey(who.public_key);
    good = key.asymmetricKeyType === 'ed25519' && verify(null, payload(a), key, Buffer.from(a.signature, 'base64'));
  } catch { good = false; }
  if (!good) return 'approval-signature';
  if (a.actor !== expected.actor || a.operation !== expected.operation || a.destination !== expected.destination || a.binding !== expected.binding) return 'approval-mismatch';
  if (a.epoch !== epoch) return 'approval-stale-epoch';
  if (a.expires_at <= a.approved_at || a.expires_at - a.approved_at > maxAgeMs) return 'approval-lifetime';
  if (now < a.approved_at) return 'approval-not-yet-valid';
  if (now >= a.expires_at) return 'approval-expired';
  return null;
}
