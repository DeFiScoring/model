// Stablecoins: a peg module with fees, and what a set of reserves can cover.
import { FixedError, WAD, mulDiv, u256 } from "../../lending/fixed.mjs";
import * as R from "../../replay/lib/rational.mjs";

const need = (ok, code) => { if (!ok) throw new FixedError(code); };
/** See METHODS["peg-module"]. Fees are fractions of 1e18. */
export function pegModule({ decimals, feeIn, feeOut, reserve }) {
  need(Number.isInteger(decimals) && decimals >= 0 && decimals <= 18, "bad_decimals"); need([feeIn, feeOut].every((f) => typeof f === "bigint" && f >= 0n && f <= WAD), "bad_fee"); need(typeof reserve === "bigint" && reserve >= 0n, "bad_reserve");
  const wad = (units) => { need(typeof units === "bigint" && units > 0n, "positive_amount_required"); return u256(units * 10n ** BigInt(18 - decimals)); };
  return {
    sell: (units) => { const x = wad(units), fee = mulDiv(x, feeIn, WAD, "floor"); return { paid: x - fee, fee, reserve: reserve + units }; },
    buy: (units) => { const x = wad(units), fee = mulDiv(x, feeOut, WAD, "floor"); need(units <= reserve, "reserve_exhausted"); return { cost: x + fee, fee, reserve: reserve - units }; },
  };
}

/**
 * reserves: [{ id, value, haircut, verified, liquid }], values and haircuts as decimal strings.
 * The ratio is a range as soon as one reserve is not verified. `liquid` is what can be paid at once.
 */
export function backing(reserves, liabilities) {
  const owed = R.parse(liabilities); need(owed.n > 0n, "liabilities_required"); need(new Set(reserves.map((r) => r.id)).size === reserves.length, "reserve_listed_twice");
  let low = R.ZERO, high = R.ZERO, liquid = R.ZERO; const unverified = [];
  for (const r of reserves) {
    const v = R.parse(r.value), h = R.parse(r.haircut); need(v.n >= 0n && h.n >= 0n && !R.lt(R.ONE, h), "bad_reserve"); need(typeof r.verified === "boolean" && typeof r.liquid === "boolean", "bad_reserve");
    const net = R.mul(v, R.sub(R.ONE, h)); high = R.add(high, net); if (r.verified) { low = R.add(low, net); if (r.liquid) liquid = R.add(liquid, net); } else unverified.push(r.id);
  }
  const s = (x) => R.toString(R.div(x, owed));
  return { ratio: { lower: s(low), upper: s(high), exact: unverified.length === 0 }, state: !R.lt(low, owed) ? "covered" : R.lt(high, owed) ? "short" : "unknown", liquid: R.toString(liquid), unverified };
}
/**
 * Redemptions at par, first come first served, until liquid reserves run out.
 * Illiquid reserves are sold at `fire_discount`. The loss falls on those who stay.
 */
export function redemptionRun({ supply, liquid, illiquid, fire_discount }, demand) {
  const [S, L, I, f, D] = [supply, liquid, illiquid, fire_discount, demand].map(R.parse); need([L, I, f].every((x) => x.n >= 0n) && S.n > 0n && !R.lt(R.ONE, f) && D.n >= 0n && !R.lt(S, D), "bad_run");
  const cash = R.min(D, L), wanted = R.sub(D, cash), price = R.sub(R.ONE, f), raised = R.min(wanted, R.mul(I, price)), sold = price.n === 0n ? R.ZERO : R.div(raised, price), paid = R.add(cash, raised), stay = R.sub(S, paid), left = R.add(R.sub(L, cash), R.sub(I, sold));
  return { paid: R.toString(paid), unpaid: R.toString(R.sub(D, paid)), sale_loss: R.toString(R.sub(sold, raised)), assets_left: R.toString(left), backing_of_the_rest: stay.n > 0n ? R.toString(R.div(left, stay)) : null };
}
