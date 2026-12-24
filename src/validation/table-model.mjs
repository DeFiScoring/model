// A deterministic scoring model written as data: step tables, weights,
// adjustments and bands. Because comparisons and constants are data, a mutant
// is just another document, and the same exact arithmetic runs them all.
import { Q, q, isExact, sum } from "./kernel/rational.mjs";

const OPS = { lt: (a, b) => a.lt(b), lte: (a, b) => a.lte(b), gt: (a, b) => a.gt(b), gte: (a, b) => a.gte(b) };

export function modelProblems(m) {
  const p = [];
  if (!/^[a-z0-9-]+@[0-9A-Za-z.-]+$/.test(m?.id ?? "")) return ["id"];
  if (!isExact(m.scale?.min) || !isExact(m.scale?.max) || !q(m.scale.min).lt(m.scale.max)) p.push("scale");
  if (!m.pillars?.length) return [...p, "pillars"];
  if (!sum(m.pillars.map((x) => q(x.weight))).eq(1)) p.push("weights_do_not_sum_to_one");
  for (const x of m.pillars) {
    for (const s of x.steps) if (!OPS[s.op] || !isExact(s.at) || !isExact(s.value)) p.push(`step:${x.id}`);
    if (!isExact(x.otherwise)) p.push(`otherwise:${x.id}`);
    if (!["neutral", "withhold"].includes(x.on_gap?.action) || (x.on_gap.action === "neutral" && !isExact(x.on_gap.value))) p.push(`on_gap:${x.id}`);
  }
  for (const a of m.adjustments ?? []) if (!OPS[a.op] || !isExact(a.at) || !isExact(a.delta)) p.push(`adjustment:${a.id}`);
  const f = (m.bands ?? []).map((b) => b.floor);
  if (!f.length || f.some((v) => !isExact(v)) || f.some((v, i) => i && !q(f[i - 1]).gt(v)) || !q(f.at(-1)).eq(m.scale.min)) p.push("bands");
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
  const pillars = Object.fromEntries(parts.map((x) => [x.id, { observed: x.observed, value: x.value?.toString() ?? null, reason: x.reason }]));
  const coverage = sum(m.pillars.map((x, i) => (parts[i].observed ? q(x.weight) : q(0)))).toString();
  if (withheld.length) return { model: m.id, state: "withheld", score: null, grade: null, coverage, reasons: withheld, pillars, adjustments: [] };
  const h = sum(m.pillars.map((x, i) => q(x.weight).mul(parts[i].value))).div(100);
  const span = q(m.scale.max).sub(m.scale.min);
  let s = new Q(q(m.scale.min).add(h.mul(span)).round(m.rounding ?? "half_up"));
  const applied = [];
  for (const a of m.adjustments ?? []) { const v = inputs[a.field]; if (v !== undefined && isExact(v) && OPS[a.op](q(v), q(a.at))) { s = s.add(a.delta); applied.push(a.id); } }
  if (s.lt(m.scale.min)) s = q(m.scale.min); if (s.gt(m.scale.max)) s = q(m.scale.max);
  return { model: m.id, state: "rated", score: s.toString(), grade: m.bands.find((b) => s.gte(b.floor)).key, coverage, reasons: [], pillars, adjustments: applied };
}
