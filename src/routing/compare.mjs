// Paired comparison of two ways of working on the same development cases (#29).
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { percentile } from "../telemetry/economics.mjs";

/** Exact two-sided sign test on the cases where the arms disagree. */
export function signTest(b, c) {
  const n = b + c;
  if (!n) return 1;
  let term = 0.5 ** n, tail = 0;
  for (let k = 0; k <= Math.min(b, c); k++) { tail += term; term = (term * (n - k)) / (k + 1); }
  return Math.min(1, 2 * tail);
}

const total = (rows, f) => (rows.some((r) => !Number.isFinite(r[f])) ? null : rows.reduce((n, r) => n + r[f], 0));
/**
 * rows: [{ arm, case_id, split, evidence, accepted, reviewer_independent, budget: { tokens, wall_ms }, tokens, wall_ms, energy_wh, review_minutes, peak_bytes }]
 * Every case needs one row in each arm under the same budget. A failed or over-budget run counts as not accepted.
 */
export function compareArms(rows, [a, b], { expected_cases }) {
  if (rows.some((r) => r.split !== "development")) fail("refused", "only_development_cases");
  if (rows.some((r) => ![a, b].includes(r.arm))) fail("usage", "unknown_arm");
  const by = new Map();
  for (const r of rows) {
    const c = by.get(r.case_id) ?? {};
    if (c[r.arm]) fail("usage", "duplicate_row");
    c[r.arm] = r; by.set(r.case_id, c);
  }
  const cases = [...by.values()];
  if (cases.length !== expected_cases || cases.some((c) => !c[a] || !c[b])) fail("refused", "cases_missing");
  if (cases.some((c) => digest(c[a].budget) !== digest(c[b].budget))) fail("refused", "budgets_differ");
  const good = (r) => r.accepted === true && r.reviewer_independent === true && r.tokens <= r.budget.tokens && r.wall_ms <= r.budget.wall_ms;
  const only = (x, y) => cases.filter((c) => good(c[x]) && !good(c[y])).length;
  const arm = (x) => {
    const rs = cases.map((c) => c[x]), accepted = rs.filter(good).length;
    const per = (f) => { const t = total(rs, f); return t === null || !accepted ? null : t / accepted; };
    return {
      accepted, tokens_per_accepted: per("tokens"), wall_ms_per_accepted: per("wall_ms"), energy_wh_per_accepted: per("energy_wh"), review_minutes_per_accepted: per("review_minutes"),
      wall_ms_p50: percentile(rs.map((r) => r.wall_ms), 50), wall_ms_p95: percentile(rs.map((r) => r.wall_ms), 95), peak_bytes: rs.some((r) => !Number.isFinite(r.peak_bytes)) ? null : Math.max(...rs.map((r) => r.peak_bytes)),
    };
  };
  const only_a = only(a, b), only_b = only(b, a);
  return {
    schema: "dsi.route-comparison.v1", arms: [a, b], cases: cases.length, evidence: rows.every((r) => r.evidence === "measured") ? "measured" : "synthetic",
    [a]: arm(a), [b]: arm(b), only: { [a]: only_a, [b]: only_b }, acceptance_difference: (only_b - only_a) / cases.length, p_value: signTest(only_a, only_b),
  };
}

const share = (budget, n) => ({ tokens: Math.floor(budget.tokens / n), wall_ms: Math.floor(budget.wall_ms / n) });
const add = (rs, f) => (rs.some((r) => !Number.isFinite(r[f])) ? null : rs.reduce((n, r) => n + r[f], 0));
/**
 * Two reviewers work apart from the same sources and an adjudicator sees both answers. All three share
 * the budget that the solo worker gets. Each worker: { id, family, run({ question, sources, answers?, budget }) -> { answer, tokens, wall_ms } }.
 */
export async function runTeam({ question, sources, reviewers, adjudicator, budget }) {
  if (reviewers.length !== 2 || new Set([...reviewers, adjudicator].map((w) => w.id)).size !== 3) fail("usage", "three_workers_required");
  if (reviewers[0].family === reviewers[1].family) fail("refused", "reviewers_not_independent");
  const part = share(budget, 3);
  const [x, y] = await Promise.all(reviewers.map((w) => w.run({ question, sources: structuredClone(sources), budget: part })));
  const z = await adjudicator.run({ question, sources: structuredClone(sources), answers: [x.answer, y.answer], budget: part });
  const same = (p, q) => digest(p) === digest(q);
  return {
    answer: z.answer, tokens: add([x, y, z], "tokens"), wall_ms: add([x, y, z], "wall_ms"),
    /* Which step produced the final answer, so a gain can be traced to it. */
    attribution: { reviewers_agreed: same(x.answer, y.answer), final_from: same(z.answer, x.answer) && same(z.answer, y.answer) ? "both" : same(z.answer, x.answer) ? reviewers[0].id : same(z.answer, y.answer) ? reviewers[1].id : "adjudicator" },
  };
}
export async function runSolo({ question, sources, worker, budget }) {
  const r = await worker.run({ question, sources: structuredClone(sources), budget });
  return { answer: r.answer, tokens: r.tokens ?? null, wall_ms: r.wall_ms ?? null };
}

export const ADOPTION = Object.freeze({ min_cases: 30, max_p: 0.05, min_gain: 0.05, max_review_ratio: 1.0 });
/** A versioned proposal for a person to decide. It changes no policy. */
export function recommend(comparison, { policy, challenger_arm, version, rules = ADOPTION }) {
  const [base] = comparison.arms.filter((x) => x !== challenger_arm);
  const a = comparison[base], b = comparison[challenger_arm], reasons = [];
  const gain = comparison.arms[1] === challenger_arm ? comparison.acceptance_difference : -comparison.acceptance_difference;
  if (comparison.evidence !== "measured") reasons.push("evidence_is_synthetic");
  if (comparison.cases < rules.min_cases) reasons.push("too_few_cases");
  if (!(gain >= rules.min_gain && comparison.p_value <= rules.max_p)) reasons.push("no_clear_gain");
  if (a.review_minutes_per_accepted === null || b.review_minutes_per_accepted === null) reasons.push("review_load_unknown");
  else if (b.review_minutes_per_accepted > a.review_minutes_per_accepted * rules.max_review_ratio) reasons.push("more_review_per_accepted_task");
  return {
    schema: "dsi.routing-recommendation.v1", version, policy_digest: digest(policy), comparison_digest: digest(comparison), action: reasons.length ? "keep_current" : "propose_change", reasons, needs: "human_approval",
    rollback: { to_policy_digest: digest(policy), baseline_acceptance: a.accepted / comparison.cases, window: 20, max_drop: 0.1, also_when: ["model_digest_changed", "model_revoked", "budget_breach"] },
  };
}
/** window: { accepted, total, events }. Returns why to go back, or null. A short window alone never decides. */
export function rollbackReason({ rollback: r }, { accepted, total: n, events = [] }) {
  const event = r.also_when.find((e) => events.includes(e));
  if (event) return event;
  return n >= r.window && accepted / n < r.baseline_acceptance - r.max_drop ? "acceptance_dropped" : null;
}
