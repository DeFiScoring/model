// Ratios of one position or portfolio. Exact fractions, no rounding unless a
// raw token amount comes out. See METHODS["portfolio-ratios"].
import { refusal } from "../../replay/lib/refuse.mjs";
import * as R from "../../replay/lib/rational.mjs";
import { compare } from "../../replay/lib/canonical.mjs";

const need = (ok, code) => { if (!ok) throw new RangeError(code); };
/** { units: bigint, decimals, price: bigint, price_decimals } to an exact value in the quote currency. */
export function valueOf(x) {
  need(typeof x.units === "bigint" && x.units >= 0n && typeof x.price === "bigint" && x.price > 0n, "units_and_price_required"); need([x.decimals, x.price_decimals].every((d) => Number.isInteger(d) && d >= 0 && d <= 77), "decimals_required");
  return R.rat(x.units * x.price, 10n ** BigInt(x.decimals + x.price_decimals));
}
/** Loan to value. Debt without collateral has no ratio, and that is not zero. */
export function loanToValue(collateral, debts) {
  const c = R.sum(collateral.map(valueOf)), d = R.sum(debts.map(valueOf)); if (c.n === 0n) return { state: d.n === 0n ? "empty" : "debt_without_collateral", ratio: null, collateral: "0", debt: R.toString(d) };
  return { state: R.lt(c, d) ? "under_water" : "ok", ratio: R.toString(R.div(d, c)), collateral: R.toString(c), debt: R.toString(d) };
}
/** Raw units of `asset` that can still be borrowed. Each collateral carries `factor`, a fraction as a string. */
export function borrowCapacity(collateral, debts, asset) {
  valueOf({ ...asset, units: 0n }); // refuses a price or decimals that cannot be
  const room = R.sub(R.sum(collateral.map((x) => { const f = R.parse(x.factor); need(f.n >= 0n && !R.lt(R.ONE, f), "factor_between_0_and_1"); return R.mul(valueOf(x), f); })), R.sum(debts.map(valueOf)));
  if (room.n <= 0n) return 0n; return R.floor(R.div(R.mul(room, R.rat(10n ** BigInt(asset.decimals))), R.rat(asset.price, 10n ** BigInt(asset.price_decimals))));
}
/**
 * Loss when several assets fall for one reason. positions: [{ id, value, factors: { factor: sensitivity } }],
 * shocks: { factor: fraction lost }. Dependence is stated by the factors and not estimated.
 * `largest_factor_alone` is the loss when only the worst factor happens.
 */
export function factorLoss(positions, shocks) {
  const names = Object.keys(shocks).sort(compare), size = Object.fromEntries(names.map((f) => { const s = R.parse(shocks[f]); need(s.n >= 0n && !R.lt(R.ONE, s), "shock_between_0_and_1"); return [f, s]; }));
  const lossWith = (fs) => positions.map((p) => { const v = R.parse(p.value); need(v.n >= 0n, "negative_value"); for (const k of Object.keys(p.factors)) if (!names.includes(k)) throw refusal(RangeError, "factor_without_shock", k); const part = R.sum(fs.filter((f) => Object.hasOwn(p.factors, f)).map((f) => R.mul(R.parse(p.factors[f]), size[f]))); return { id: p.id, loss: R.mul(v, R.max(R.ZERO, R.min(R.ONE, part))) }; });
  const all = lossWith(names), total = R.sum(all.map((x) => x.loss)), each = names.map((f) => [f, R.sum(lossWith([f]).map((x) => x.loss))]);
  return { total: R.toString(total), by_position: Object.fromEntries(all.map((x) => [x.id, R.toString(x.loss)])), by_factor_alone: Object.fromEntries(each.map(([f, x]) => [f, R.toString(x)])), largest_factor_alone: each.length ? R.toString(each.map(([, x]) => x).reduce(R.max)) : "0" };
}
