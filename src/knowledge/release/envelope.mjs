// Signed envelopes, wire-compatible with the website's intel.signed-envelope v1 (INT-027).
// Written from the published format. Nothing is imported from the website.
import { createPublicKey, verify } from "node:crypto";
import { canonical, fail, hasExactly, isObj, sha256, utcMs } from "../../intake/kit.mjs";

export const TYPES = Object.freeze({ manifest: "intel.release-manifest.v1", notice: "intel.revocation-notice.v1" });
const MAX_BYTES = 4 * 1024 * 1024;
const P = 2n ** 255n - 19n;
// y coordinates of the points of small order. A key there accepts forged signatures.
const SMALL_ORDER = new Set([0n, 1n, P - 1n,
  0x05fc536d880238b13933c6d305acdfd5f098eff289f4c345b027b2c28f95e826n,
  0x7a03ac9277fdc74ec6cc392cfa53202a0f67100d760b3cba4fd84d3d706a17c7n]);

const b64 = (s) => {
  const b = typeof s === "string" && /^[A-Za-z0-9_-]+$/.test(s) ? Buffer.from(s, "base64url") : null;
  // One byte string has one spelling. Loose trailing bits are refused.
  return b && b.toString("base64url") === s ? b : fail("envelope_malformed", "base64url");
};
const message = (type, payload) => Buffer.from(`intel-envelope-v1\n${type}\n${payload}`);

/** An escaped surrogate with an odd number of backslashes. After an even number, the text only talks about one. */
const LONE_SURROGATE = /(?<!\\)(?:\\\\)*\\ud[89a-f]/i;
/** Parses canonical JSON bytes, or refuses: two parsers must never read one object differently. */
export function parseCanonical(bytes, code) {
  let text, value, same = false;
  try { text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes); value = JSON.parse(text); same = canonical(value) === text && !LONE_SURROGATE.test(text); } catch { /* refused below */ }
  return same ? value : fail(code, "not canonical JSON");
}

function publicKey(keyring, keyId, at) {
  const k = isObj(keyring) && typeof keyId === "string" && Object.hasOwn(keyring, keyId) ? keyring[keyId] : null;
  if (!isObj(k)) fail("key_unknown");
  if (k.identity !== "release") fail("key_wrong_identity");
  if (!["active", "retiring"].includes(k.status)) fail("key_not_usable");
  if (!(at >= utcMs(k.not_before) && at < utcMs(k.not_after))) fail("key_outside_window");
  const x = isObj(k.public_key) ? (k.public_key.kty === "OKP" && k.public_key.crv === "Ed25519" && !("d" in k.public_key) ? k.public_key.x : null) : k.public_key;
  const raw = b64(x);
  const y = BigInt(`0x${Buffer.from(raw).reverse().toString("hex")}`) & (2n ** 255n - 1n);
  if (raw.length !== 32 || y >= P || SMALL_ORDER.has(y)) fail("key_weak");
  return createPublicKey({ key: { kty: "OKP", crv: "Ed25519", x }, format: "jwk" });
}

/** Verified payload and its digest. The payload is parsed only after the signature holds. at is in ms. */
export function openEnvelope(bytes, { keyring, type, at }) {
  if (!(bytes instanceof Uint8Array) || bytes.length > MAX_BYTES) fail("envelope_malformed", "size");
  let e;
  try { e = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)); } catch { fail("envelope_malformed", "not JSON"); }
  if (!hasExactly(e, ["schema", "version", "payload_type", "payload", "signature"]) || e.schema !== "intel.signed-envelope" || e.version !== 1 || !hasExactly(e.signature, ["key_id", "sig"])) fail("envelope_malformed", "fields");
  if (e.payload_type !== type) fail("envelope_wrong_type");
  const key = publicKey(keyring, e.signature.key_id, at);
  const sig = b64(e.signature.sig), payload = b64(e.payload);
  if (sig.length !== 64 || !verify(null, message(type, e.payload), key, sig)) fail("signature_invalid");
  return { payload: parseCanonical(payload, "payload_non_canonical"), sha256: sha256(payload), key_id: e.signature.key_id };
}

/**
 * Payload of an envelope that was verified when it was accepted and whose digest is pinned outside the store.
 * The key may have been revoked since. Use it to compare with earlier state, and never to serve text.
 */
export function readPinned(bytes, { type, sha256: want }) {
  let e;
  try { e = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)); } catch { fail("envelope_malformed", "not JSON"); }
  if (!isObj(e) || e.payload_type !== type) fail("envelope_wrong_type");
  const payload = b64(e.payload);
  return sha256(payload) === want ? parseCanonical(payload, "payload_non_canonical") : fail("envelope_changed");
}

/** sign(message) -> 64 bytes comes from an offline ceremony. DSI never holds a release key. */
export function sealEnvelope({ type, payload, key_id, sign }) {
  const body = Buffer.from(canonical(payload)).toString("base64url");
  return new Uint8Array(Buffer.from(canonical({ schema: "intel.signed-envelope", version: 1, payload_type: type, payload: body, signature: { key_id, sig: Buffer.from(sign(message(type, body))).toString("base64url") } })));
}
