// Checks the product's own functions against reference.mjs. They are passed in,
// so the same checks run on any revision, and on broken copies in the tests.
import { rng } from "../kernel/prng.mjs";
import { PENALTY, WEIGHTS, baseScore, portfolioPillar, unitsToExceed } from "./reference.mjs";

const LIMITS = Object.freeze([40, 60, 80, 95]);
const portfolio = (top, total, chains) => ({ success: true, portfolioFiat: total / 100, activeChains: chains, totalTokens: 1, chains: [{ tokens: [{ valueFiat: top / 100 }] }] });
const note = (xs, x) => { if (xs.length < 5) xs.push(x); };

/**
 * Every portfolio total up to max_cents at which one of the band limits can be
 * hit exactly, and one cent on either side of it. A difference beside a limit
 * would be a defect of another kind than one on it, so they are counted apart.
 */
export function pillarTies(p, { max_cents, step = 1 }) {
  const out = Object.fromEntries(LIMITS.map((l) => [l, { ties: 0, wrong_on_tie: 0, beside: 0, wrong_beside: 0 }])), examples = [];
  for (const l of LIMITS) for (let total = 20 * step; total <= max_cents; total += 20 * step) {
    const at = (total / 20) * (l / 5), r = out[l]; // every limit is a multiple of 5%, so this is a whole number
    for (const d of [-1, 0, 1]) {
      const top = at + d; // always between 1 and total: the limits are 40 to 95% of at least 20 cents
      const wrong = p.pillarPortfolioHealth(portfolio(top, total, 1)).value !== portfolioPillar(top, total, 1);
      if (d === 0) { r.ties++; if (wrong) { r.wrong_on_tie++; note(examples, { limit: l, top_cents: top, total_cents: total }); } } else { r.beside++; if (wrong) r.wrong_beside++; }
    }
  }
  return { max_cents, step: 20 * step, limits: out, examples };
}

/** Every possible combination of pillar values, through the product's own arithmetic form. */
export const PILLAR_VALUES = Object.freeze({
  lr: [0, 20, 40, 50, 65, 80, 85, 95], ph: [...new Set([20, 45, 65, 80, 95].flatMap((s) => [10, 35, 60, 80, 95].flatMap((z) => [0, 5, 10].map((b) => Math.min(100, Math.round((s + z) / 2 + b))))).concat(50))].sort((a, b) => a - b),
  lp: [50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100], gv: [30, 50, 55, 75, 90, 100], ag: [20, 25, 50, 70, 85, 100],
});
export function baseScores(formula) {
  let cases = 0, wrong = 0; const examples = [], V = PILLAR_VALUES;
  for (const lr of V.lr) for (const ph of V.ph) for (const lp of V.lp) for (const gv of V.gv) for (const ag of V.ag) { cases++; if (formula(lr, ph, lp, gv, ag) !== baseScore([lr, ph, lp, gv, ag])) { wrong++; note(examples, [lr, ph, lp, gv, ag]); } }
  return { cases, wrong, examples };
}
/** All 32 combinations of observed pillars. */
export function coverages(p) {
  const keys = Object.keys(WEIGHTS); let wrong = 0;
  for (let m = 0; m < 32; m++) { const on = keys.filter((_, i) => m & (1 << i)); if (p.coverageOf(Object.fromEntries(on.map((k) => [k, { real: true }]))) !== on.reduce((s, k) => s + WEIGHTS[k], 0) / 100) wrong++; }
  return { cases: 32, wrong };
}

const ENV = Object.freeze({});
/** The whole score of one wallet that has a portfolio and nothing else. */
async function scoreOf(p, model, top, total) {
  const r = await p.computeWalletScore(ENV, `0x${"0".repeat(40)}`, { portfolio: portfolio(top, total, 1), defiByChain: [] }, { model, now: 0 });
  return { score: r.score, penalty: r.adjustments.some((a) => a.name === "over_concentrated"), pillar: r.pillars.portfolio_health.value };
}
/** Shares around 80% for one model version, in the score that a user would see. The network is answered by the caller with an error. */
export async function scoresNear80(p, model, { totals }) {
  const kinds = {}, examples = [];
  for (const total of totals) for (const [kind, top] of [["at_80_00", (total / 100) * 80], ["one_cent_above_80", (total / 100) * 80 + 1], ["at_80_04", (total / 10_000) * 8004], ["at_80_05", (total / 10_000) * 8005], ["at_80_06", (total / 10_000) * 8006]]) {
    if (!Number.isInteger(top)) continue;
    const got = await scoreOf(p, model, top, total), penalty = PENALTY[model](top, total), pillar = portfolioPillar(top, total, 1), want = baseScore([50, pillar, 50, 50, 50]) - (penalty ? 50 : 0);
    const k = (kinds[kind] ??= { cases: 0, wrong_pillar: 0, wrong_penalty: 0, wrong_score: 0, max_points: 0, pillar_and_penalty_disagree: 0 }); k.cases++;
    if (got.pillar !== pillar) k.wrong_pillar++;
    if (got.penalty !== penalty) k.wrong_penalty++;
    // The two rules name one limit (80%). Taking a lower band without the penalty, or the reverse, is inconsistent.
    if ((got.pillar < portfolioPillar(1, total, 1) - 15) !== got.penalty) k.pillar_and_penalty_disagree++;
    if (got.score !== want) { k.wrong_score++; k.max_points = Math.max(k.max_points, Math.abs(got.score - want)); note(examples, { kind, top_cents: top, total_cents: total, score: got.score, exact: want }); }
  }
  return { model, undefined_tie: model === "2026.11" ? "at_80_05" : null, kinds, examples };
}

/** Units needed to exceed 1/3 or 1/2: ties on purpose (equal weights), and random weights without a tie. */
export function thresholdCounts(thresholdCount, { seed, n }) {
  const r = rng(seed), out = { equal_weights: { cases: 0, wrong: 0 }, random_weights: { cases: 0, wrong: 0 } }, examples = [];
  const test = (kind, cents, num, den) => { const want = unitsToExceed(cents, num, den), got = thresholdCount(cents.map((c) => c / 100), num / den); out[kind].cases++; if (got !== want) { out[kind].wrong++; note(examples, { units: cents.length, weight: cents[0] / 100, share: `${num}/${den}`, product: got, exact: want }); } };
  for (let units = 2; units <= 60; units++) for (let i = 0; i < 40; i++) for (const [a, b] of [[1, 2], [1, 3]]) test("equal_weights", Array(units).fill(r.int(1, 100_000)), a, b);
  for (let i = 0; i < n; i++) test("random_weights", Array.from({ length: r.int(2, 40) }, () => r.int(1, 1_000_000)), 1, r.pick([2, 3]));
  return { ...out, examples };
}
