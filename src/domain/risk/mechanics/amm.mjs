// Constant-product pool. See METHODS["amm-constant-product"].
import { FixedError, mulDiv, u256 } from "../../lending/fixed.mjs";
import * as R from "../../replay/lib/rational.mjs";

export const MINIMUM_LIQUIDITY = 1_000n;
const need = (ok, code) => { if (!ok) throw new FixedError(code); };
const positive = (...xs) => { for (const x of xs) need(typeof x === "bigint" && x > 0n, "positive_amount_required"); };

/** What a swap pays out. A result of zero is a real answer: the input was too small. */
export function amountOut(amountIn, reserveIn, reserveOut) { positive(amountIn, reserveIn, reserveOut); const paid = u256(amountIn * 997n); return u256(paid * reserveOut) / u256(reserveIn * 1_000n + paid); }
/** The input that is enough for `out`. The added unit is part of the rule, also when the division is exact. */
export function amountIn(out, reserveIn, reserveOut) { positive(out, reserveIn, reserveOut); need(out < reserveOut, "insufficient_liquidity"); return u256(u256(reserveIn * out) * 1_000n) / ((reserveOut - out) * 997n) + 1n; }

export function isqrt(n) { need(typeof n === "bigint" && n >= 0n, "negative_square_root"); if (n < 2n) return n; let x = 1n << BigInt((n.toString(2).length + 1) >> 1); for (;;) { const y = (x + n / x) >> 1n; if (y >= x) return x; x = y; } }
/** Shares for a deposit. The first deposit locks a minimum for ever. */
export function mint({ a, b, supply }, inA, inB) {
  positive(inA, inB);
  if (supply === 0n) { const s = isqrt(u256(inA * inB)); need(s > MINIMUM_LIQUIDITY, "insufficient_liquidity_minted"); return { shares: s - MINIMUM_LIQUIDITY, pool: { a: a + inA, b: b + inB, supply: s } }; }
  const x = mulDiv(inA, supply, a, "floor"), y = mulDiv(inB, supply, b, "floor"), shares = x < y ? x : y; need(shares > 0n, "insufficient_liquidity_minted");
  return { shares, pool: { a: a + inA, b: b + inB, supply: supply + shares } };
}
export function burn({ a, b, supply }, shares) {
  positive(shares); need(shares <= supply, "more_than_supply"); const x = mulDiv(shares, a, supply, "floor"), y = mulDiv(shares, b, supply, "floor"); need(x > 0n && y > 0n, "insufficient_liquidity_burned");
  return { a: x, b: y, pool: { a: a - x, b: b - y, supply: supply - shares } };
}
/** How much worse than the pool's own price a swap is, in ppm, rounded down. The 0.3% fee is included. */
export function slippagePpm(amount, reserveIn, reserveOut) { const out = amountOut(amount, reserveIn, reserveOut); return 1_000_000n - R.ceil(R.rat(out * reserveIn * 1_000_000n, amount * reserveOut)); }
/**
 * A provider's holdings now against having kept the first amounts, as an exact
 * fraction. `price` is units of b for one unit of a, as a decimal string.
 */
export function againstHolding(first, now, price) { const p = R.parse(price), value = (x) => R.add(R.mul(R.rat(x.a), p), R.rat(x.b)), held = value(first); need(held.n > 0n, "nothing_held"); return R.toString(R.div(R.sub(value(now), held), held)); }
/** Shares that the protocol mints for itself: one sixth of the growth of sqrt(k) since `lastK`. See METHODS["amm-protocol-fee"]. */
export function protocolFeeShares({ a, b, supply }, lastK) {
  need(typeof lastK === "bigint" && lastK >= 0n, "last_k_required"); if (lastK === 0n) return 0n; const now = isqrt(u256(a * b)), then = isqrt(lastK);
  return now > then ? u256(supply * (now - then)) / (now * 5n + then) : 0n;
}
/**
 * Two values of all reserves at outside prices (any common scale). See METHODS["amm-reserve-value"].
 *   spot   what the reserves would fetch now. One large swap can raise it.
 *   fair   what they are worth once traders have moved the pool to those prices. Only k counts, so a swap cannot move it beyond its own fee.
 */
export function reserveValue({ a, b }, priceA, priceB) { positive(a, b, priceA, priceB); return { spot: a * priceA + b * priceB, fair: 2n * isqrt(a * b * priceA * priceB) }; }
/** Reserves once the pool's own price is `priceA` over `priceB`, without fees. Both are rounded down, so k is never overstated. */
export function reservesAt({ a, b }, priceA, priceB) { positive(a, b, priceA, priceB); return { a: isqrt((a * b * priceB) / priceA), b: isqrt((a * b * priceA) / priceB) }; }
