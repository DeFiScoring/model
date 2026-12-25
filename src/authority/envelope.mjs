// Signed statements in the DSSE v1 format (the envelope of in-toto and
// Sigstore), with Ed25519 from node:crypto. The type is signed too, so a
// signature made for another kind of document never verifies here.
import { createPublicKey, sign, verify } from 'node:crypto';
import { canonical } from '../lib/canonical.mjs';
import { hasExactKeys } from '../../policy/capabilities/shapes.mjs';

export const PAYLOAD_TYPE = 'application/vnd.dsi.authorization.v1+json';
/** Limit for the encoded payload. It is checked before anything is decoded. */
export const MAX_PAYLOAD_CHARS = 16_384;
const P = 2n ** 255n - 19n;
// y coordinates of the points of small order (RFC 8032 curve). Such a key accepts forged signatures.
const SMALL_ORDER = new Set([0n, 1n, P - 1n, 0x05fc536d880238b13933c6d305acdfd5f098eff289f4c345b027b2c28f95e826n, 0x7a03ac9277fdc74ec6cc392cfa53202a0f67100d760b3cba4fd84d3d706a17c7n]);

const pae = (body) => Buffer.concat([Buffer.from(`DSSEv1 ${PAYLOAD_TYPE.length} ${PAYLOAD_TYPE} ${body.length} `), body]);

/** One byte string has one accepted spelling. Returns null for any other. */
function decode(s, encoding) {
  if (typeof s !== 'string') return null;
  const b = Buffer.from(s, encoding);
  return b.length && b.toString(encoding) === s ? b : null;
}

/** An Ed25519 key from its 32 raw bytes in base64url, or null when it is malformed or weak. */
export function publicKeyFrom(x) {
  const raw = decode(x, 'base64url');
  if (raw?.length !== 32) return null;
  const y = BigInt(`0x${Buffer.from(raw).reverse().toString('hex')}`) & (2n ** 255n - 1n);
  if (y >= P || SMALL_ORDER.has(y)) return null;
  try { return createPublicKey({ key: { kty: 'OKP', crv: 'Ed25519', x }, format: 'jwk' }); } catch { return null; }
}

/** For the approver's own tool and for tests. No agent process holds this key. */
export function sealStatement(statement, { keyid, privateKey }) {
  const body = Buffer.from(canonical(statement));
  return { payloadType: PAYLOAD_TYPE, payload: body.toString('base64'), signatures: [{ keyid, sig: sign(null, pae(body), privateKey).toString('base64') }] };
}

/** True for a bounded envelope of this type with one signature. Says nothing about who signed. */
export function isEnvelope(e) {
  return hasExactKeys(e, ['payloadType', 'payload', 'signatures']) && e.payloadType === PAYLOAD_TYPE && typeof e.payload === 'string' && e.payload.length <= MAX_PAYLOAD_CHARS
    && Array.isArray(e.signatures) && e.signatures.length === 1 && hasExactKeys(e.signatures[0], ['keyid', 'sig'])
    && typeof e.signatures[0].keyid === 'string' && e.signatures[0].keyid.length <= 128 && typeof e.signatures[0].sig === 'string' && e.signatures[0].sig.length === 88;
}

/** The statement, or null. The payload is parsed only after the signature holds. */
export function openEnvelope(e, key) {
  const body = decode(e.payload, 'base64'); const sig = decode(e.signatures[0].sig, 'base64');
  if (!body || sig?.length !== 64 || !verify(null, pae(body), key, sig)) return null;
  // Two parsers must never read one signed object in two ways.
  try { const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(body); const v = JSON.parse(text); return canonical(v) === text ? v : null; } catch { return null; }
}
