// Which records may be used for which purpose. A right is specific to a
// purpose and does not follow from another one: permission to retrieve a text
// is not permission to train on it. A record is only as usable as its whole
// ancestry, and anything unknown is a refusal.
import { isIdentity } from "../protocol/holdout.mjs";
import { compare, digest, isDigest, seal, utcMs } from "../../src/validation/kernel/canonical.mjs";

/** Where admitted material may come from. Anything else, benchmark material included, is refused. */
export const ORIGINS = Object.freeze(["synthetic", "authored", "public-source"]);
export const PURPOSES = Object.freeze(["retrieve", "tool-fixture", "prompt-example", "train-experiment"]);

/**
 * Terms that are known to allow reuse with at most attribution. Any other text, such as "none" or "unknown", is a
 * refusal. A licence alone is not enough: the right for the purpose is checked separately.
 */
export const LICENCES = Object.freeze(["own-work", "CC0-1.0", "CC-BY-4.0", "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"]);

/** Reasons one record, on its own, may not serve the purpose at this time. */
function ownProblems(r, purpose, now) {
  const p = [];
  if (!isDigest(r.content_digest)) p.push("content_not_pinned");
  if (!ORIGINS.includes(r.origin) || r.split !== "development" || (r.evaluation_family ?? null) !== null) p.push("evaluation_lineage_or_unknown_origin");
  if (r.classification !== "public" && r.classification !== "synthetic") p.push("not_public_or_synthetic");
  if (r.admission !== "admitted" || !isIdentity(r.author) || !isIdentity(r.admitted_by) || r.admitted_by === r.author) p.push("not_independently_admitted");
  if (r.revoked_at !== null) p.push("revoked");
  if (r.consent === "withdrawn") p.push("consent_withdrawn"); else if (r.consent !== "granted" && r.consent !== "not_required") p.push("consent_unknown");
  const g = Array.isArray(r.rights) ? r.rights.filter((x) => x?.purpose === purpose) : [];
  if (!r.licence) p.push("licence_missing"); else if (!LICENCES.includes(r.licence)) p.push("licence_not_recognised");
  if (!g.some((x) => x.granted === true && x.reference && utcMs(x.expires_at) !== null && utcMs(x.expires_at) > now)) p.push(`right_missing:${purpose}`);
  if (g.some((x) => x.granted !== true)) p.push(`right_refused:${purpose}`);
  return p;
}
/** Checks every candidate and all of its ancestors. Returns the usable ids and, for each refused id, why. */
export function trace(records, candidates, { purpose, now }) {
  const t = utcMs(now); if (!PURPOSES.includes(purpose) || t === null) throw new TypeError("purpose and time are required");
  const by = new Map(records.map((r) => [r.id, r])), refused = {}, usable = [];
  if (by.size !== records.length) throw new TypeError("duplicate record id");
  for (const id of [...new Set(candidates)].sort(compare)) {
    const why = new Set(), done = new Set(), stack = [[id, []]];
    while (stack.length) {
      const [x, path] = stack.pop(), r = by.get(x), own = x === id ? "" : `ancestor ${x}: `;
      if (path.includes(x)) { why.add("ancestry_cycle"); continue; }
      if (done.has(x)) continue; done.add(x);
      if (!r) { why.add(`${own}unknown_record`); continue; }
      for (const p of ownProblems(r, purpose, t)) why.add(own + p);
      if (!Array.isArray(r.parents)) { why.add(`${own}ancestry_undeclared`); continue; }
      for (const q of r.parents) stack.push([q, [...path, x]]);
    }
    if (why.size) refused[id] = [...why].sort(compare); else usable.push(id);
  }
  return seal({ schema: "dsi.rights-trace/1", purpose, at: now, usable, refused, records_digest: digest(JSON.parse(JSON.stringify([...by.values()].sort((a, b) => compare(a.id, b.id))))) });
}
