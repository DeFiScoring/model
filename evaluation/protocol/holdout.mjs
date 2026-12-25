// Registry of private holdout cases. The repository stores random opaque ids
// and keyed commitments only. Prompts, answers, family names and the key stay
// with the custodian, outside Git and outside any retrieval environment.
//
// The commitment is an HMAC, not a plain hash: many answers have few possible
// values, and an unkeyed hash of one can be found by guessing.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { canonicalJson, compare, utcMs } from "../../src/validation/kernel/canonical.mjs";

export const REGISTRY_SCHEMA = "dsi.holdout-registry/2";
export const KINDS = Object.freeze({ engineering: ["routine-bug", "multi-file-feature", "comprehension", "security"], protocol: ["protocol-research"], quant: ["domain-calculation"], chain: ["chain-reconstruction"] });
const REGISTRY_KEYS = ["closed_at", "custodian_role", "entries", "implementation_role", "notice", "schema", "status"];
const ENTRY_KEYS = ["category", "commitment", "family", "fingerprint", "id", "kind", "mandatory", "registered_at", "status"];
/** Identities are compared exactly, so only one spelling of a name is accepted. */
export const isIdentity = (s) => typeof s === "string" && /^[a-z0-9][a-z0-9._-]{0,63}$/.test(s);

const mac = (key, label, value) => `hmac-sha256:${createHmac("sha256", key).update(`${label}\0${canonicalJson(value)}`).digest("hex")}`;
const checkKey = (key) => { if (!Buffer.isBuffer(key) || key.length < 32) throw new TypeError("the custodian key needs at least 32 bytes"); };
const META = ["id", "category", "kind", "mandatory", "family", "fingerprint", "registered_at"];
const commitment = (key, entry, material) => mac(key, "commitment", { ...Object.fromEntries(META.map((k) => [k, entry[k]])), material });

/**
 * Custodian side. `material` is the private { task, answer, family }. The
 * family is published only as a keyed code, equal for cases of one root cause.
 */
export function commit(material, { key, category, kind, mandatory, registered_at }) {
  checkKey(key);
  if (typeof material?.family !== "string" || !material.family) throw new TypeError("private material needs a family");
  const e = { id: `ho-${randomBytes(12).toString("hex")}`, category, kind, mandatory, family: mac(key, "family", material.family).replace("hmac-sha256:", "fam-").slice(0, 28), fingerprint: mac(key, "fingerprint", material), registered_at, status: "sealed" };
  return { ...e, commitment: commitment(key, e, material) };
}
/** Custodian side: does this private case, with these labels, match what was registered before the run? */
export function opens(entry, material, key) {
  checkKey(key);
  const a = Buffer.from(commitment(key, entry, material)), b = Buffer.from(String(entry.commitment));
  return a.length === b.length && timingSafeEqual(a, b);
}

const sameKeys = (o, keys) => o !== null && typeof o === "object" && !Array.isArray(o) && Object.keys(o).sort(compare).join() === keys.join();

export function registryProblems(r) {
  if (r?.schema !== REGISTRY_SCHEMA) return ["schema"];
  if (!sameKeys(r, REGISTRY_KEYS)) return ["registry_fields"];
  if (!Array.isArray(r.entries)) return ["entries"];
  const p = [], seen = { id: new Set(), commitment: new Set(), fingerprint: new Set() };
  if (!["awaiting_custodian", "active", "retired"].includes(r.status)) p.push("status");
  if (typeof r.notice !== "string") p.push("notice");
  if (!isIdentity(r.implementation_role)) p.push("implementation_role");
  if ((r.entries.length || r.status === "active") && (!isIdentity(r.custodian_role) || r.custodian_role === r.implementation_role)) p.push("custodian_not_independent");
  if (r.status === "active" && !r.entries.length) p.push("active_without_entries");
  if (r.status === "active" ? utcMs(r.closed_at) === null : r.closed_at !== null && utcMs(r.closed_at) === null) p.push("closed_at");
  r.entries.forEach((e, i) => {
    // Anything beyond the allowed fields could describe the private case.
    if (!sameKeys(e, ENTRY_KEYS)) { p.push(`fields_not_opaque:${i}`); return; }
    const at = `${i}`;
    if (!/^ho-[0-9a-f]{24}$/.test(e.id)) p.push(`id_not_opaque:${at}`);
    if (!/^fam-[0-9a-f]{24}$/.test(e.family)) p.push(`family_not_opaque:${at}`);
    for (const k of ["commitment", "fingerprint"]) if (!/^hmac-sha256:[0-9a-f]{64}$/.test(e[k])) p.push(`${k}:${at}`);
    for (const k of Object.keys(seen)) { if (seen[k].has(e[k])) p.push(`duplicate_${k}:${at}`); seen[k].add(e[k]); }
    if (!Object.hasOwn(KINDS, e.category) || !KINDS[e.category].includes(e.kind)) p.push(`kind:${at}`);
    if (typeof e.mandatory !== "boolean") p.push(`mandatory:${at}`);
    if (!["sealed", "used", "burned"].includes(e.status)) p.push(`entry_status:${at}`);
    const t = utcMs(e.registered_at), c = utcMs(r.closed_at);
    if (t === null || (c !== null && t > c)) p.push(`registered_at:${at}`);
  });
  return p;
}
