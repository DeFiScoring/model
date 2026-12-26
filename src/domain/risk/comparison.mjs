// Six stresses on the same invented system with one measure, alone and in every
// combination. It answers one question: may the losses of separate stresses be
// added up? There is no probability here. How often two of them come together
// is not known, and nothing is said about it.
import { refusal } from "../replay/lib/refuse.mjs";
import * as R from "../replay/lib/rational.mjs";
import { compare, deepFreeze, digest } from "../replay/lib/canonical.mjs";
import { cascade } from "./cascade.mjs";
import { system } from "./laboratory.mjs";

const S = R.toString, P = R.parse;
/** Each level sets how large every stress is. Chosen, not measured. */
export const LEVELS = deepFreeze({
  mild: { largest: "0.1", fall: "0.12", depth_lost: "0.3", stable_fall: "0.05" },
  middle: { largest: "0.25", fall: "0.25", depth_lost: "0.6", stable_fall: "0.12" },
  severe: { largest: "0.5", fall: "0.4", depth_lost: "0.9", stable_fall: "0.3" },
});
export const FACTORS = deepFreeze({
  concentration: "one borrower holds a larger part of the collateral",
  collateral_fall: "ether and the receipt fall together",
  thin_market: "part of all bids is gone",
  stable_fall: "the stablecoin falls, and its own feed goes on showing one",
  late_ether_feed: "the ether feed keeps its last price",
  shared_feed: "the upstream of the ether feed and the receipt feed stops, so both keep their last price",
});
const NAMES = Object.keys(FACTORS).sort(compare);

function scenario(on, x) {
  const has = (n) => on.includes(n), s = system(has("concentration") ? { largest: x.largest } : {}), frozen = (yes) => (yes ? "frozen" : "live");
  return { ...s, oracles: { "ether-feed": frozen(has("late_ether_feed") || has("shared_feed")), "receipt-feed": frozen(has("shared_feed")), "stable-feed": "frozen" }, shock: { prices: { ...(has("collateral_fall") ? { ether: x.fall, receipt: x.fall } : {}), ...(has("stable_fall") ? { stable: x.stable_fall } : {}) }, depth_lost: has("thin_market") ? x.depth_lost : "0" } };
}
/** Debt that should be liquidated at market prices when the shock arrives, and that a stopped feed does not show. A stopped feed sells nothing, so it can lower the first measure while this one rises. */
function hiddenDebt(s) {
  const at = (id, market) => { const a = s.assets[id]; return R.mul(P(a.price), !market && s.oracles[a.oracle] === "frozen" ? R.ONE : R.sub(R.ONE, P(s.shock.prices[id] ?? "0"))); }, breached = (a, market) => R.lt(R.sum(Object.entries(a.collateral).map(([k, c]) => R.mul(R.mul(P(c.quantity), at(k, market)), P(c.threshold)))), P(a.debt));
  return R.sum(s.accounts.filter((a) => breached(a, true) && !breached(a, false)).map((a) => P(a.debt)));
}
/** Debt left without backing as [lowest, highest]. Both ends are equal when it is one number. */
const range = (r) => (r.shortfall.value === null ? [P(r.shortfall.bounds.lower), P(r.shortfall.bounds.upper)] : [P(r.shortfall.value), P(r.shortfall.value)]);
const show = ([a, b]) => ({ lower: S(a), upper: S(b), exact: R.eq(a, b) }), minus = (x, y) => [R.sub(x[0], y[1]), R.sub(x[1], y[0])], plus = (xs) => [R.sum(xs.map((x) => x[0])), R.sum(xs.map((x) => x[1]))];
/** What the range of a difference allows to say. */
export const sign = ([a, b]) => (a.n > 0n ? "more_together" : b.n < 0n ? "less_together" : a.n === 0n && b.n === 0n ? "adds_up" : "unknown");

/** All 64 combinations at one level. */
export function compareStresses(level) {
  if (!Object.hasOwn(LEVELS, level)) throw refusal(RangeError, "unknown_level", level);
  const x = LEVELS[level], at = new Map(), key = (on) => [...on].sort(compare).join("+"); let ranges = 0, rounds = 0;
  for (let m = 0; m < 1 << NAMES.length; m++) { const on = NAMES.filter((_, i) => m & (1 << i)), s = scenario(on, x), r = cascade(s); if (r.state !== "settled") throw new RangeError("not_converged"); const v = range(r); if (!R.eq(v[0], v[1])) ranges++; rounds = Math.max(rounds, r.rounds.length); at.set(key(on), { loss: v, debt: P(r.debt.at_start), hidden: hiddenDebt(s) }); }
  const none = at.get("").loss, loss = (on) => at.get(key(on)).loss, alone = Object.fromEntries(NAMES.map((n) => [n, loss([n])])), without = (n) => NAMES.filter((k) => k !== n), all = at.get(key(NAMES));
  const pairs = NAMES.flatMap((a, i) => NAMES.slice(i + 1).map((b) => { const together = loss([a, b]), d = minus(together, plus([alone[a], alone[b]])); return { pair: [a, b], together: show(together), hidden_debt: S(at.get(key([a, b])).hidden), beyond_the_sum: show(d), verdict: sign(d) }; }));
  const d = minus(all.loss, plus(NAMES.map((n) => alone[n])));
  return deepFreeze({
    schema: "dsi-stress-comparison/1", evidence_class: "hypothesis", level, parameters: x, measure: "debt left without backing, in the quote currency", system_debt: S(at.get("").debt), without_stress: show(none), probability: null,
    // Two ways to rank the same factor. They disagree when factors depend on each other.
    factors: NAMES.map((n) => { const last = minus(all.loss, loss(without(n))); return { factor: n, what: FACTORS[n], alone: show(alone[n]), last_of_all: show(last) }; }),
    pairs, together: show(all.loss), hidden_debt: S(all.hidden), added_up: show(plus(NAMES.map((n) => alone[n]))), verdict: sign(d), evaluated: at.size, only_a_range: ranges, longest_cascade: rounds,
    assumptions: ["the system and all sizes were chosen", "stresses begin at the same moment", "the stablecoin feed always shows one", "nobody adds collateral or repays"], input_digest: digest({ level, x, system: system() }),
  });
}
