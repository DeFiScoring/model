// Walk-forward evaluation with a label embargo. A fold may train on a row only
// when its label was already known before the test window opened, less the
// embargo; features must have been known when the prediction was made.
import { compare as order, seal, utcMs } from "./kernel/canonical.mjs";
import { Q, q, sum } from "./kernel/rational.mjs";

/** rows: [{ entity, as_of, features_known_at, label_known_at, label: 0|1|null, window? }] */
export function rowProblems(rows) {
  const p = [], seen = new Set();
  for (const r of rows) {
    const id = `${r?.entity}@${r?.as_of}`, a = utcMs(r?.as_of), f = utcMs(r?.features_known_at), l = utcMs(r?.label_known_at);
    if (seen.has(id)) p.push(`duplicate_row:${id}`); seen.add(id);
    if (a === null || f === null) { p.push(`time_invalid:${id}`); continue; }
    if (f > a) p.push(`future_feature:${id}`);
    if (r.label !== null && ![0, 1].includes(r.label)) p.push(`label_invalid:${id}`);
    if (r.label !== null && (l === null || l <= a)) p.push(`label_time_invalid:${id}`);
  }
  return p.sort(order);
}

/** Entities that were eligible at a row date but have no row: dropping delisted names flatters a model. */
export function survivorshipGaps(rows, cohort) {
  const out = [];
  for (const d of [...new Set(rows.map((r) => r.as_of))].sort(order)) {
    const have = new Set(rows.filter((r) => r.as_of === d).map((r) => r.entity)), t = utcMs(d);
    for (const m of cohort.members) if (utcMs(m.eligible_from) <= t && (m.delisted_at === null || utcMs(m.delisted_at) > t) && !have.has(m.entity)) out.push(`${m.entity}@${d}`);
  }
  return out;
}

export function folds(rows, { test_starts, test_length_s, embargo_s, min_train = 1 }) {
  if (!Number.isSafeInteger(embargo_s) || embargo_s < 0 || !(test_length_s > 0) || !test_starts?.length) throw new TypeError("declare test_starts, test_length_s and embargo_s");
  const starts = test_starts.map(utcMs);
  if (starts.some((s, i) => s === null || (i && s < starts[i - 1] + test_length_s * 1000))) throw new TypeError("test windows must be valid, ordered and disjoint");
  return starts.map((s, i) => {
    const train = rows.filter((r) => utcMs(r.as_of) < s && r.label !== null && utcMs(r.label_known_at) + embargo_s * 1000 <= s);
    const embargoed = rows.filter((r) => utcMs(r.as_of) < s && r.label !== null && utcMs(r.label_known_at) + embargo_s * 1000 > s).length;
    const test = rows.filter((r) => utcMs(r.as_of) >= s && utcMs(r.as_of) < s + test_length_s * 1000);
    return { start: test_starts[i], train, test, embargoed, usable: train.length >= min_train && test.some((r) => r.label !== null) };
  });
}

export const brier = (pairs) => sum(pairs.map(([p, y]) => q(p).sub(y).mul(q(p).sub(y)))).div(pairs.length);
/** Probability that a random event outranks a random non-event; ties count half. Null when a class is absent. */
export function auc(pairs) {
  const pos = pairs.filter((x) => x[1] === 1), neg = pairs.filter((x) => x[1] === 0);
  if (!pos.length || !neg.length) return null;
  let s = 0n;
  for (const [a] of pos) for (const [b] of neg) { const c = q(a).cmp(b); s += c > 0 ? 2n : c === 0 ? 1n : 0n; }
  return new Q(s, 2n * BigInt(pos.length) * BigInt(neg.length));
}

/**
 * predictors: { name: (trainRows, testRow) => probability string }. Always
 * scored beside `naive`, the training event rate. Quiet and stress windows are
 * reported apart. Too few events, or a missing class, gives no number.
 */
export function walkForward({ rows, cohort, plan, predictors, min_events }) {
  const problems = [...rowProblems(rows), ...survivorshipGaps(rows, cohort).map((x) => `survivorship:${x}`)];
  if (!Number.isSafeInteger(min_events) || min_events < 1) problems.push("min_events_undeclared");
  if (!Object.hasOwn(predictors, "incumbent")) problems.push("incumbent_baseline_missing");
  if (problems.length) return seal({ schema: "dsi.walk-forward/1", status: "blocked", problems, folds: [], windows: {} });
  const F = folds(rows, plan), all = { naive: (train) => sum(train.map((r) => q(r.label))).div(train.length).toString(), ...predictors }, scored = [];
  for (const f of F) if (f.usable) for (const r of f.test) if (r.label !== null) scored.push({ window: r.window ?? "unlabelled", label: r.label, p: Object.fromEntries(Object.entries(all).map(([k, fn]) => [k, fn(f.train, structuredClone({ ...r, label: null }))])) });
  const report = (xs) => {
    const events = xs.filter((x) => x.label === 1).length, base = { rows: xs.length, events, non_events: xs.length - events };
    if (events < min_events || base.non_events < min_events) return { ...base, status: "insufficient_events", metrics: null };
    return { ...base, status: "measured", metrics: Object.fromEntries(Object.keys(all).sort(order).map((k) => { const ps = xs.map((x) => [x.p[k], x.label]); return [k, { brier: brier(ps).toFixed(6), auc: auc(ps).toFixed(6) }]; })) };
  };
  const names = [...new Set(scored.map((x) => x.window))].sort(order);
  return seal({
    schema: "dsi.walk-forward/1", status: scored.length ? "completed" : "no_usable_fold", problems: [], embargo_s: plan.embargo_s,
    folds: F.map((f) => ({ start: f.start, train: f.train.length, test: f.test.length, embargoed: f.embargoed, unlabelled: f.test.filter((r) => r.label === null).length, usable: f.usable })),
    overall: report(scored), windows: Object.fromEntries(names.map((w) => [w, report(scored.filter((x) => x.window === w))])),
  });
}
