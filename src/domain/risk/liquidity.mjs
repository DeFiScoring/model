// Executable depth in exact arithmetic. A quote says nothing about size, so
// each result is what the recorded depth can absorb and what it cannot.
import * as R from "../replay/lib/rational.mjs";

const num = (x) => (typeof x === "string" ? R.parse(x) : x);
export const parseBook = (levels) => levels.map((l) => ({ price: num(l.price), size: num(l.size) })).filter((l) => l.size.n > 0n).sort((a, b) => R.cmp(b.price, a.price));

/** Sell `quantity` into bids at or above `limit`. Returns new levels; the input is unchanged. */
export function takeBids(book, quantity, limit = R.ZERO) {
  let left = quantity, proceeds = R.ZERO; const rest = [];
  for (const l of book) {
    const take = left.n > 0n && R.cmp(l.price, limit) >= 0 ? R.min(left, l.size) : R.ZERO;
    left = R.sub(left, take); proceeds = R.add(proceeds, R.mul(take, l.price));
    if (R.lt(take, l.size)) rest.push({ price: l.price, size: R.sub(l.size, take) });
  }
  return { filled: R.sub(quantity, left), unfilled: left, proceeds, rest };
}

export function executable(levels, { quantity, reference, limit = "0" }) {
  const q = R.parse(quantity), ref = R.parse(reference), book = parseBook(levels);
  if (q.n <= 0n || ref.n <= 0n || book.some((l) => l.price.n <= 0n) || levels.some((l) => R.parse(l.size).n < 0n)) throw new RangeError("positive_inputs_required");
  const t = takeBids(book, q, R.parse(limit)), any = t.filled.n > 0n;
  return { state: !book.length ? "no_depth_recorded" : t.unfilled.n > 0n ? "partial" : "full", unit: "quote currency per unit", filled: R.toString(t.filled), unfilled: R.toString(t.unfilled), proceeds: R.toString(t.proceeds),
    average_price: any ? R.toString(R.div(t.proceeds, t.filled)) : null, slippage: any ? R.toString(R.sub(R.ONE, R.div(R.div(t.proceeds, t.filled), ref))) : null, slippage_covers: "the filled quantity only",
    baseline: { name: "whole quantity at the reference price", proceeds: R.toString(R.mul(q, ref)), overstated_by: R.toString(R.sub(R.mul(q, ref), t.proceeds)) } };
}

/** Exact-input swap on a constant-product pool. Fee is taken from the input. */
export function constantProductOut({ reserveIn, reserveOut, amountIn, fee }) {
  const [x, y, dx, f] = [reserveIn, reserveOut, amountIn, fee].map(R.parse);
  if (x.n <= 0n || y.n <= 0n || dx.n <= 0n || f.n < 0n || !R.lt(f, R.ONE)) throw new RangeError("positive_inputs_required");
  const eff = R.mul(dx, R.sub(R.ONE, f)), out = R.div(R.mul(y, eff), R.add(x, eff)), spot = R.div(y, x);
  return { amount_out: R.toString(out), slippage: R.toString(R.sub(R.ONE, R.div(R.div(out, dx), spot))) };
}
