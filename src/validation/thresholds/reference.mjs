// Exact expectations for the threshold rules of the wallet model and of the
// network concentration library. Written for this check from the rules that the
// product documents, not from src/validation/wallet-credit-reference.mjs: a
// second author and a second method. Whole numbers only (cents, basis points).

/** Pillar value by largest share. A share exactly on a limit belongs to the lower band ("above 80%"). */
export function spreadBand(top, total) {
  const t = BigInt(top) * 10_000n, T = BigInt(total);
  return t > 9500n * T ? 20 : t > 8000n * T ? 45 : t > 6000n * T ? 65 : t > 4000n * T ? 80 : 95;
}
/** Money in cents. */
export const sizeBand = (total) => (total < 5_000 ? 10 : total < 25_000 ? 35 : total < 100_000 ? 60 : total < 1_000_000 ? 80 : 95);
export function portfolioPillar(top, total, chains) {
  const twice = spreadBand(top, total) + sizeBand(total) + 2 * (chains >= 3 ? 10 : chains >= 2 ? 5 : 0);
  return Math.min(100, (twice + (twice % 2)) / 2);
}
/**
 * The concentration penalty of each model version.
 *   2026.11 compares the share after rounding it to three decimals, so it starts at 80.05%.
 *   2026.12 compares the exact share with 80%.
 * How 2026.11 should round exactly 80.05% is not written down anywhere: see `undefined_tie`.
 */
export const PENALTY = Object.freeze({
  "2026.11": (top, total) => BigInt(top) * 10_000n >= 8005n * BigInt(total),
  "2026.12": (top, total) => BigInt(top) * 10_000n > 8000n * BigInt(total),
});
/** Base score from the five pillar values, in exact arithmetic: 300 + 5.5 x weighted mean, ties up. */
export function baseScore([lr, ph, lp, gv, ag]) {
  const n = 200 * 300 + 11 * (35 * lr + 25 * ph + 15 * lp + 10 * gv + 15 * ag); // score x 200
  return Math.floor((n + 100) / 200);
}
export const WEIGHTS = Object.freeze({ loan_reliability: 35, portfolio_health: 25, liquidity_provision: 15, governance: 10, account_age: 15 });
/** Smallest k such that the k largest whole-number weights together exceed num/den of the total, or null. */
export function unitsToExceed(weights, num, den) {
  const w = weights.map(BigInt).sort((a, b) => (a < b ? 1 : a > b ? -1 : 0)), total = w.reduce((a, b) => a + b, 0n); let s = 0n;
  for (let i = 0; i < w.length; i++) { s += w[i]; if (s * BigInt(den) > BigInt(num) * total) return i + 1; }
  return null;
}
