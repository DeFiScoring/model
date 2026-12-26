// Nine stresses on one invented lending system. Each gives a range over its
// stated parameters. There is no probability, no score and no real market here:
// the system and every parameter range were chosen, not measured.
import { refusal } from "../replay/lib/refuse.mjs";
import * as R from "../replay/lib/rational.mjs";
import { compare, deepFreeze, digest } from "../replay/lib/canonical.mjs";
import { cascade } from "./cascade.mjs";
import { clear } from "./contagion.mjs";
import { delayEffect } from "./mechanics/oracle.mjs";
import { redemptionRun } from "./mechanics/stablecoin.mjs";

const P = (x) => R.parse(x), S = R.toString, frac = (n, d) => S(R.rat(BigInt(n), BigInt(d))), ACCOUNTS = 24;
/** Bids 1% apart below the price, `size` units at each of `levels` levels. */
const book = (price, size, levels) => Array.from({ length: levels }, (_, i) => ({ price: S(R.mul(P(price), R.rat(BigInt(99 - i), 100n))), size }));
/**
 * 24 borrowers with debts from 41% to 87% of their collateral at a threshold of
 * 80% or 90%. Those that could be liquidated at the start are left out. `largest` is the part of all collateral that the first one holds.
 */
export function system({ largest = "1/24", stable_oracle = "frozen", depth = "16" } = {}) {
  const total = R.rat(2_400n), big = R.mul(total, P(largest)), rest = R.div(R.sub(total, big), R.rat(BigInt(ACCOUNTS - 1)));
  const assets = { ether: { price: "2000", oracle: "ether-feed", bids: book("2000", depth, 60) }, receipt: { price: "2200", oracle: "receipt-feed", bids: book("2200", depth, 45) }, stable: { price: "1", oracle: "stable-feed", bids: book("1", "40000", 70) } };
  const accounts = Array.from({ length: ACCOUNTS }, (_, i) => {
    const asset = ["ether", "receipt", "stable"][i % 3], value = R.mul(i === 0 ? big : rest, R.rat(1_000n)), ltv = R.rat(BigInt(41 + 2 * ((i * 7) % ACCOUNTS)), 100n);
    return { id: `a${String(i).padStart(2, "0")}`, collateral: { [asset]: { quantity: S(R.div(value, P(assets[asset].price))), threshold: asset === "stable" ? "0.9" : "0.8" } }, debt: S(R.mul(value, i === 0 ? R.rat(79n, 100n) : ltv)) };
  }).filter((a) => R.lt(P(a.debt), R.mul(R.mul(P(Object.values(a.collateral)[0].quantity), P(assets[Object.keys(a.collateral)[0]].price)), P(Object.values(a.collateral)[0].threshold))));
  return { assets, oracles: { "ether-feed": "live", "receipt-feed": "live", "stable-feed": stable_oracle }, accounts, shock: { prices: {}, depth_lost: "0" }, close_factor: "0.5", bonus: "0.05", liquidations_paused: false, max_rounds: 60, min_repay: "10" };
}
const run = (over, base = {}) => { const s = system(base); return cascade({ ...s, ...over, oracles: { ...s.oracles, ...over.oracles } }); };
const crypto = (fall) => ({ ether: fall, receipt: fall }), bad = (r) => r.shortfall.value ?? (r.state === "settled" ? { at_most: r.shortfall.bounds.upper } : null);
const value = (a, prices) => R.sum(Object.entries(a.collateral).map(([k, c]) => R.mul(P(c.quantity), prices[k])));

/** Six lenders that also owe each other and outsiders. The first two supply most of the lending pool. */
function lenders(loss) {
  const names = ["l1", "l2", "l3", "l4", "l5", "l6"], claim = [600, 300, 150, 90, 60, 0].map((x) => R.rat(BigInt(x) * 1_000n)), other = [260, 180, 160, 140, 120, 200].map((x) => R.rat(BigInt(x) * 1_000n));
  return { nodes: [...names, "out"], assets: { out: "0", ...Object.fromEntries(names.map((n, i) => [n, S(R.add(other[i], R.mul(claim[i], R.sub(R.ONE, loss))))])) }, owes: [["l1", "l3", 420], ["l1", "out", 380], ["l2", "l4", 220], ["l2", "out", 230], ["l3", "l5", 400], ["l3", "l6", 270], ["l4", "l6", 380], ["l5", "l6", 520], ["l6", "out", 1_100]].map(([from, to, x]) => ({ id: `${from}-${to}`, from, to, amount: `${x}000` })) };
}
const spread = (loss) => { const c = clear(lenders(loss)); if (c.state !== "cleared") return null; const hit = c.defaults.filter((d) => d.cause === "contagion"); return { unpaid: S(R.sum(c.defaults.map((d) => P(d.unpaid)))), by_contagion: S(R.sum(hit.map((d) => P(d.unpaid)))), defaults: c.defaults.map((d) => d.node).sort(compare) }; };

const FEEDS = [["ether-feed", "up.one"], ["receipt-feed", "up.one"], ["stable-feed", "up.two"]];
/** id: { asks, unit, ranges [low, base, high], metric, assumptions }. A metric gives a value, { at_most } where only a range is known, or null. */
export const STRESSES = deepFreeze({
  collateral_price: { asks: "Debt left without backing when crypto collateral falls", ranges: { fall: ["0.1", "0.25", "0.45"], depth_lost: ["0", "0.3", "0.7"] }, metric: ({ fall, depth_lost }) => bad(run({ shock: { prices: crypto(fall), depth_lost } })), assumptions: ["ether and the receipt fall together", "feeds follow the market at once"] },
  liquidity: { asks: "Eligible debt that liquidators could not repay", ranges: { depth_lost: ["0", "0.5", "0.95"], fall: ["0.15", "0.25", "0.35"] }, metric: ({ fall, depth_lost }) => run({ shock: { prices: crypto(fall), depth_lost } }).debt.still_eligible, assumptions: ["lost depth does not come back"] },
  stablecoin_depeg: { asks: "Debt left without backing when a feed keeps a stablecoin at one", ranges: { fall: ["0.02", "0.12", "0.3"], depth_lost: ["0", "0.5", "0.9"] }, metric: ({ fall, depth_lost }) => bad(run({ shock: { prices: { stable: fall }, depth_lost } })), assumptions: ["the feed reports one throughout", "nobody repays or adds collateral"] },
  stablecoin_run: { asks: "Backing of each coin that is not redeemed", ranges: { demand: ["5", "35", "80"], discount: ["0.02", "0.1", "0.3"] }, metric: ({ demand, discount }) => redemptionRun({ supply: "100", liquid: "25", illiquid: "76", fire_discount: discount }, demand).backing_of_the_rest, assumptions: ["first come, first served, at par", "illiquid reserves are sold at one discount"] },
  oracle_delay: { asks: "Debt that should be liquidated and that the late price hides", ranges: { fall: ["0.05", "0.2", "0.4"], passed_on: ["0", "0.3", "0.9"] }, metric: ({ fall, passed_on }) => {
    const s = system(), at = (cut) => Object.fromEntries(Object.entries(s.assets).map(([k, a]) => [k, R.mul(P(a.price), R.sub(R.ONE, k === "stable" ? R.ZERO : cut))])), eligible = (a, p) => R.lt(R.mul(value(a, p), P(Object.values(a.collateral)[0].threshold)), P(a.debt)), hidden = new Set(delayEffect(s.accounts, eligible, { market: at(P(fall)), seen: at(R.mul(P(fall), P(passed_on))) }).hidden);
    return S(R.sum(s.accounts.filter((a) => hidden.has(a.id)).map((a) => P(a.debt))));
  }, assumptions: ["one moment in time", "`passed_on` is the part of the fall that the feed has shown"] },
  borrowing_rate: { asks: "Debt that becomes eligible through interest alone", ranges: { yearly_rate: ["0.03", "0.2", "1.5"], days: ["1", "14", "60"] }, metric: ({ yearly_rate, days }) => { const g = R.add(R.ONE, R.div(R.mul(P(yearly_rate), P(days)), R.rat(365n))), s = system(); return cascade({ ...s, accounts: s.accounts.map((a) => ({ ...a, debt: S(R.mul(P(a.debt), g)) })), liquidations_paused: true }).debt.eligible_at_shock; }, assumptions: ["simple interest at one rate", "prices do not move", "nobody repays"] },
  shared_protocol: { asks: "Payments missed among lenders after one pool loses money", ranges: { pool_loss: ["0.02", "0.2", "0.6"] }, metric: ({ pool_loss }) => spread(P(pool_loss))?.unpaid ?? null, assumptions: ["six lenders, fixed debts", "one clearing date and no default costs"] },
  provider_failure: { asks: "Debt left without backing when feed upstreams stop during a fall", ranges: { failed_upstreams: ["0", "1", "2"], fall: ["0.1", "0.25", "0.4"] }, integer: ["failed_upstreams"], metric: ({ failed_upstreams, fall }) => { const down = new Set(["up.one", "up.two"].slice(0, Number(failed_upstreams))); return bad(run({ shock: { prices: { ...crypto(fall), stable: S(R.div(P(fall), R.rat(4n))) }, depth_lost: "0.3" }, oracles: Object.fromEntries(FEEDS.map(([f, up]) => [f, down.has(up) ? "frozen" : "live"])) })); }, assumptions: ["a failed feed keeps its last price", "two crypto feeds share one upstream", "the stablecoin falls a quarter as far"] },
  concentration: { asks: "Debt left without backing as one borrower holds more of the collateral", ranges: { largest: ["0.05", "0.25", "0.6"], fall: ["0.05", "0.15", "0.3"] }, metric: ({ largest, fall }) => bad(run({ shock: { prices: crypto(fall), depth_lost: "0.3" } }, { largest })), assumptions: ["total collateral and total bids stay the same"] },
});

/** Where the bids are too thin or absent, the shortfall is a range. The upper end is used, and such points are counted. */
const upper = (v) => (v !== null && typeof v === "object" ? v.at_most : v);
/** The same metric on an even grid between low and high. It finds extremes inside the range, which corners miss. */
function grid(stress, points) {
  const names = Object.keys(stress.ranges).sort(compare), axis = names.map((n) => { const [a, , b] = stress.ranges[n].map(P); if (stress.integer?.includes(n)) return Array.from({ length: Number(R.floor(R.sub(b, a))) + 1 }, (_, i) => S(R.add(a, R.rat(BigInt(i))))); return Array.from({ length: points }, (_, i) => S(R.add(a, R.mul(R.sub(b, a), R.parse(frac(i, points - 1)))))); });
  const cells = axis.reduce((rows, xs) => rows.flatMap((r) => xs.map((x) => [...r, x])), [[]]).map((r) => ({ at: Object.fromEntries(names.map((n, i) => [n, r[i]])) }));
  for (const c of cells) { const v = stress.metric(c.at); c.value = upper(v); c.only_a_range = v !== null && typeof v === "object"; } return cells;
}
/** One stress with its range, what drives it, and what is not known. */
export function assessStress(id, { points = 5 } = {}) {
  if (!Object.hasOwn(STRESSES, id)) throw refusal(RangeError, "unknown_stress", id); if (!Number.isSafeInteger(points) || points < 2 || points > 9) throw new RangeError("two_to_nine_points");
  const x = STRESSES[id], s = sensitivity((v) => upper(x.metric(v)), x.ranges), cells = grid(x, points), known = cells.filter((c) => c.value !== null), pick = (better) => known.reduce((a, c) => (a === null || better(R.cmp(P(c.value), P(a.value))) ? c : a), null), least = pick((c) => c < 0), most = pick((c) => c > 0), inner = (c) => c && !Object.entries(c.at).every(([n, v]) => [x.ranges[n][0], x.ranges[n][2]].some((e) => R.eq(P(e), P(v))));
  const outside = most !== null && s.corners.highest !== null && (R.lt(P(s.corners.highest), P(most.value)) || R.lt(P(least.value), P(s.corners.lowest)));
  return deepFreeze({
    schema: "dsi-stress/1", stress: id, evidence_class: "hypothesis", asks: x.asks, unit: id === "stablecoin_run" ? "units of backing for each coin" : "quote currency", base: s.base, ranges: x.ranges,
    range: { lowest: least, highest: most, evaluated: cells.length, without_number: cells.length - known.length, upper_end_of_a_range: cells.filter((c) => c.only_a_range).length }, strongest: s.single[0].parameter, single: s.single, corners_missed_an_extreme: outside && Boolean(inner(most) || inner(least)),
    uncertainty: { probability: null, reason: "Synthetic system and chosen ranges. How likely any point is was not estimated.", not_covered: ["values between the evaluated points", "behaviour outside the ranges", "parameters that are not listed"] }, assumptions: x.assumptions, input_digest: digest({ id, ranges: x.ranges, points, system: system() }),
  });
}

/** One shock followed through the system: price, liquidations, pool loss, missed payments. */
export function transmission({ fall, depth_lost, pool }) {
  const r = run({ shock: { prices: crypto(fall), depth_lost } }), size = P(pool); if (size.n <= 0n) throw new RangeError("pool_size_required");
  const through = (short) => { const loss = R.min(R.ONE, R.div(short, size)), c = spread(loss); return { pool_loss: S(loss), missed_payments: c?.unpaid ?? null, caused_by_others: c?.by_contagion ?? null, defaults: c?.defaults ?? null }; };
  const b = r.shortfall.value === null ? [r.shortfall.bounds.lower, r.shortfall.bounds.upper] : [r.shortfall.value, r.shortfall.value];
  return deepFreeze({ schema: "dsi-transmission/1", evidence_class: "hypothesis", probability: null, eligible_debt: r.debt.eligible_at_any_time, repaid: r.debt.repaid, shortfall: { lower: b[0], upper: b[1] }, lower: through(P(b[0])), upper: through(P(b[1])), assumptions: [...r.assumptions, "the pool's loss falls on lenders by share", "no default costs"] });
}

/**
 * One-at-a-time and corner sensitivity of an exact metric.
 * ranges: { name: [low, base, high] } decimal strings; metric(values) -> decimal string or null.
 */
export function sensitivity(metric, ranges) {
  const names = Object.keys(ranges).sort(compare); if (!names.length || names.length > 10) throw new RangeError("one_to_ten_parameters");
  for (const n of names) { const [a, b, c] = ranges[n].map(R.parse); if (R.lt(b, a) || R.lt(c, b)) throw refusal(RangeError, "range_not_ordered", n); }
  const at = (over) => metric({ ...Object.fromEntries(names.map((n) => [n, ranges[n][1]])), ...over }), base = at({});
  const single = names.map((n) => { const low = at({ [n]: ranges[n][0] }), high = at({ [n]: ranges[n][2] }); return { parameter: n, at_low: low, at_high: high, swing: low === null || high === null ? null : R.toString(R.absr(R.sub(R.parse(high), R.parse(low)))) }; })
    .sort((a, b) => (a.swing === null ? -1 : b.swing === null ? 1 : R.cmp(R.parse(b.swing), R.parse(a.swing))) || compare(a.parameter, b.parameter));
  const corners = Array.from({ length: 2 ** names.length }, (_, m) => at(Object.fromEntries(names.map((n, i) => [n, ranges[n][(m >> i) & 1 ? 2 : 0]])))), known = corners.filter((c) => c !== null).map(R.parse);
  return deepFreeze({ base, single, corners: { evaluated: corners.length, undefined: corners.length - known.length, lowest: known.length ? R.toString(known.reduce(R.min)) : null, highest: known.length ? R.toString(known.reduce(R.max)) : null }, caution: "Corners bound the metric only where it is monotone in every parameter." });
}
