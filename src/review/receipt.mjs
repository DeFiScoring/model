// Signed verification receipts. The receipt is the shared dsi.receipt.v1; the
// envelope adds the verifier's Ed25519 signature. A digest alone would show
// damage, not who verified.
import { sign } from 'node:crypto';
import { problems } from '../contracts/index.mjs';
import { canonical, digest } from '../lib/canonical.mjs';
import { signatureValid } from '../../policy/capabilities/approval.mjs';
import { hasExactKeys } from '../../policy/capabilities/shapes.mjs';

const payload = (receipt) => Buffer.from(`dsi.signed-receipt.v1\n${canonical(receipt)}`);
export const signReceipt = (receipt, privateKey) => ({ schema: 'dsi.signed-receipt.v1', receipt, signature: sign(null, payload(receipt), privateKey).toString('base64') });

/** Null when the envelope is a valid receipt by a registered verifier, else a code. verifiers: { [id]: { role, kind, public_key } } */
export function receiptProblem(envelope, verifiers) {
  if (!hasExactKeys(envelope, ['schema', 'receipt', 'signature']) || envelope.schema !== 'dsi.signed-receipt.v1' || typeof envelope.signature !== 'string' || problems('receipt', envelope.receipt).length) return 'receipt_malformed';
  const by = envelope.receipt.verifier; const who = Object.hasOwn(verifiers, by.id) ? verifiers[by.id] : null;
  if (!who || who.role !== by.role || who.kind !== by.kind) return 'verifier_not_registered';
  return signatureValid(payload(envelope.receipt), envelope.signature, who.public_key) ? null : 'receipt_signature';
}

/** Equal for two verifiers that reached the same verdict on the same inputs. Leaves out who, when and on which machine. */
export function verdictDigest({ task_id, subject, repo, base_sha, checks, counts, result }) {
  return digest({ task_id, subject, repo, base_sha, checks, counts, result });
}
