// A deterministic scoring model written as data: step tables, weights,
// adjustments and bands. Because comparisons and constants are data, a mutant
// is just another document, and the same exact arithmetic runs them all.
import { Q, q, isExact, sum } from "./kernel/rational.mjs";

const OPS = { lt: (a, b) => a.lt(b), lte: (a, b) => a.lte(b), gt: (a, b) => a.gt(b), gte: (a, b) => a.gte(b) };

/** Every input field a model reads. */
export const modelFields = (m) => [...m.pillars, ...(m.adjustments ?? [])].map((x) => x.field);
/** Steps are tried in order, so each must be able to match something the earlier ones did not. */
const reachable = (steps) => steps.every((s, i) => { if (!i) return true; const p = steps[i - 1], low = s.op.startsWith("l"); if (low !== p.op.startsWith("l")) return false; const c = q(s.at).cmp(p.at) * (low ? 1 : -1); return c > 0 || (c === 0 && p.op.length === 2 && s.op.length === 3); });

export function modelProblems(m) {
  const p = [];
  if (!/^[a-z0-9-]+@[0-9A-Za-z.-]+$/.test(m?.id ?? "")) return ["id"];
  const known = (o, keys, at) => { for (const k of Object.keys(o ?? {})) if (!keys.includes(k)) p.push(`unknown_key:${at}.${k}`); }, named = (o) => typeof o?.id === "string" && o.id && typeof o.field === "string" && o.field;
  known(m, ["id", "scale", "rounding", "pillars", "adjustments", "bands"], "model");
  if (!["half_up", "down"].includes(m.rounding)) p.push("rounding");
  if (!isExact(m.scale?.min) || !isExact(m.scale?.max) || !q(m.scale.min).lt(m.scale.max)) p.push("scale");
  if (!m.pillars?.length) return [...p, "pillars"];
  if (m.pillars.some((x) => !named(x) || !Array.isArray(x.steps))) return [...p, "pillar_invalid"];
  if (m.pillars.some((x) => !isExact(x.weight) || q(x.weight).lte(0) || q(x.weight).gt(1))) p.push("weight_out_of_range"); else if (!sum(m.pillars.map((x) => q(x.weight))).eq(1)) p.push("weights_do_not_sum_to_one");
  if (new Set([...m.pillars, ...(m.adjustments ?? [])].map((x) => x.id)).size !== m.pillars.length + (m.adjustments ?? []).length) p.push("duplicate_id");
  const pillar = (v) => isExact(v) && q(v).gte(0) && q(v).lte(100);
  for (const x of m.pillars) {
    known(x, ["id", "field", "weight", "steps", "otherwise", "on_gap"], x.id);
    for (const s of x.steps) if (!Object.hasOwn(OPS, s.op) || !isExact(s.at) || !pillar(s.value)) p.push(`step:${x.id}`);
    for (const s of x.steps) known(s, ["op", "at", "value"], `${x.id}.steps`);
    if (!p.includes(`step:${x.id}`) && !reachable(x.steps)) p.push(`step_unreachable:${x.id}`);
    if (!pillar(x.otherwise)) p.push(`otherwise:${x.id}`);
    if (!["neutral", "withhold"].includes(x.on_gap?.action) || (x.on_gap.action === "neutral" && !pillar(x.on_gap.value))) p.push(`on_gap:${x.id}`);
  }
  // An adjustment says what a missing input means: skip it and report that, or withhold the score.
  for (const a of m.adjustments ?? []) { known(a, ["id", "field", "op", "at", "delta", "on_gap"], a.id); if (!named(a) || !Object.hasOwn(OPS, a.op) || !isExact(a.at) || !isExact(a.delta) || !["skip", "withhold"].includes(a.on_gap)) p.push(`adjustment:${a.id}`); }
  for (const b of m.bands ?? []) known(b, ["key", "floor"], "bands");
  const f = (m.bands ?? []).map((b) => b.floor);
  if (!f.length || f.some((v) => !isExact(v)) || f.some((v, i) => i && !q(f[i - 1]).gt(v)) || !isExact(m.scale?.min) || !isExact(m.scale?.max) || q(f[0]).gt(m.scale.max) || !q(f.at(-1)).eq(m.scale.min) || new Set(m.bands.map((b) => b.key)).size !== f.length || m.bands.some((b) => typeof b.key !== "string" || !b.key)) p.push("bands");
  return p;
}

/**
 * entity: { inputs, gaps } from reconstruct(). Returns a result whose numbers
 * are exact strings, with the inputs each part used.
 */
export function evaluate(m, { inputs, gaps = {} }) {
  const parts = [], withheld = [];
  for (const x of m.pillars) {
    const v = inputs[x.field];
    if (v === undefined || !isExact(v)) {
      const reason = `${x.field}:${gaps[x.field] ?? (v === undefined ? "missing" : "not_exact")}`;
      if (x.on_gap.action === "withhold") withheld.push(reason);
      parts.push({ id: x.id, observed: false, value: x.on_gap.action === "neutral" ? q(x.on_gap.value) : null, reason });
      continue;
    }
    const hit = x.steps.find((s) => OPS[s.op](q(v), q(s.at)));
    parts.push({ id: x.id, observed: true, value: q(hit ? hit.value : x.otherwise), reason: null });
  }
  if (!parts.some((x) => x.observed)) withheld.push("no_observed_input");
  const unchecked = [];
  for (const a of m.adjustments ?? []) if (!isExact(inputs[a.field])) { const why = `${a.id}:${gaps[a.field] ?? (inputs[a.field] === undefined ? "missing" : "not_exact")}`; (a.on_gap === "withhold" ? withheld : unchecked).push(why); }
  const pillars = Object.fromEntries(parts.map((x) => [x.id, { observed: x.observed, value: x.value?.toString() ?? null, reason: x.reason }]));
  const coverage = sum(m.pillars.map((x, i) => (parts[i].observed ? q(x.weight) : q(0)))).toString();
  if (withheld.length) return { model: m.id, state: "withheld", score: null, grade: null, coverage, reasons: withheld, pillars, adjustments: [], unchecked };
  const h = sum(m.pillars.map((x, i) => q(x.weight).mul(parts[i].value))).div(100);
  const span = q(m.scale.max).sub(m.scale.min);
  let s = new Q(q(m.scale.min).add(h.mul(span)).round(m.rounding));
  const applied = [];
  for (const a of m.adjustments ?? []) { const v = inputs[a.field]; if (v !== undefined && isExact(v) && OPS[a.op](q(v), q(a.at))) { s = s.add(a.delta); applied.push(a.id); } }
  if (s.lt(m.scale.min)) s = q(m.scale.min); if (s.gt(m.scale.max)) s = q(m.scale.max);
  return { model: m.id, state: "rated", score: s.toString(), grade: m.bands.find((b) => s.gte(b.floor)).key, coverage, reasons: [], pillars, adjustments: applied, unchecked };
}
