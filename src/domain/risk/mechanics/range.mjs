// What a position in a price range holds. See METHODS["range-position"].
// Prices are given as the stored square root of b per a, with 96 binary places.
// Swaps across ticks and fees inside the range are not modelled.
import { FixedError, mulDiv, u256 } from "../../lending/fixed.mjs";

export const Q96 = 1n << 96n;
const need = (ok, code) => { if (!ok) throw new FixedError(code); }, wide = (a, b, c) => u256((a * b) / c); // the source keeps the full product
/** Amounts that leave when the position is closed, rounded down. Below the range all of it is a, above the range all of it is b. */
export function holdings({ liquidity, lower, upper }, sqrtPrice) {
  need([liquidity, lower, upper, sqrtPrice].every((x) => typeof x === "bigint" && x >= 0n) && lower > 0n && sqrtPrice > 0n, "bad_range"); need(lower < upper && upper < 1n << 160n && liquidity < 1n << 128n, "bad_range");
  const at = sqrtPrice < lower ? lower : sqrtPrice > upper ? upper : sqrtPrice;
  return { a: at === upper ? 0n : wide(liquidity * Q96, upper - at, upper) / at, b: wide(liquidity, at - lower, Q96), active: sqrtPrice >= lower && sqrtPrice < upper };
}
/** Value in units of b at the pool's own price, rounded down. It has a highest point: above the range a provider no longer gains. */
export function valueInB(position, sqrtPrice) { const { a, b } = holdings(position, sqrtPrice); return mulDiv(mulDiv(a, sqrtPrice, Q96, "floor"), sqrtPrice, Q96, "floor") + b; }
