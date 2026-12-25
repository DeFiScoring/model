// Digests and seals for the validation packages, over the shared canonical JSON.
// A seal shows that content is unchanged since it was sealed. It is not a
// signature: anyone can edit an object and seal it again.
import { canonical as canonicalJson, compare, digest, sha256 as sha256Hex } from "../../lib/canonical.mjs";

export { canonicalJson, compare, digest, sha256Hex };
export const isDigest = (d) => typeof d === "string" && /^[0-9a-f]{64}$/.test(d);

/** Adds `digest`, computed over every other field. */
export function seal(body) {
  const { digest: _ignored, ...rest } = body;
  return { ...rest, digest: digest(rest) };
}
/** True only for an object whose digest matches its own content. */
export function sealed(obj) {
  if (!obj || typeof obj !== "object" || !isDigest(obj.digest)) return false;
  const { digest: d, ...rest } = obj;
  try { return digest(rest) === d; } catch { return false; }
}
export function deepFreeze(o) {
  if (o && typeof o === "object" && !Object.isFrozen(o)) { Object.freeze(o); Object.values(o).forEach(deepFreeze); }
  return o;
}
/** Strict UTC timestamp to epoch ms, or null. Impossible dates are null, not rolled over. */
export function utcMs(s) {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(s)) return null;
  const t = Date.parse(s);
  return Number.isFinite(t) && new Date(t).toISOString() === s.replace("Z", ".000Z") ? t : null;
}
