// Boundary, perturbation, mutation and version-stability tests.
import { compare as order, digest, isDigest, seal } from "./kernel/canonical.mjs";
import { Q, q, isExact } from "./kernel/rational.mjs";
import { modelFields } from "./table-model.mjs";

/** Values just below, at and just above every step and adjustment threshold of one field. */
export function boundaryValues(model, field, unit) {
  const at = new Set(), add = (t) => { for (const d of [-1, 0, 1]) { const v = q(t).add(q(unit).mul(d)); if (v.gte(0)) at.add(v.toString()); } };
  for (const p of model.pillars) if (p.field === field) p.steps.forEach((s) => add(s.at));
  for (const a of model.adjustments ?? []) if (a.field === field) add(a.at);
  return [...at].sort((a, b) => q(a).cmp(b));
}
/** Entities that move one field at a time over its boundaries, plus one gap per field, from a declared base. */
export function boundaryCases(model, base, units) {
  const out = [{ id: "base", inputs: base, gaps: {} }];
  for (const f of Object.keys(units).sort(order)) {
    for (const v of boundaryValues(model, f, units[f])) out.push({ id: `${f}=${v}`, inputs: { ...base, [f]: v }, gaps: {} });
    const { [f]: _drop, ...rest } = base; out.push({ id: `${f}=gap`, inputs: rest, gaps: { [f]: "missing" } });
  }
  return out;
}
/** Boundary cases, and the product of coarse levels, so that adjustments meet score caps and band edges. */
export function gridCases(levels) {
  let rows = [{}];
  for (const f of Object.keys(levels).sort(order)) rows = rows.flatMap((r) => levels[f].map((v) => ({ ...r, [f]: v })));
  return rows.map((inputs, i) => ({ id: `grid-${i}`, inputs, gaps: {} }));
}

const unitsFor = (model, units) => { for (const f of modelFields(model)) if (!isExact(units?.[f]) || q(units[f]).lte(0)) throw new TypeError(`unit:${f}`); };
/** Which model a report is about. */
export const subjectOf = (model) => ({ model: model.id, params_digest: digest(model) });

/** One-constant and one-comparison changes to a table model. `units` gives the smallest step of every field. */
export function mutants(model, units) {
  unitsFor(model, units);
  const out = [], put = (id, change) => { const m = structuredClone(model); change(m); if (digest(m) !== digest(model)) out.push({ id, model: m }); };
  const FLIP = { lt: "lte", lte: "lt", gt: "gte", gte: "gt" }, up = (v, d) => q(v).add(d).toString();
  model.pillars.forEach((p, i) => {
    p.steps.forEach((s, j) => {
      put(`${p.id}.steps[${j}].op`, (m) => { m.pillars[i].steps[j].op = FLIP[s.op]; });
      put(`${p.id}.steps[${j}].value+5`, (m) => { m.pillars[i].steps[j].value = up(s.value, 5); });
      for (const d of [-1, 1]) put(`${p.id}.steps[${j}].at${d > 0 ? "+" : "-"}unit`, (m) => { m.pillars[i].steps[j].at = up(s.at, q(units[p.field]).mul(d)); });
      put(`${p.id}.steps[${j}].removed`, (m) => { m.pillars[i].steps.splice(j, 1); });
    });
    put(`${p.id}.otherwise-5`, (m) => { m.pillars[i].otherwise = up(p.otherwise, -5); });
    if (p.on_gap.action === "neutral") put(`${p.id}.gap_value`, (m) => { m.pillars[i].on_gap.value = "0"; });
    else put(`${p.id}.gap_becomes_neutral`, (m) => { m.pillars[i].on_gap = { action: "neutral", value: "50" }; });
    const k = (i + 1) % model.pillars.length;
    if (k !== i) put(`${p.id}.weight+0.05`, (m) => { m.pillars[i].weight = up(p.weight, "0.05"); m.pillars[k].weight = up(m.pillars[k].weight, "-0.05"); });
  });
  (model.adjustments ?? []).forEach((a, i) => {
    put(`${a.id}.op`, (m) => { m.adjustments[i].op = FLIP[a.op]; });
    put(`${a.id}.sign`, (m) => { m.adjustments[i].delta = q(a.delta).neg().toString(); });
    for (const d of [-1, 1]) put(`${a.id}.at${d > 0 ? "+" : "-"}unit`, (m) => { m.adjustments[i].at = up(a.at, q(units[a.field]).mul(d)); });
    put(`${a.id}.on_gap`, (m) => { m.adjustments[i].on_gap = a.on_gap === "skip" ? "withhold" : "skip"; });
    put(`${a.id}.removed`, (m) => { m.adjustments.splice(i, 1); });
  });
  model.bands.slice(0, -1).forEach((b, i) => { for (const d of [-1, 1]) put(`band.${b.key}${d > 0 ? "+" : ""}${d}`, (m) => { m.bands[i].floor = up(b.floor, d); }); });
  put("scale.max", (m) => { m.scale.max = up(model.scale.max, -50); });
  put("rounding", (m) => { m.rounding = model.rounding === "down" ? "half_up" : "down"; });
  return out;
}
/** Which mutants the cases tell apart from the original. `equivalent` lists ids with a written reason. */
export function mutationReport(model, evaluate, cases, { units, equivalent = {} }) {
  const sig = (m) => digest(cases.map((c) => { const r = evaluate(m, c); return [r.state, r.score, r.grade]; }));
  const base = sig(model), all = mutants(model, units), survived = all.filter((m) => sig(m.model) === base).map((m) => m.id);
  const unexplained = survived.filter((id) => !equivalent[id]), stale = Object.keys(equivalent).filter((id) => !survived.includes(id));
  return seal({ schema: "dsi.mutation-report/1", subject: subjectOf(model), cases: cases.length, mutants: all.length, killed: all.length - survived.length, survived, unexplained, stale_exemptions: stale, ok: cases.length > 0 && all.length > 0 && !unexplained.length && !stale.length });
}

/** Effect of one-unit moves, coarser precision and lost fields on each case. */
export function sensitivity(model, evaluate, cases, { units, directions = {} }) {
  unitsFor(model, units);
  for (const [f, d] of Object.entries(directions)) if (!Object.hasOwn(units, f) || !["increasing", "decreasing"].includes(d)) throw new TypeError(`direction:${f}`);
  const flips = [], monotonicity = []; let largest = { delta: "0" }, trials = 0;
  const score = (r) => (r.score === null ? null : q(r.score));
  for (const c of cases) {
    const base = evaluate(model, c), b = score(base);
    const look = (kind, field, inputs, gaps = {}) => {
      trials++;
      const r = evaluate(model, { inputs, gaps }), s = score(r);
      if (r.state !== base.state || r.grade !== base.grade) flips.push({ case: c.id, kind, field, from: base.grade ?? base.state, to: r.grade ?? r.state });
      if (b && s) { const d = s.sub(b); if (d.abs().gt(q(largest.delta).abs())) largest = { case: c.id, kind, field, delta: d.toString() }; return d; }
      return null;
    };
    for (const [f, u] of Object.entries(units)) {
      const v = c.inputs[f]; if (v === undefined || !isExact(v)) continue;
      for (const s of [-1, 1]) {
        const n = q(v).add(q(u).mul(s)); if (n.lt(0)) continue;
        const d = look(s > 0 ? "unit_up" : "unit_down", f, { ...c.inputs, [f]: n.toString() });
        if (d && directions[f] && d.mul(s).mul(directions[f] === "increasing" ? 1 : -1).lt(0)) monotonicity.push({ case: c.id, field: f, step: s, delta: d.toString() });
      }
      const coarse = q(u).mul(10); look("coarser_precision", f, { ...c.inputs, [f]: new Q(q(v).div(coarse).round()).mul(coarse).toString() });
      const { [f]: _drop, ...rest } = c.inputs; look("field_lost", f, rest, { [f]: "missing" });
    }
  }
  return seal({ schema: "dsi.sensitivity-report/1", subject: subjectOf(model), cases: cases.length, trials, fields: Object.keys(units).sort(order), directions, grade_flips: flips, largest_change: largest, monotonicity_violations: monotonicity });
}

const SHARE = (v) => isExact(v) && q(v).gte(0) && q(v).lte(1), subjectOk = (s) => typeof s?.model === "string" && isDigest(s.params_digest);
/** Same entities under two versions, named by subjectOf(). Limits are declared beforehand; there is no notion of promotion here. */
export function versionStability(a, b, limits, { from, to } = {}) {
  const problems = [], need = ["max_grade_changes_share", "max_abs_score_change", "max_state_changes_share", "min_entities"];
  for (const k of need) if (limits?.[k] === undefined) problems.push(`limit_undeclared:${k}`);
  if (!problems.length && !(SHARE(limits.max_grade_changes_share) && SHARE(limits.max_state_changes_share) && isExact(limits.max_abs_score_change) && q(limits.max_abs_score_change).gte(0) && Number.isSafeInteger(limits.min_entities) && limits.min_entities >= 1)) problems.push("limit_invalid");
  if (!subjectOk(from) || !subjectOk(to)) problems.push("versions_not_named"); else if (from.model === to.model || from.params_digest === to.params_digest) problems.push("same_version");
  const ea = Object.keys(a).sort(order), eb = Object.keys(b).sort(order);
  if (digest(ea) !== digest(eb)) problems.push("different_populations");
  // Each side must really come from the version it is named after.
  if (subjectOk(from) && subjectOk(to) && (ea.some((e) => a[e]?.model !== from.model) || eb.some((e) => b[e]?.model !== to.model))) problems.push("results_from_other_version");
  if (problems.length) return seal({ schema: "dsi.version-stability/1", status: "blocked", problems });
  const migration = {}; let grade = 0, state = 0, max = q(0), who = null;
  for (const e of ea) {
    const x = a[e].grade ?? a[e].state, y = b[e].grade ?? b[e].state; migration[`${x}>${y}`] = (migration[`${x}>${y}`] ?? 0) + 1;
    if (a[e].state !== b[e].state) state++; else if (a[e].grade !== b[e].grade) grade++;
    if (a[e].score !== null && b[e].score !== null) { const d = q(b[e].score).sub(a[e].score).abs(); if (d.gt(max)) { max = d; who = e; } }
  }
  const n = ea.length, exceeded = [];
  if (n && new Q(BigInt(grade), BigInt(n)).gt(limits.max_grade_changes_share)) exceeded.push("grade_changes");
  if (n && new Q(BigInt(state), BigInt(n)).gt(limits.max_state_changes_share)) exceeded.push("state_changes");
  if (max.gt(limits.max_abs_score_change)) exceeded.push("score_change");
  const rated = ea.filter((e) => a[e].score !== null && b[e].score !== null).length, status = rated < limits.min_entities ? "insufficient_population" : exceeded.length ? "outside_limits" : "within_limits";
  return seal({ schema: "dsi.version-stability/1", status, problems: [], from, to, entities: n, rated_in_both: rated, grade_changes: grade, state_changes: state, max_abs_score_change: max.toString(), max_change_entity: who, migration, exceeded, limits });
}
