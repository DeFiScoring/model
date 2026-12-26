// Morpho Blue market arithmetic, as a research reference.
//
// The rules were read from the source and written again from their arithmetic.
// No contract code is copied. Source: the npm package @morpho-org/morpho-blue
// 1.0.0 (tarball SHA-256 876c5022282b50d66aa263d9341944ef04078a907190bdf75fd3a45260d57f06),
// Morpho.sol, SharesMathLib.sol and MathLib.sol, read on 2026-12-25.
//
// Units: assets in token units, shares as stored, rates per second and factors
// with 18 decimals. The oracle price is the loan-token value of one collateral
// unit with 36 decimals, plus loan decimals, minus collateral decimals.
// Rounding: debt up, collateral and limits down, so always for the protocol.
import { FixedError, WAD, mulDiv, u256 } from "./fixed.mjs";

export const PRICE_SCALE = 10n ** 36n, VIRTUAL_SHARES = 1_000_000n, VIRTUAL_ASSETS = 1n;
const CURSOR = (3n * WAD) / 10n, MAX_INCENTIVE = (115n * WAD) / 100n;
export const METHOD = Object.freeze({
  id: "morpho-market", protocol: "morpho-blue", source: { package: "@morpho-org/morpho-blue", version: "1.0.0", read_on: "2026-12-25" },
  units: "token units; price 1e36; factors and per-second rates 1e18", rounding: "debt and repayment up; collateral, limits and seizure down",
  assumptions: ["Interest accrues before every health check", "Each market stands alone", "The rate of the market's rate model is an input"],
});
const down = (a, b, c) => mulDiv(a, b, c, "floor"), up = (a, b, c) => mulDiv(a, b, c, "ceil");
export const toAssetsUp = (shares, m) => up(shares, m.borrowAssets + VIRTUAL_ASSETS, m.borrowShares + VIRTUAL_SHARES);
export const toAssetsDown = (shares, m) => down(shares, m.borrowAssets + VIRTUAL_ASSETS, m.borrowShares + VIRTUAL_SHARES);
export const toSharesUp = (assets, m) => up(assets, m.borrowShares + VIRTUAL_SHARES, m.borrowAssets + VIRTUAL_ASSETS);

/** Adds interest for whole seconds at one per-second rate: x + x^2/2 + x^3/6, each term rounded down. */
export function accrue(market, rate, seconds) {
  if (seconds < 0n) throw new FixedError("time_reversed");
  const x = u256(rate * seconds), second = down(x, x, 2n * WAD), interest = down(market.borrowAssets, x + second + down(second, x, 3n * WAD), WAD);
  return { ...market, borrowAssets: market.borrowAssets + interest };
}
/** position: { shares, collateral }. The market must already be accrued to the moment of the question. */
export function position({ shares, collateral }, market, price) {
  if (![shares, collateral].every((x) => typeof x === "bigint" && x >= 0n)) throw new FixedError("missing_balance");
  // Zero is an answer that the contract accepts: the collateral is then worth nothing.
  if (typeof price !== "bigint" || price < 0n) throw new FixedError("missing_price");
  if (!(market.lltv > 0n && market.lltv < WAD)) throw new FixedError("bad_factor");
  const debt = toAssetsUp(shares, market), value = down(collateral, price, PRICE_SCALE), limit = down(value, market.lltv, WAD);
  return { debt, value, limit, liquidatable: shares > 0n && limit < debt, health: debt === 0n ? null : { numerator: limit, denominator: debt }, capacity: limit > debt ? limit - debt : 0n };
}
export function incentive(lltv) { const x = down(WAD, WAD, WAD - down(CURSOR, WAD - lltv, WAD)); return x < MAX_INCENTIVE ? x : MAX_INCENTIVE; }

/** One liquidation call, by collateral to seize or by shares to repay. Exactly one must be above zero. */
export function liquidate({ shares, collateral }, market, price, { seize = 0n, repayShares = 0n }) {
  if ((seize === 0n) === (repayShares === 0n) || seize < 0n || repayShares < 0n) throw new FixedError("one_amount_required");
  if (shares > market.borrowShares) throw new FixedError("inconsistent_market"); // a position is a part of its market
  if (!position({ shares, collateral }, market, price).liquidatable) return { liquidated: false };
  const factor = incentive(market.lltv);
  if (seize > 0n) repayShares = toSharesUp(up(up(seize, price, PRICE_SCALE), WAD, factor), market);
  else seize = down(down(toAssetsDown(repayShares, market), factor, WAD), PRICE_SCALE, price);
  const repaid = toAssetsUp(repayShares, market);
  if (repayShares > shares || seize > collateral) throw new FixedError("exceeds_position");
  const after = { ...market, borrowShares: market.borrowShares - repayShares, borrowAssets: market.borrowAssets > repaid ? market.borrowAssets - repaid : 0n };
  let left = shares - repayShares, badDebt = 0n;
  // Debt that remains when no collateral is left is taken from the suppliers.
  if (collateral === seize) { const owed = toAssetsUp(left, after); badDebt = owed < after.borrowAssets ? owed : after.borrowAssets; after.borrowAssets -= badDebt; after.borrowShares -= left; left = 0n; }
  return { liquidated: true, seized: seize, repaid, repaidShares: repayShares, badDebt, shares: left, collateral: collateral - seize, market: after };
}
