// Canonical JSON and digests. Every digest in DSI is over these bytes.
import { createHash } from "node:crypto";

/** Code-unit order. Never use localeCompare for anything that is digested. */
export const compare = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

export const sha256 = (data) => createHash("sha256").update(data).digest("hex");

/**
 * Deterministic JSON: sorted keys, no whitespace. Throws on values JSON would
 * silently drop or change, because a digest must not hide them.
 */
export function canonical(value) {
  if (value === null || typeof value === "boolean" || typeof value === "string") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new TypeError("canonical: non-finite number");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return `[${Array.from(value, canonical).join(",")}]`;
  if (typeof value === "object") {
    const proto = Object.getPrototypeOf(value);
    if (proto !== Object.prototype && proto !== null) throw new TypeError("canonical: only plain objects");
    return `{${Object.keys(value).sort(compare).map((k) => `${JSON.stringify(k)}:${canonical(value[k])}`).join(",")}}`;
  }
  throw new TypeError(`canonical: unsupported ${typeof value}`);
}

export const digest = (value) => sha256(canonical(value));

function sorted(value) {
  if (Array.isArray(value)) return value.map(sorted);
  if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort(compare).map((k) => [k, sorted(value[k])]));
  return value;
}

/** Key-sorted, indented JSON for files that people review in Git. */
export function pretty(value) {
  canonical(value);
  return `${JSON.stringify(sorted(value), null, 2)}\n`;
}
