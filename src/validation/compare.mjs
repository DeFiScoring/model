// Comparison of a model's output with an independent reference. Grades, money
// and published scores must be equal. Other numbers may use a tolerance, but
// only one declared in the manifest before the comparison.
import { compare as order } from "./kernel/canonical.mjs";
import { q, isExact, fromDouble, maxQ } from "./kernel/rational.mjs";

export const EXACT_KINDS = Object.freeze(["grade", "money", "score", "state", "count"]);

/** Every replay compares these three, each with its one permitted rule. */
const REQUIRED = Object.freeze({ score: "score", grade: "grade", state: "state" });

export function metricRuleProblems(metrics) {
  const p = [];
  for (const [name, kind] of Object.entries(REQUIRED)) if (metrics?.[name]?.kind !== kind) p.push(`required_metric:${name}`);
  for (const [name, r] of Object.entries(metrics ?? {})) {
    if (![...EXACT_KINDS, "ratio"].includes(r?.kind)) { p.push(`kind:${name}`); continue; }
    if (EXACT_KINDS.includes(r.kind) && ("abs" in r || "rel" in r)) p.push(`tolerance_on_exact_metric:${name}`);
    // Only a dimensionless number may have a tolerance, and the rule has to say that it is one.
    if (r.kind === "ratio" && !["ratio", "percent"].includes(r.unit)) p.push(`tolerance_needs_dimensionless_unit:${name}`);
    if (r.kind === "ratio" && !(isExact(r.abs) && isExact(r.rel) && q(r.abs).gte(0) && q(r.rel).gte(0))) p.push(`tolerance_undeclared:${name}`);
    // A tolerance as wide as the whole scale accepts every result. It usually means an amount was declared as a ratio.
    else if (r.kind === "ratio" && (q(r.rel).gte(1) || q(r.abs).gte(r.unit === "percent" ? 100 : 1))) p.push(`tolerance_accepts_anything:${name}`);
  }
  if (!Object.keys(metrics ?? {}).length) p.push("no_metrics");
  return p;
}
const num = (v) => (typeof v === "number" ? fromDouble(v) : q(v));

/** Null when equal under the rule, else a counterexample. */
export function compareMetric(rule, actual, expected) {
  if (expected === undefined) return { why: "reference_missing" };
  if (actual === undefined) return { why: "actual_missing", expected };
  if (actual === null || expected === null) return actual === expected ? null : { why: "one_side_withheld", actual, expected };
  if (["grade", "state"].includes(rule.kind)) return actual === expected ? null : { why: "not_equal", actual, expected };
  let a, e;
  try { a = num(actual); e = num(expected); } catch { return { why: "not_a_number", actual: String(actual), expected: String(expected) }; }
  if (rule.kind !== "ratio") return a.eq(e) ? null : { why: "not_equal", actual: String(actual), expected: String(expected), difference: a.sub(e).toString() };
  const d = a.sub(e).abs(), limit = maxQ([q(rule.abs), q(rule.rel).mul(e.abs())]);
  return d.lte(limit) ? null : { why: "outside_tolerance", actual: String(actual), expected: String(expected), difference: d.toString(), limit: limit.toString() };
}

const own = (o, k) => (o && Object.hasOwn(o, k) ? o[k] : undefined);
/** results and references: { entity: { metric: value } }. Entities on one side only are mismatches. */
export function compareAll(metrics, results, references) {
  const mismatches = []; let compared = 0;
  for (const entity of [...new Set([...Object.keys(results), ...Object.keys(references)])].sort(order)) {
    if (!Object.hasOwn(results, entity) || !Object.hasOwn(references, entity)) { mismatches.push({ entity, metric: null, why: Object.hasOwn(results, entity) ? "not_in_reference" : "not_in_results" }); continue; }
    for (const [metric, rule] of Object.entries(metrics)) { compared++; const m = compareMetric(rule, own(results[entity], metric), own(references[entity], metric)); if (m) mismatches.push({ entity, metric, ...m }); }
  }
  return { compared, mismatches };
}
