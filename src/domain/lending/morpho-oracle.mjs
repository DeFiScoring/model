// The price that a Morpho Blue market gets from its usual oracle, composed of
// up to four feeds and two vault rates. Read from the source and written again
// from its arithmetic: morpho-org/morpho-blue-oracles at
// faf932e42ede1d466226be9539f20ecc5b273e33, MorphoChainlinkOracleV2.sol, read
// on 2026-12-26. A market can name any other oracle, so the caller must know
// that this one is used.
import { FixedError, mulDiv, u256 } from "./fixed.mjs";
import * as R from "../replay/lib/rational.mjs";

const need = (ok, code) => { if (!ok) throw new FixedError(code); };
const NONE = { sample: 1n, assets: 1n };
/**
 * side: { decimals, feeds: [{ answer, decimals }] (at most two), vault: { sample, assets } | null }
 * `assets` is what the vault gives for `sample` shares. An absent feed counts as one.
 */
function parts(side) {
  need(Number.isInteger(side.decimals) && side.decimals >= 0 && side.decimals <= 77, "bad_decimals"); need(side.feeds.length <= 2, "at_most_two_feeds"); const v = side.vault ?? NONE; need(typeof v.sample === "bigint" && v.sample > 0n && typeof v.assets === "bigint" && v.assets >= 0n, "bad_vault_rate");
  for (const f of side.feeds) { need(Number.isInteger(f.decimals) && f.decimals >= 0 && f.decimals <= 77, "bad_decimals"); need(typeof f.answer === "bigint" && f.answer >= 0n, "negative_answer"); }
  return { v, digits: side.feeds.reduce((n, f) => n + f.decimals, 0), product: u256(side.feeds.reduce((n, f) => u256(n * f.answer), v.assets)) };
}
/** { price, scale_factor, exact, lost_ppb }: the stored integer, the exact price as a fraction, and what the two divisions cut, in parts per billion rounded up. */
export function oraclePrice(base, quote) {
  const b = parts(base), q = parts(quote), power = 36 + quote.decimals + q.digits - base.decimals - b.digits; need(power >= 0, "scale_below_one"); need(q.product > 0n, "quote_is_zero");
  // The last division keeps the full product, so only its result must fit in 256 bits.
  const factor = mulDiv(10n ** BigInt(power), q.v.sample, b.v.sample, "floor"), price = u256((factor * b.product) / q.product), exact = R.rat(10n ** BigInt(power) * q.v.sample * b.product, b.v.sample * q.product);
  // A price of zero is a real answer of this contract. It makes every debt liquidatable.
  return { price, scale_factor: factor, exact: R.toString(exact), lost_ppb: exact.n === 0n ? 0n : R.ceil(R.mul(R.div(R.sub(exact, R.rat(price)), exact), R.rat(1_000_000_000n))) };
}
