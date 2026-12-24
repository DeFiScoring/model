// Independent exact calculation of the published wallet-credit model, version
// 2026.11, written from its behaviour as described in issue #25's evidence
// notes. It exists only to check the authoritative implementation; it is never
// a source of scores. Facts not observed are null, never a default.
//
// facts = {
//   lending: null | { lowest_health_factor: decimal|null, has_debt: boolean },
//   portfolio: null | { total_usd, top_position_usd: decimal|null, active_chains, tokens },   // tokens found, priced or not
//   liquidity: null | { positions, chains, value_usd: decimal|null },
//   votes: null | integer,
//   age: null | { days: integer|null, remembered: boolean },   // days null: chains answered, no transaction
// }
import { Q, q } from "./kernel/rational.mjs";

export const REFERENCE_MODEL = "wallet-credit@2026.11";
const below = (v, table, last) => table.find(([limit]) => q(v).lt(limit))?.[1] ?? last;
const above = (v, table, last) => table.find(([limit]) => q(v).gt(limit))?.[1] ?? last;
const from = (v, table, last) => table.find(([limit]) => q(v).gte(limit))?.[1] ?? last;

export function referenceScore(facts) {
  const { lending, portfolio, liquidity, votes, age } = facts, NEUTRAL = 50;
  const hf = lending?.lowest_health_factor ?? null;
  const P = {
    loan_reliability: lending === null ? null : hf !== null ? below(hf, [["1", 0], ["1.25", 20], ["1.5", 40], ["2", 65], ["3", 85]], 95) : lending.has_debt ? 50 : 80,
    portfolio_health: null, liquidity_provision: null,
    governance: votes === null ? null : below(votes, [[1, 30], [5, 55], [25, 75], [100, 90]], 100),
    account_age: age === null ? null : age.days === null ? 20 : below(age.days, [[30, 25], [180, 50], [365, 70], [1095, 85]], 100),
  };
  let concentrated = false, chains = 0;
  // A portfolio without any priced value is not observed, but its tokens still show that the wallet is used.
  const priced = portfolio !== null && q(portfolio.total_usd).gt(0);
  if (priced) {
    const total = q(portfolio.total_usd), share = portfolio.top_position_usd === null ? q(1) : q(portfolio.top_position_usd).div(total); chains = portfolio.active_chains;
    const spread = above(share, [["0.95", 20], ["0.8", 45], ["0.6", 65], ["0.4", 80]], 95), size = below(total, [[50, 10], [250, 35], [1000, 60], [10000, 80]], 95);
    const v = new Q(BigInt(spread + size), 2n).add(chains >= 3 ? 10 : chains >= 2 ? 5 : 0).round("half_up");
    P.portfolio_health = v > 100n ? 100 : Number(v);
    // This version compares the share after rounding it to three decimals.
    concentrated = new Q(share.mul(1000).round("half_up"), 1000n).gt("0.8");
  }
  if (liquidity !== null) {
    const v = liquidity.value_usd !== null ? from(liquidity.value_usd, [[250000, 95], [50000, 85], [10000, 75], [1000, 65], [100, 55]], 50) : from(liquidity.positions, [[20, 95], [5, 80], [2, 65]], 50);
    P.liquidity_provision = Math.min(100, v + (liquidity.chains >= 2 ? 5 : 0));
  }
  const weight = { loan_reliability: 35n, portfolio_health: 25n, liquidity_provision: 15n, governance: 10n, account_age: 15n };
  const observed = Object.keys(weight).filter((k) => P[k] !== null);
  const coverage = new Q(observed.reduce((s, k) => s + weight[k], 0n), 100n).toString();
  const live = observed.some((k) => k !== "account_age") || (age !== null && !age.remembered);
  const footprint = priced || (portfolio?.tokens ?? 0) > 0 || lending !== null || liquidity !== null || (votes ?? 0) > 0 || (age !== null && age.days !== null);
  if (!live || !footprint) return { model: REFERENCE_MODEL, state: "unscored", score: null, grade: null, coverage, pillars: P, adjustments: [] };
  const weighted = Object.entries(weight).reduce((s, [k, w]) => s + w * BigInt(P[k] ?? NEUTRAL), 0n); // hundredths of a pillar point
  let score = new Q(3_000_000n + weighted * 550n, 10_000n).round("half_up");
  const adjustments = [];
  const add = (on, id, d) => { if (on) { score += d; adjustments.push(id); } };
  add(hf !== null && q(hf).gt(2), "aave_safe_lender", 50n);
  add(chains >= 3, "multichain_user", 30n);
  add(hf !== null && q(hf).lt(1), "liquidation_risk", -150n);
  add(concentrated, "over_concentrated", -50n);
  score = score < 300n ? 300n : score > 850n ? 850n : score;
  return { model: REFERENCE_MODEL, state: "scored", score: score.toString(), grade: score >= 720n ? "excellent" : score >= 660n ? "good" : score >= 580n ? "fair" : "poor", coverage, pillars: P, adjustments };
}
