// Compound III (Comet) account and liquidation arithmetic, as a research reference.
//
// The rules were read from the contract source and written again from their
// arithmetic. No contract code is copied. Source: compound-finance/comet at
// f766f51583c23acc33b2a7824654ef2029a96804, CometWithExtendedAssetList.sol and
// CometCore.sol, read on 2026-12-25. A deployed market can run older code.
//
// Units: base and collateral amounts are integers in token units, `scale` is
// 10^decimals, prices have 8 decimals, factors and rates 18, indices 15.
// Rounding: every division rounds down, in debt too. Only a borrow principal
// that is made from a present value rounds up.
import { FixedError, WAD, mulDiv, u256 } from "./fixed.mjs";

export const INDEX_SCALE = 10n ** 15n, U64_MAX = (1n << 64n) - 1n;
export const METHOD = Object.freeze({
  id: "comet-account", protocol: "compound-v3", source: { repository: "https://github.com/compound-finance/comet", commit: "f766f51583c23acc33b2a7824654ef2029a96804", read_on: "2026-12-25" },
  units: "token units; prices 1e8; factors and per-second rates 1e18; indices 1e15", rounding: "down everywhere, except principal from a borrow balance (up)",
  assumptions: ["Prices come from the market's own feeds", "Only assets that the account has entered count", "isLiquidatable reads the stored index, absorb accrues first"],
});
const down = (a, b, c) => mulDiv(a, b, c, "floor");
const u64 = (x) => { if (u256(x) > U64_MAX) throw new FixedError("u64_overflow"); return x; };
const positive = (x, code) => { if (typeof x !== "bigint" || x <= 0n) throw new FixedError(code); return x; };

/** Utilization and per-second rates from the stored totals (1e18). */
export function rates({ supplyIndex, borrowIndex, supplyBase, borrowBase, supply, borrow }) {
  const supplied = down(supplyBase, supplyIndex, INDEX_SCALE), borrowed = down(borrowBase, borrowIndex, INDEX_SCALE);
  const utilization = supplied === 0n ? 0n : down(borrowed, WAD, supplied);
  const curve = ({ base, low, high, kink }) => u64(utilization <= kink ? base + down(low, utilization, WAD) : base + down(low, kink, WAD) + down(high, utilization - kink, WAD));
  return { utilization, supplyRate: curve(supply), borrowRate: curve(borrow) };
}
/** Interest is simple between two accruals and compounds at each one, so the accrual times are part of the input. */
export function accrue(market, seconds) {
  if (seconds < 0n) throw new FixedError("time_reversed");
  if (seconds === 0n) return market;
  const { supplyRate, borrowRate } = rates(market);
  return { ...market, supplyIndex: u64(market.supplyIndex + down(market.supplyIndex, supplyRate * seconds, WAD)), borrowIndex: u64(market.borrowIndex + down(market.borrowIndex, borrowRate * seconds, WAD)) };
}
export const debtOf = (principal, borrowIndex) => down(principal, borrowIndex, INDEX_SCALE);
export const principalOf = (debt, borrowIndex) => mulDiv(debt, INDEX_SCALE, borrowIndex, "ceil");

/**
 * The most base that can be borrowed on top of `debt`. Borrowing makes a new principal, which rounds up,
 * so the largest principal within the limit is found first. The market's smallest loan is not checked.
 */
function room(debt, borrowing, { price, scale }, borrowIndex) {
  const debtCap = ((borrowing + 1n) * scale - 1n) / price, principalCap = ((debtCap + 1n) * INDEX_SCALE - 1n) / borrowIndex, most = debtOf(principalCap, borrowIndex);
  return most > debt ? most - debt : 0n;
}

/**
 * account: { principal (borrowed, positive), borrowIndex, base: { price, scale }, assets: [{ balance, price, scale, borrowFactor, liquidateFactor, liquidationFactor }] }
 * An unread balance or price must stop the caller. It is refused here and never counted as zero.
 */
export function account({ principal, borrowIndex, base, assets }) {
  positive(base.price, "missing_price"); positive(base.scale, "bad_scale"); if (typeof borrowIndex !== "bigint" || borrowIndex < INDEX_SCALE || borrowIndex > U64_MAX) throw new FixedError("bad_index");
  if (typeof principal !== "bigint" || principal < 0n) throw new FixedError("bad_principal");
  const debt = debtOf(principal, borrowIndex), debtValue = down(debt, base.price, base.scale);
  let collateral = 0n, borrowing = 0n, liquidation = 0n;
  for (const a of assets) {
    if (typeof a.balance !== "bigint" || a.balance < 0n) throw new FixedError("missing_balance");
    if (a.balance === 0n) continue;
    if (!(a.borrowFactor <= a.liquidateFactor && a.liquidateFactor <= WAD && a.borrowFactor >= 0n)) throw new FixedError("bad_factor");
    const value = down(a.balance, positive(a.price, "missing_price"), positive(a.scale, "bad_scale"));
    collateral += value; borrowing += down(value, a.borrowFactor, WAD); liquidation += down(value, a.liquidateFactor, WAD);
  }
  return {
    debt, debtValue, collateral, borrowing, liquidation,
    liquidatable: principal > 0n && liquidation < debtValue, collateralized: principal === 0n || borrowing >= debtValue,
    // A ratio for display. The contract compares the two sums and has no health factor.
    health: debtValue === 0n ? null : { numerator: liquidation, denominator: debtValue },
    capacity: room(debt, borrowing, base, borrowIndex),
  };
}
/** What `absorb` does: all collateral is seized, and debt that it does not cover is left to the reserves. */
export function absorb(position) {
  if (!position.assets.every((x) => typeof x.liquidationFactor === "bigint" && x.liquidationFactor >= 0n && x.liquidationFactor <= WAD)) throw new FixedError("bad_factor");
  const a = account(position);
  if (!a.liquidatable) return { absorbed: false };
  const credit = position.assets.reduce((n, x) => n + (x.balance === 0n ? 0n : down(down(x.balance, x.price, x.scale), x.liquidationFactor, WAD)), 0n);
  const paid = down(credit, position.base.scale, position.base.price), left = paid - a.debt;
  return { absorbed: true, credit, supplied: left > 0n ? left : 0n, shortfall: left < 0n ? -left : 0n };
}
/** Collateral that the protocol sells for `amount` of base, with its store-front discount. */
export function quote({ amount, base, asset, storeFrontFactor }) {
  const discount = down(storeFrontFactor, WAD - asset.liquidationFactor, WAD), price = positive(down(asset.price, WAD - discount, WAD), "missing_price");
  return u256(u256(base.price * amount) * asset.scale) / price / base.scale;
}
