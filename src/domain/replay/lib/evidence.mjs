// Evidence vocabulary shared by the domain modules, plus the two time axes
// every record carries:
//   effective_at  when the fact was true in the world
//   known_at      when the evidence became available to a reader
// An as-of query filters on known_at first. That is what stops a later
// correction from leaking into an earlier answer.

export const EVIDENCE_CLASSES = Object.freeze([
  "observation",               // recorded from a named source
  "deterministic_calculation", // reproducible from inputs with no estimation
  "statistical_estimate",      // depends on a sample; carries uncertainty
  "hypothesis",                // proposed, not tested
  "expert_judgment",           // attributed opinion
]);
/** Mapping to the vocabulary in issue #19 (observed, derived, judgment, hypothesis). */
export const DOSSIER_CLASS = Object.freeze({
  observation: "observed", deterministic_calculation: "derived", statistical_estimate: "derived",
  hypothesis: "hypothesis", expert_judgment: "judgment",
});

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z$/;
/** Milliseconds for a strict UTC timestamp. Throws on anything else, including impossible dates. */
export function instant(s, field = "time") {
  const t = typeof s === "string" && ISO.test(s) ? Date.parse(s) : NaN;
  if (!Number.isFinite(t) || new Date(t).toISOString().slice(0, 19) !== s.slice(0, 19)) throw new TypeError(`invalid_instant:${field}`);
  return t;
}
export const isInstant = (s) => { try { instant(s); return true; } catch { return false; } };
export const knownAt = (record, asOf) => instant(record.known_at, "known_at") <= instant(asOf, "as_of");

/**
 * Count independent sources. Two sources with the same upstream_group are one.
 * A source without a declared upstream is counted as unknown, never as
 * independent.
 */
export function independence(sources) {
  const groups = new Set(), unknown = new Set();
  for (const s of sources) (s.upstream_group ? groups.add(s.upstream_group) : unknown.add(s.id));
  return { independent_groups: groups.size, groups: [...groups].sort(), unknown_upstream: [...unknown].sort() };
}
