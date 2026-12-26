// A pool for coins that should trade near one another. Its invariant D is found
// by iteration. See METHODS["stable-pool"]. Balances are raw token units, and
// a rate turns them into 18 decimals: 10^(36 - decimals).
import { FixedError, mulDiv, u256 } from "../../lending/fixed.mjs";

export const A_PRECISION = 100n, FEE_SCALE = 10n ** 10n;
const ONE = 10n ** 18n, need = (ok, code) => { if (!ok) throw new FixedError(code); }, near = (x, y) => (x > y ? x - y : y - x) <= 1n;
function read({ balances, rates, amp }) {
  need(Array.isArray(balances) && balances.length >= 2 && balances.length <= 8 && rates?.length === balances.length, "two_to_eight_coins"); need([...balances, ...rates].every((x) => typeof x === "bigint" && x >= 0n) && rates.every((x) => x > 0n), "bad_balance"); need(typeof amp === "bigint" && amp >= A_PRECISION, "bad_amplification");
  return balances.map((x, i) => mulDiv(x, rates[i], ONE, "floor"));
}
/** `amp` is the stored amplification, with its factor of 100. A pool that lost one coin has no invariant. */
function solve(xp, amp) {
  const n = BigInt(xp.length), sum = xp.reduce((a, x) => a + x, 0n); if (sum === 0n) return 0n; need(xp.every((x) => x > 0n), "coin_missing"); const ann = amp * n; let d = sum;
  for (let i = 0; i < 255; i++) { const p = xp.reduce((q, x) => u256(q * d) / (x * n), d), before = d; d = u256(u256((ann * sum) / A_PRECISION + p * n) * d) / (((ann - A_PRECISION) * d) / A_PRECISION + (n + 1n) * p); if (near(d, before)) return d; }
  throw new FixedError("no_convergence");
}
export const invariant = (pool) => solve(read(pool), pool.amp);
/** The balance of coin j that keeps D when coin i holds x. All in 18 decimals. */
function other(xp, amp, i, j, x) {
  const n = BigInt(xp.length), d = solve(xp, amp), ann = amp * n; let c = d, sum = 0n;
  for (let k = 0; k < xp.length; k++) if (k !== j) { const v = k === i ? x : xp[k]; sum += v; c = u256(c * d) / (v * n); }
  c = u256(u256(c * d) * A_PRECISION) / (ann * n); const b = sum + (d * A_PRECISION) / ann; let y = d;
  for (let k = 0; k < 255; k++) { const before = y; y = u256(y * y + c) / (2n * y + b - d); if (near(y, before)) return y; }
  throw new FixedError("no_convergence");
}
/** Coin i in, coin j out. `adminFee` is the part of the fee that leaves the pool. Both fees are fractions of 1e10. */
export function swap(pool, i, j, amount, { fee, adminFee = 0n }) {
  const xp = read(pool); need(Number.isInteger(i) && Number.isInteger(j) && i !== j && i >= 0 && j >= 0 && i < xp.length && j < xp.length, "bad_coin"); need(typeof amount === "bigint" && amount > 0n, "positive_amount_required"); need([fee, adminFee].every((f) => typeof f === "bigint" && f >= 0n && f <= FEE_SCALE), "bad_fee");
  const gross = xp[j] - other(xp, pool.amp, i, j, xp[i] + mulDiv(amount, pool.rates[i], ONE, "floor")) - 1n; need(gross >= 0n, "amount_too_small"); // one unit is held back for rounding
  const cost = (gross * fee) / FEE_SCALE, out = ((gross - cost) * ONE) / pool.rates[j], admin = (((cost * adminFee) / FEE_SCALE) * ONE) / pool.rates[j], balances = [...pool.balances]; balances[i] += amount; balances[j] -= out + admin;
  return { out, admin, pool: { ...pool, balances } };
}
/** D for one pool share, in 18 decimals. It counts every coin as one, so it says nothing about a coin that has lost its peg. */
export function virtualPrice(pool, supply) { need(typeof supply === "bigint" && supply > 0n, "supply_required"); return mulDiv(invariant(pool), ONE, supply, "floor"); }
/** What all coins are worth at outside prices (18 decimals). A depeg shows here and not in the virtual price. */
export function marketValue(pool, prices) { const xp = read(pool); need(prices.length === xp.length && prices.every((p) => typeof p === "bigint" && p >= 0n), "price_for_each_coin"); return xp.reduce((a, x, i) => a + mulDiv(x, prices[i], ONE, "floor"), 0n); }
