// Bitemporal reads. Every observation carries the time it describes (`as_of`)
// and the time it became available (`known_at`). A replay at cutoff T may use
// only what was known at T, so a late revision cannot reach back in time.
import { compare, digest, utcMs } from "./kernel/canonical.mjs";
import { isExact } from "./kernel/rational.mjs";

const FIELDS = ["id", "entity", "field", "value", "unit", "as_of", "known_at", "source", "revision"];

export function observationProblems(o) {
  const p = [];
  for (const k of FIELDS) if (!(k in (o ?? {}))) p.push(`missing:${k}`);
  if (p.length) return p;
  if (utcMs(o.as_of) === null || utcMs(o.known_at) === null) p.push("time_invalid");
  else if (utcMs(o.known_at) < utcMs(o.as_of)) p.push("known_before_it_happened");
  if (!Number.isSafeInteger(o.revision) || o.revision < 0) p.push("revision_invalid");
  if (!o.unit) p.push("unit_missing");
  if (typeof o.value === "number" && !Number.isSafeInteger(o.value)) p.push("inexact_value"); // decimals travel as strings
  return p;
}
export const observationDigest = (o) => digest(Object.fromEntries(FIELDS.map((k) => [k, o[k]])));

/** The observation in force for (entity, field) at the cutoffs, or null. A null value is an explicit withdrawal. */
export function asKnown(observations, { entity, field, as_of, known_by }) {
  const a = utcMs(as_of), k = utcMs(known_by);
  if (a === null || k === null) throw new TypeError("cutoffs must be UTC timestamps");
  const c = observations.filter((o) => o.entity === entity && o.field === field && utcMs(o.as_of) <= a && utcMs(o.known_at) <= k);
  c.sort((x, y) => utcMs(y.as_of) - utcMs(x.as_of) || y.revision - x.revision || compare(x.id, y.id));
  const top = c.filter((o) => o.as_of === c[0].as_of && o.revision === c[0].revision);
  if (new Set(top.map((o) => digest([o.value, o.unit]))).size > 1) return { conflict: top.map((o) => o.id) };
  return c[0] ?? null;
}

const NAME = /^[A-Za-z0-9][A-Za-z0-9._:@/-]*$/;
/** An unreadable date would silently drop a member, so it stops everything. */
export function cohortProblems(cohort) {
  if (!Array.isArray(cohort?.members)) return ["cohort_invalid"];
  return cohort.members.flatMap((m, i) => {
    const from = utcMs(m?.eligible_from), to = m?.delisted_at === null ? Infinity : utcMs(m?.delisted_at);
    if (utcMs(m?.listing_known_at) === null || (m.delisted_at === null ? m.delisting_known_at !== null : utcMs(m.delisting_known_at) === null)) return [`cohort_known_at_invalid:${m?.entity ?? i}`];
    return !NAME.test(m?.entity ?? "") ? [`cohort_member_invalid:${i}`] : from === null || to === null || to <= from ? [`cohort_interval_invalid:${m.entity}`] : [];
  });
}
/** What a manifest declares about one field. Values are exact numbers unless it says `type: "text"`. */
export const fieldRuleProblems = (fields) => Object.entries(fields ?? {}).flatMap(([k, f]) => (!NAME.test(k) || !f?.unit || (f.type !== undefined && !["number", "text"].includes(f.type)) || (f.max_age_s !== undefined && !(Number.isSafeInteger(f.max_age_s) && f.max_age_s >= 0)) ? [`field_rule_invalid:${k}`] : []));

/**
 * Members listed at `as_of` as far as was known at `known_by`: later delistings,
 * and delistings recorded later, do not remove a member from the past.
 */
export function eligibleAt(cohort, as_of, known_by = as_of) {
  const t = utcMs(as_of), k = utcMs(known_by), bad = cohortProblems(cohort);
  if (t === null || k === null || bad.length) throw new TypeError(`cohort: ${bad.join(", ") || "time"}`);
  return [...new Set(cohort.members.filter((m) => utcMs(m.eligible_from) <= t && utcMs(m.listing_known_at) <= k && !(m.delisted_at !== null && utcMs(m.delisted_at) <= t && utcMs(m.delisting_known_at) <= k)).map((m) => m.entity))].sort(compare);
}

/**
 * Rebuilds the inputs of every eligible entity. `fields` maps a field name to
 * { unit, max_age_s }. Nothing is filled in: a missing, stale, conflicting,
 * withdrawn or wrong-unit value becomes a named gap.
 */
export function reconstruct({ observations, cohort, fields, as_of, known_by }) {
  const invalid = observations.flatMap((o) => observationProblems(o).map((p) => `${o?.id ?? "?"}:${p}`));
  if (new Set(observations.map((o) => o?.id)).size !== observations.length) invalid.push("duplicate_observation_id");
  invalid.push(...cohortProblems(cohort), ...fieldRuleProblems(fields));
  if (invalid.length) return { ok: false, problems: invalid.sort(compare), entities: null };
  const entities = {};
  for (const entity of eligibleAt(cohort, as_of, known_by)) {
    const inputs = {}, provenance = {}, gaps = {};
    for (const [field, rule] of Object.entries(fields)) {
      const o = asKnown(observations, { entity, field, as_of, known_by });
      if (o === null) gaps[field] = "missing";
      else if (o.conflict) gaps[field] = "conflicting";
      else if (o.value === null) gaps[field] = "withdrawn";
      else if (o.unit !== rule.unit) gaps[field] = "wrong_unit";
      else if (rule.type === "text" ? typeof o.value !== "string" : !isExact(o.value)) gaps[field] = "unusable";
      else if (rule.max_age_s !== undefined && utcMs(as_of) - utcMs(o.as_of) > rule.max_age_s * 1000) gaps[field] = "stale";
      else { inputs[field] = o.value; provenance[field] = { observation: o.id, digest: observationDigest(o), as_of: o.as_of, known_at: o.known_at }; }
    }
    entities[entity] = { inputs, provenance, gaps };
  }
  return { ok: true, problems: [], entities };
}
