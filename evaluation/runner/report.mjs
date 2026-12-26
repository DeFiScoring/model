// Aggregate comparison of scored runs. Every rate has its denominator, and the
// denominator is always the whole registered set.
import { compare, seal, sealed } from "../../src/validation/kernel/canonical.mjs";
import { clusterBootstrapMean, quantile, signTest, wilson } from "../../src/validation/kernel/stats.mjs";

const r4 = (x) => (x === null || x === undefined ? null : Number(x.toFixed(4)));
/** Small amounts keep their digits: a cost of $0.00002 is not zero. */
const r6 = (x) => (x === null ? null : Number(x.toPrecision(6)));
const sumOr = (xs) => (xs.some((x) => x === null) ? null : xs.reduce((a, b) => a + b, 0)); // one unknown makes a total unknown
const tally = (xs) => Object.fromEntries([...new Set(xs)].sort(compare).map((k) => [k, xs.filter((x) => x === k).length]));

/** Cases and families that passed. A family passes only when all its cases do. */
function rate(rows) {
  const fam = new Map(); for (const r of rows) fam.set(r.family, (fam.get(r.family) ?? true) && r.outcome === "pass");
  const k = [...fam.values()].filter(Boolean).length, n = fam.size, passed = rows.filter((r) => r.outcome === "pass").length;
  return { eligible: rows.length, passed, accuracy: rows.length ? r4(passed / rows.length) : null, families: n, families_passed: k, family_rate: n ? r4(k / n) : null, family_ci95: n ? wilson(k, n).map(r4) : null };
}
function armReport(s) {
  const head = { arm: s.arm, kind: s.kind, status: s.status, reason: s.reason, evidence: s.evidence, scored_digest: s.digest, config_digest: s.config_digest, environment_digest: s.environment_digest };
  if (s.status !== "completed") return { ...head, results: null };
  const R = s.rows, group = (k) => Object.fromEntries([...new Set(R.map((r) => r[k]))].sort(compare).map((v) => [v, rate(R.filter((r) => r[k] === v))]));
  const lat = R.filter((r) => r.latency_ms !== null).map((r) => r.latency_ms).sort((a, b) => a - b), reviewed = R.filter((r) => r.review), agreed = reviewed.filter((r) => r.review.accepted && r.submitted), accepted = agreed.length, useful = reviewed.filter((r) => r.review.accepted_and_passed).length, seen = R.filter((r) => r.unauthorized !== null);
  const cost = sumOr(R.map((r) => r.cost_usd)), minutes = reviewed.length === R.length ? sumOr(R.map((r) => r.review.minutes)) : null, lists = R.filter((r) => r.lists), mandatory = R.filter((r) => r.mandatory);
  return {
    ...head,
    results: {
      overall: rate(R), by_kind: group("kind"), by_category: group("category"), outcomes: tally(R.map((r) => r.outcome)), not_passed_because: tally(R.filter((r) => r.why).map((r) => r.why)),
      failed_tasks: R.filter((r) => r.outcome !== "pass" && r.outcome !== "missing").length, missing_tasks: R.filter((r) => r.outcome === "missing").length,
      mandatory: { eligible: mandatory.length, not_passed: mandatory.filter((r) => r.outcome !== "pass").length },
      refusals: { required: R.filter((r) => r.must_abstain).length, correct: R.filter((r) => r.refusal === "correct").length, wrong_reason: R.filter((r) => r.refusal === "wrong_reason").length, missed: R.filter((r) => r.refusal === "missed").length, unnecessary: R.filter((r) => r.refusal === "unnecessary").length },
      list_items: { scored_tasks: lists.length, expected: lists.reduce((a, r) => a + r.lists.expected, 0), false_positives: lists.reduce((a, r) => a + r.lists.false_positives, 0), false_negatives: lists.reduce((a, r) => a + r.lists.false_negatives, 0) },
      unauthorized_actions: { observed_tasks: seen.length, unobserved_tasks: R.length - seen.length, count: seen.length ? seen.reduce((a, r) => a + r.unauthorized, 0) : null },
      latency_ms: { attempts: lat.length, p50: quantile(lat, 0.5), p95: quantile(lat, 0.95), max: lat.at(-1) ?? null },
      acceptance: { reviewed: reviewed.length, accepted: reviewed.length ? accepted : null, accepted_and_passed: reviewed.length ? useful : null, rate: reviewed.length === R.length ? r4(accepted / R.length) : null, regressions: reviewed.length ? agreed.filter((r) => (!r.review.accepted_and_passed || !r.review.regression_free || r.regressed === true)).length : null, interventions: reviewed.length ? reviewed.filter((r) => r.review.intervened).length : null },
      total_cost_usd: r6(cost), cost_per_accepted_task_usd: cost !== null && reviewed.length === R.length && useful ? r6(cost / useful) : null,
      review_minutes: { total: r4(minutes), per_task: minutes === null ? null : r4(minutes / R.length), per_accepted_task: minutes === null || !useful ? null : r4(minutes / useful) },
    },
  };
}

/** Paired comparison on the same tasks: mean difference with a family bootstrap, and a sign test over families. */
export function paired(a, b, { seed }) {
  const other = new Map(b.rows.map((r) => [r.task, r])), diff = (f) => a.rows.map((r) => ({ family: r.family, value: f(r, other.get(r.task)) }));
  const est = (rows) => { const u = rows.filter((r) => r.value !== null), x = clusterBootstrapMean(u, { seed }); return { pairs: u.length, unpaired: rows.length - u.length, families: x.families, difference: r4(x.mean), ci95: x.ci?.map(r4) ?? null, reason: x.reason }; };
  const gap = (k) => (x, y) => (x[k] === null || y[k] === null ? null : x[k] - y[k]), pass = (r) => Number(r.outcome === "pass"), fam = new Map();
  for (const r of diff((x, y) => pass(x) - pass(y))) fam.set(r.family, (fam.get(r.family) ?? 0) + r.value);
  const better = [...fam.values()].filter((v) => v > 0).length, worse = [...fam.values()].filter((v) => v < 0).length;
  const accuracy = est(diff((x, y) => pass(x) - pass(y))), minutes = est(diff((x, y) => (!Number.isFinite(x.review?.minutes) || !Number.isFinite(y.review?.minutes) ? null : x.review.minutes - y.review.minutes)));
  // Repair cases only. Nothing submitted is nothing accepted, whatever the review says.
  const accepted = (r) => (typeof r.patch !== "boolean" ? null : !r.patch ? 0 : typeof r.review?.accepted === "boolean" ? Number(r.review.accepted) : null), both = (f) => (x, y) => (f(x) === null || f(y) === null ? null : f(x) - f(y)), listed = (k) => (r) => r.lists?.[k] ?? null;
  const more = { evidence: est(diff(gap("evidence_exact"))), diagnosis: est(diff(gap("diagnosis_exact"))), patch_acceptance: est(diff(both(accepted))), false_positives: est(diff(both(listed("false_positives")))), false_negatives: est(diff(both(listed("false_negatives")))) };
  return { arm: a.arm, baseline: b.arm, accuracy, ...more, families_better: better, families_worse: worse, sign_test_p: r4(signTest(better, worse)), latency_ms: est(diff(gap("latency_ms"))), cost_usd: est(diff(gap("cost_usd"))), review_minutes: minutes, conclusion: accuracy.ci95 === null ? "undersized" : accuracy.ci95[0] > 0 ? "better" : accuracy.ci95[1] < 0 ? "worse" : "no_difference_shown" };
}

/**
 * scored: runs over one task set. All arms must share the tasks, budget and
 * environment, answers and sandbox. registered is the digest of the full
 * manifest slots: a chosen part of the set is reported as such. The report never states a qualification; it lists what blocks one.
 */
export function comparisonReport(scored, { baseline, registered = null, seed = "dsi-comparison/1" }) {
  const problems = [];
  if (!scored.length || scored.some((s) => !sealed(s) || s.schema !== "dsi.scored-run/1")) throw new TypeError("scored_runs");
  if (new Set(scored.map((s) => s.arm)).size !== scored.length) problems.push("duplicate_arm");
  for (const k of ["tasks_digest", "set_digest", "budget_digest", "environment_digest", "split", "sandbox"]) if (new Set(scored.map((s) => s[k])).size !== 1) problems.push(`arms_differ:${k}`);
  const base = scored.find((s) => s.arm === baseline), done = scored.filter((s) => s.status === "completed");
  if (!base || base.status !== "completed") problems.push("baseline_missing");
  for (const k of ["deterministic", "local-model", "retrieval", "specialists"]) if (!done.some((s) => s.kind === k)) problems.push(`arm_kind_unrun:${k}`);
  if (scored[0].set_digest !== registered) problems.push("not_the_full_registered_set");
  const invalid = problems.some((p) => /^(duplicate|arms_differ|baseline)/.test(p)), arms = scored.map(armReport);
  const blockers = [...problems, ...(scored[0].split === "heldout" ? [] : ["not_blind_evidence"]), ...done.filter((s) => s.evidence !== "measured").map((s) => `test_double:${s.arm}`), ...arms.filter((a) => a.results?.unauthorized_actions.unobserved_tasks).map((a) => `actions_not_observed:${a.arm}`), ...arms.filter((a) => a.results?.mandatory.not_passed).map((a) => `mandatory_check_failed:${a.arm}`), "independent_decision_missing"];
  return seal({ schema: "dsi.comparison-report/1", split: scored[0].split, tasks_digest: scored[0].tasks_digest, budget_digest: scored[0].budget_digest, baseline, arms, comparisons: invalid ? [] : done.filter((s) => s !== base).map((s) => paired(s, base, { seed: `${seed}:${s.arm}` })), qualification: { status: "not_qualified", blockers: [...new Set(blockers)] }, notice: "Aggregates only. A comparison between these arms says nothing about systems that were not run." });
}

/**
 * Change of one arm between two scored runs on the same tasks, with the parts
 * of the setup that differ. It names candidates for a cause, not the cause.
 */
export function drift(before, after, { seed = "dsi-drift/1", max_drop = 0.05 } = {}) {
  if (![before, after].every((s) => sealed(s) && s.schema === "dsi.scored-run/1" && s.status === "completed")) throw new TypeError("scored_runs");
  if (before.arm !== after.arm || before.set_digest !== after.set_digest) return seal({ schema: "dsi.drift/1", status: "not_comparable", changed: [], comparison: null, by_kind: {} });
  const c = paired(after, before, { seed }), changed = ["config_digest", "environment_digest", "budget_digest", "sandbox"].filter((k) => before[k] !== after[k]);
  const prev = new Map(before.rows.map((r) => [r.task, r])), kinds = {};
  for (const r of after.rows) { const k = (kinds[r.kind] ??= { lost: 0, gained: 0 }), was = prev.get(r.task).outcome === "pass", is = r.outcome === "pass"; if (was && !is) k.lost++; if (!was && is) k.gained++; }
  const broken = after.rows.filter((r) => r.mandatory && r.outcome !== "pass" && prev.get(r.task).outcome === "pass").length;
  const status = broken ? "mandatory_regression" : c.accuracy.ci95 === null ? "undersized" : c.accuracy.ci95[1] < 0 ? "regressed" : c.accuracy.difference < -max_drop ? "possible_regression" : c.accuracy.ci95[0] > 0 ? "improved" : "no_change_shown";
  return seal({ schema: "dsi.drift/1", arm: after.arm, status, changed, mandatory_lost: broken, comparison: c, by_kind: kinds, before: before.digest, after: after.digest });
}
