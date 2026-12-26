// The price at which a position becomes liquidatable, found on the integers
// that a contract compares, so no rounding is left out.
import { FixedError } from "./fixed.mjs";

/**
 * The highest price in [lowest, current] at which `liquidatable(price)` is true.
 * It holds only where a higher price can never make the position worse. Comet
 * and Morpho have that property. Aave up to v3.4 does not, because it cuts
 * the average threshold, so do not use this for those releases.
 *   { at: price }            liquidatable at this price, not one unit above
 *   { at: null }             not liquidatable at any price from `lowest` up
 *   { already: true }        liquidatable now
 * `lowest` is the lowest price that the contract accepts: 1 for Comet, which
 * refuses a price of 0, and 0 for Morpho Blue.
 */
export function liquidationPrice(liquidatable, current, { lowest = 1n } = {}) {
  if (typeof current !== "bigint" || current < 1n) throw new FixedError("missing_price");
  if (lowest !== 0n && lowest !== 1n) throw new FixedError("bad_lowest_price");
  if (liquidatable(current)) return { already: true };
  if (!liquidatable(lowest)) return { at: null };
  let low = lowest, high = current;
  while (high - low > 1n) { const mid = (low + high) / 2n; if (liquidatable(mid)) low = mid; else high = mid; }
  return { at: low };
}
/** The fall from `current` to `at` in millionths, rounded down, so it is never overstated. */
export const fallPpm = (current, at) => ((current - at) * 1_000_000n) / current;
