// Walk-forward evaluation with a label embargo. A fold may train on a row only
// when its label was already known before the test window opened, less the
// embargo; features must have been known when the prediction was made.
import { compare as order, digest, seal, utcMs } from "./kernel/canonical.mjs";
import { Q, q, isExact, sum } from "./kernel/rational.mjs";
import { cohortProblems, eligibleAt } from "./point-in-time.mjs";

/**
 * rows: [{ entity, as_of, features_known_at, label_known_at, label: 0|1|null, features, window? }]
 * evaluated_at is when the study is run. label_known_at is when a label is due:
 * a label that is due but absent is an error, since the missing ones may not be random.
 * No label may be due later than label_horizon_s after its row, so an absent one
 * cannot be postponed.
 */
export function rowProblems(rows, evaluated_at, label_horizon_s) {
  const p = [], seen = new Set(), now = utcMs(evaluated_at);
  if (now === null) p.push("evaluated_at_undeclared");
  if (!(Number.isSafeInteger(label_horizon_s) && label_horizon_s > 0)) p.push("label_horizon_undeclared");
  for (const r of rows) {
    const id = `${r?.entity}@${r?.as_of}`, a = utcMs(r?.as_of), f = utcMs(r?.features_known_at), l = utcMs(r?.label_known_at);
    if (seen.has(id)) p.push(`duplicate_row:${id}`); seen.add(id);
    if (a === null || f === null) { p.push(`time_invalid:${id}`); continue; }
    if (f > a) p.push(`future_feature:${id}`);
    if (r.label !== null && ![0, 1].includes(r.label)) p.push(`label_invalid:${id}`);
    if (l === null || l <= a) p.push(`label_time_invalid:${id}`);
    else if (l > a + label_horizon_s * 1000) p.push(`label_after_horizon:${id}`);
    else if (r.label === null && l <= now) p.push(`label_overdue:${id}`);
    else if (r.label !== null && l > now) p.push(`label_from_the_future:${id}`);
    if (r.features === null || typeof r.features !== "object") p.push(`features_missing:${id}`);
  }
  return p.sort(order);
}

/**
 * Compares the rows with the declared observation dates and the cohort.
 * Dropping delisted names or whole dates flatters a model, and a row for an
 * entity that was not listed then is a different population.
 */
export function survivorshipGaps(rows, cohort, dates) {
  const bad = cohortProblems(cohort), out = [];
  if (bad.length) return bad;
  if (!Array.isArray(dates) || !dates.length || dates.some((d) => utcMs(d) === null)) return ["dates_undeclared"];
  for (const d of [...new Set(rows.map((r) => r.as_of))].sort(order)) if (!dates.includes(d)) out.push(`undeclared_date:${d}`);
  for (const d of dates) {
    const have = new Set(rows.filter((r) => r.as_of === d).map((r) => r.entity)), want = eligibleAt(cohort, d);
    for (const e of want) if (!have.has(e)) out.push(`missing:${e}@${d}`);
    for (const e of [...have].sort(order)) if (!want.includes(e)) out.push(`not_in_cohort:${e}@${d}`);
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
/**
 * Probability that a random event outranks a random non-event of the same fold;
 * ties count half. Pairs are never formed across folds, because each fold has
 * its own fitted predictor. Null when no fold holds both classes.
 */
export function auc(pairs) {
  let s = 0n, n = 0n;
  for (const f of new Set(pairs.map((x) => x[2]))) {
    const mine = pairs.filter((x) => x[2] === f);
    for (const [a, y] of mine) if (y === 1) for (const [b, z] of mine) if (z === 0) { const c = q(a).cmp(b); n++; s += c > 0 ? 2n : c === 0 ? 1n : 0n; }
  }
  return n ? new Q(s, 2n * n) : null;
}

/**
 * predictors: { name: (trainRows, testRow) => probability string }. A test row
 * holds the entity, the date and the features declared in plan.features, and
 * nothing else: even the time a label becomes known can give the label away.
 * plan: { dates, features, evaluated_at, label_horizon_s, test_starts, test_length_s, embargo_s }.
 * subject names the candidate model, from subjectOf(). Always scored beside `naive`, the training event rate. Quiet and stress windows are
 * reported apart. Too few events, or a missing class, gives no number.
 */
export function walkForward({ rows, cohort, plan, predictors, min_events, subject = null }) {
  const problems = [...rowProblems(rows, plan?.evaluated_at, plan?.label_horizon_s), ...survivorshipGaps(rows, cohort, plan?.dates).map((x) => `survivorship:${x}`)];
  if (!Array.isArray(plan?.features) || !plan.features.length) problems.push("features_undeclared"); else for (const f of plan.features) if (rows.some((x) => x?.features && !Object.hasOwn(x.features, f))) problems.push(`feature_missing:${f}`);
  if (Object.hasOwn(predictors, "naive")) problems.push("reserved_predictor_name:naive");
  if (!Number.isSafeInteger(min_events) || min_events < 1) problems.push("min_events_undeclared");
  if (!Object.hasOwn(predictors, "incumbent")) problems.push("incumbent_baseline_missing");
  if (problems.length) return seal({ schema: "dsi.walk-forward/1", status: "blocked", problems, folds: [], windows: {} });
  const see = (x) => structuredClone({ entity: x.entity, as_of: x.as_of, features: Object.fromEntries(plan.features.map((f) => [f, x.features[f]])) }), invalid = new Set();
  const ask = (k, fn, train, x) => { const v = fn(train.map((t) => ({ ...see(t), label: t.label })), see(x)); if (!isExact(v) || q(v).lt(0) || q(v).gt(1)) { invalid.add(`probability_invalid:${k}`); return "0"; } return v; };
  const F = folds(rows, plan), all = { naive: (train) => sum(train.map((r) => q(r.label))).div(train.length).toString(), ...predictors }, scored = [];
  F.forEach((f, i) => { if (f.usable) for (const r of f.test) if (r.label !== null) scored.push({ fold: i, window: r.window ?? "unlabelled", label: r.label, p: Object.fromEntries(Object.entries(all).map(([k, fn]) => [k, ask(k, fn, f.train, r)])) }); });
  if (invalid.size) return seal({ schema: "dsi.walk-forward/1", status: "blocked", problems: [...invalid].sort(order), folds: [], windows: {} });
  const report = (xs) => {
    const events = xs.filter((x) => x.label === 1).length, base = { rows: xs.length, events, non_events: xs.length - events };
    if (events < min_events || base.non_events < min_events) return { ...base, status: "insufficient_events", metrics: null };
    return { ...base, status: "measured", metrics: Object.fromEntries(Object.keys(all).sort(order).map((k) => { const ps = xs.map((x) => [x.p[k], x.label, x.fold]), a = auc(ps); return [k, { brier: brier(ps).toFixed(6), auc: a?.toFixed(6) ?? null }]; })) };
  };
  const names = [...new Set(scored.map((x) => x.window))].sort(order);
  return seal({
    schema: "dsi.walk-forward/1", status: scored.length ? "completed" : "no_usable_fold", problems: [], subject, cohort_digest: digest(cohort), plan_digest: digest(plan), rows_digest: digest(rows), members: cohort.members.length, delisted: cohort.members.filter((m) => m.delisted_at !== null).length, predictors: Object.keys(all).sort(order), embargo_s: plan.embargo_s,
    folds: F.map((f) => ({ start: f.start, train: f.train.length, test: f.test.length, embargoed: f.embargoed, unlabelled: f.test.filter((r) => r.label === null).length, usable: f.usable })),
    overall: report(scored), windows: Object.fromEntries(names.map((w) => [w, report(scored.filter((x) => x.window === w))])),
  });
}
