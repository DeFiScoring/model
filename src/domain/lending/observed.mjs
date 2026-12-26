// What can still be said about a Compound III or Morpho Blue position when some
// reads failed. comet.mjs and morpho.mjs refuse an unread value. This module
// keeps it unread, and gives a verdict only where no possible value of it
// could change that verdict.
//
// A reading is { status: "observed", value: bigint, block, updated_at? } or
// { status: "failed", reason }. Every value of one position must come from one
// block: an index of one block with a balance of another describes no state
// that ever existed. `updated_at` (seconds) is the time that a price states.
//
// Two verdicts are given, because they answer different questions:
//   contract  with the price that the contract reads. Neither contract checks its age.
//   current   the same, but a price that is too old counts as unread.
import { FixedError, WAD, mulDiv } from "./fixed.mjs";
import * as comet from "./comet.mjs";
import * as blue from "./morpho.mjs";
import * as R from "../replay/lib/rational.mjs";
import { compare } from "../replay/lib/canonical.mjs";

const need = (ok, code) => { if (!ok) throw new FixedError(code); }, time = (x) => Number.isSafeInteger(x) && x >= 0;
const U64_MAX = comet.U64_MAX;

/** Why a reading cannot be used, or null. A stale price is the only one that still carries a value. */
export function readingProblem(r, ctx, { price = false, zero = false } = {}) {
  if (!r || typeof r !== "object") return "missing";
  if (r.status !== "observed") return typeof r.reason === "string" && r.reason ? r.reason : "missing";
  if (typeof r.value !== "bigint") return "malformed";
  if (r.block !== ctx.block) return "other_block";
  if (r.value < 0n || (price && !zero && r.value === 0n)) return "not_positive";
  if (!price) return null;
  if (!time(r.updated_at)) return "malformed";
  return r.updated_at > ctx.as_of ? "future" : ctx.as_of - r.updated_at > ctx.max_price_age ? "stale" : null;
}
function reader(ctx) {
  need(Number.isSafeInteger(ctx?.block) && ctx.block >= 0 && time(ctx.as_of) && time(ctx.max_price_age), "context_required"); const unread = [];
  return { unread, take: (field, r, o) => { const why = readingProblem(r, ctx, o); if (why) unread.push({ field, reason: why }); const usable = why === null || why === "stale"; return { contract: usable ? r.value : null, current: why === null ? r.value : null }; } };
}
const ratio = (n, d) => (n === null || d === null || d === 0n ? null : R.toString(R.rat(n, d)));
/** debt and limit as [lowest, highest possible], null for no end. The position is liquidatable when limit < debt. */
const judge = ({ debt: [d0, d1], limit: [l0, l1] }) => ({ liquidatable: d1 !== null && l0 >= d1 ? false : l1 !== null && l1 < d0 ? true : null, health: { lower: ratio(l0, d1), upper: ratio(l1, d0) } });
const NO_DEBT = { liquidatable: false, health: { lower: null, upper: null } };
const report = (id, method, unread, contract, current) => Object.freeze({ id, method, state: unread.length ? "partial" : "complete", unread: unread.sort((a, b) => compare(a.field, b.field)), contract, current });

/**
 * position: { id, principal, borrow_index, base: { price, scale }, assets: [{ id, balance, price, scale, liquidateFactor }], assets_listed }
 * principal, borrow_index, balance and price are readings. Scales and factors are configuration.
 * `assets_listed` is false when the list of entered assets could not be read, so more collateral can exist.
 */
export function cometPosition(p, ctx) {
  need(typeof p.assets_listed === "boolean", "assets_listed_required"); need(new Set(p.assets.map((a) => a.id)).size === p.assets.length, "asset_listed_twice");
  const { unread, take } = reader(ctx), principal = take("principal", p.principal), index = take("borrow_index", p.borrow_index), base = take("base.price", p.base.price, { price: true });
  const assets = p.assets.map((a) => { need(typeof a.scale === "bigint" && a.scale > 0n, "bad_scale"); need(typeof a.liquidateFactor === "bigint" && a.liquidateFactor >= 0n && a.liquidateFactor <= WAD, "bad_factor"); const balance = take(`${a.id}.balance`, a.balance), empty = balance.current === 0n; return { ...a, balance, price: empty ? { contract: null, current: null } : take(`${a.id}.price`, a.price, { price: true }), empty }; });
  if (!p.assets_listed) unread.push({ field: "assets", reason: "list_not_read" });
  if (index.current !== null) need(index.current >= comet.INDEX_SCALE && index.current <= U64_MAX, "bad_index"); need(typeof p.base.scale === "bigint" && p.base.scale > 0n, "bad_scale");
  const verdict = (k) => {
    if (principal[k] === 0n) return NO_DEBT;
    // The index starts at one, only grows and is stored in 64 bits. A price is at least one unit.
    const owed = (i, price) => mulDiv(comet.debtOf(principal[k], i), price, p.base.scale, "floor");
    const debt = principal[k] === null ? [0n, null] : [owed(index[k] ?? comet.INDEX_SCALE, base[k] ?? 1n), base[k] === null ? null : owed(index[k] ?? U64_MAX, base[k])];
    let least = 0n, open = !p.assets_listed;
    for (const a of assets) { if (a.empty || a.liquidateFactor === 0n) continue; if (a.balance[k] === null || a.price[k] === null) open = true; if (a.balance[k] !== null) least += mulDiv(mulDiv(a.balance[k], a.price[k] ?? 1n, a.scale, "floor"), a.liquidateFactor, WAD, "floor"); }
    return judge({ debt, limit: [least, open ? null : least] });
  };
  return report(p.id, comet.METHOD.id, unread, verdict("contract"), verdict("current"));
}

/**
 * position: { id, shares, collateral, price, lltv, market: { borrowAssets, borrowShares, last_update, rate } }, all readings but lltv.
 * The four market values come from one call, so no bound is drawn from three of them.
 * Interest runs from last_update to ctx.as_of. Without the rate the debt has a lowest value and no highest one.
 */
export function morphoPosition(p, ctx) {
  need(typeof p.lltv === "bigint" && p.lltv > 0n && p.lltv < WAD, "bad_factor");
  const { unread, take } = reader(ctx), m = p.market, shares = take("shares", p.shares), collateral = take("collateral", p.collateral), assets = take("market.borrowAssets", m.borrowAssets), all = take("market.borrowShares", m.borrowShares), last = take("market.last_update", m.last_update), rate = take("market.rate", m.rate), price = take("price", p.price, { price: true, zero: true });
  if (last.current !== null) need(last.current <= BigInt(ctx.as_of), "time_reversed");
  const verdict = (k) => {
    if (shares[k] === 0n) return NO_DEBT;
    const backed = (at) => mulDiv(mulDiv(collateral[k], at, blue.PRICE_SCALE, "floor"), p.lltv, WAD, "floor"), limit = collateral[k] === null ? [0n, price[k] === 0n ? 0n : null] : [backed(price[k] ?? 0n), price[k] === null && collateral[k] !== 0n ? null : backed(price[k] ?? 0n)]; // the contract accepts a price of zero, so an unread one can be zero
    // Any share above zero is a debt of at least one unit, because debt rounds up.
    let debt = [shares[k] === null ? 0n : 1n, null];
    if (shares[k] !== null && assets[k] !== null && all[k] !== null) {
      const stored = { borrowAssets: assets[k], borrowShares: all[k] }, seconds = last[k] === null ? null : BigInt(ctx.as_of) - last[k], exact = seconds === 0n || rate[k] === 0n ? stored : seconds !== null && rate[k] !== null ? blue.accrue(stored, rate[k], seconds) : null;
      debt = [blue.toAssetsUp(shares[k], exact ?? stored), exact && blue.toAssetsUp(shares[k], exact)];
    }
    return judge({ debt, limit });
  };
  return report(p.id, blue.METHOD.id, unread, verdict("contract"), verdict("current"));
}

/**
 * Several positions of one owner. They are never pooled: each market is liquidated alone.
 * `searched` lists every place that was asked for positions, [{ id, complete }]. One that was not
 * answered can hold a position that nobody has seen, so "no_breach" is then impossible.
 */
export function positions(list, searched, which = "current") {
  need(["contract", "current"].includes(which), "unknown_verdict"); need(new Set(list.map((p) => p.id)).size === list.length, "position_listed_twice"); need(searched.length > 0 && searched.every((s) => typeof s.complete === "boolean"), "search_result_required");
  const ids = (v) => list.filter((p) => p[which].liquidatable === v).map((p) => p.id).sort(compare), breached = ids(true), undetermined = ids(null), unanswered = searched.filter((s) => !s.complete).map((s) => s.id).sort(compare);
  const lows = list.filter((p) => p[which].liquidatable !== false || p[which].health.lower !== null).map((p) => p[which].health), exact = unanswered.length === 0 && lows.every((h) => h.lower !== null && h.lower === h.upper);
  const highest = lows.map((h) => h.upper).filter((x) => x !== null).map(R.parse); // the lowest health factor is at most this
  return { state: breached.length ? "breach" : undetermined.length || unanswered.length ? "undetermined" : "no_breach", breached, undetermined, unanswered, lowest_health: { exact: exact && lows.length ? R.toString(highest.reduce(R.min)) : null, at_most: highest.length ? R.toString(highest.reduce(R.min)) : null }, pooled_health: null };
}
/** The change between two portfolio results. Two partial results are never subtracted: a read that failed would look like a move. */
export function change(before, after) {
  const [a, b] = [before.lowest_health.exact, after.lowest_health.exact]; if (a === null || b === null) return { state: "not_comparable", reason: a === null ? "earlier_not_exact" : "later_not_exact", by: null };
  return { state: "comparable", reason: null, by: R.toString(R.sub(R.parse(b), R.parse(a))) };
}
