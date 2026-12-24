// Canonical JSON and digests. Object keys are sorted, so a digest depends on
// content and never on construction order. BigInt, undefined and non-finite
// numbers are refused instead of being silently dropped or changed.
import { createHash } from "node:crypto";

export function canonical(v) {
  if (v === null || typeof v === "boolean" || typeof v === "string") return JSON.stringify(v);
  if (typeof v === "number") {
    if (!Number.isFinite(v)) throw new TypeError("canonical_non_finite_number");
    return JSON.stringify(v);
  }
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (typeof v === "object") {
    return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonical(v[k])}`).join(",")}}`;
  }
  throw new TypeError(`canonical_unsupported_${typeof v}`);
}
export const digest = (v) => "sha256:" + createHash("sha256").update(canonical(v)).digest("hex");
export const deepFreeze = (v) => {
  if (v && typeof v === "object" && !Object.isFrozen(v)) { Object.freeze(v); Object.values(v).forEach(deepFreeze); }
  return v;
};
