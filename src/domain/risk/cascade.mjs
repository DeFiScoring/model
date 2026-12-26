// Liquidation cascade over exact arithmetic. It keeps apart three quantities
// that are often merged: debt that is eligible, debt that was actually repaid,
// and debt left without backing.
//
// Mechanics per round: every account is valued at oracle prices. Each eligible
// account, worst first, offers up to `close_factor` of its debt. A liquidator
// takes only the part that sells at break-even or better, that is, into bids
// at or above oracle / (1 + bonus). Bids are one shared pool, used once and
// never refilled. Live oracles then move to the best remaining bid.
//
// This is a scenario under stated assumptions. It carries no probability.
import * as R from "../replay/lib/rational.mjs";
import { digest, compare, deepFreeze } from "../replay/lib/canonical.mjs";
import { parseBook, takeBids } from "./liquidity.mjs";

const ORACLES = ["live", "frozen"];
const need = (ok, why) => { if (!ok) throw new RangeError(why); };
const unit = (x) => { const v = R.parse(x); need(v.n >= 0n && !R.lt(R.ONE, v), "fraction_between_0_and_1"); return v; };

/**
 * scenario: { assets: { id: { price, oracle, bids: [{price,size}] } }, oracles: { id: "live"|"frozen" },
 *   accounts: [{ id, collateral: { asset: { quantity, threshold } }, debt }],
 *   shock: { prices: { asset: fraction lost }, depth_lost: fraction }, close_factor, bonus,
 *   liquidations_paused, max_rounds, min_repay }
 */
export function cascade(s) {
  need(Number.isSafeInteger(s.max_rounds) && s.max_rounds >= 1, "max_rounds_required");
  need(typeof s.liquidations_paused === "boolean", "liquidations_paused_required");
  const close = unit(s.close_factor), bonus = R.parse(s.bonus), dust = R.parse(s.min_repay), thin = R.sub(R.ONE, unit(s.shock.depth_lost));
  need(bonus.n >= 0n && dust.n > 0n && close.n > 0n, "bonus_dust_or_close_factor");
  for (const a of Object.keys(s.shock.prices)) need(Object.hasOwn(s.assets, a), "shock_on_unknown_asset");
  const assets = new Map(Object.entries(s.assets).map(([id, a]) => {
    const p0 = R.parse(a.price), k = R.sub(R.ONE, unit(s.shock.prices[id] ?? "0")), mode = s.oracles[a.oracle];
    need(p0.n > 0n, "price"); need(ORACLES.includes(mode), "oracle_mode");
    const bids = parseBook(a.bids).map((l) => ({ price: R.mul(l.price, k), size: R.mul(l.size, thin) })).filter((l) => l.size.n > 0n && l.price.n > 0n);
    const market = R.mul(p0, k);
    return [id, { market, oracle: mode === "live" ? market : p0, mode, bids, sold: R.ZERO }];
  }));
  const seen = new Set();
  const accounts = s.accounts.map((a) => { need(!seen.has(a.id), "duplicate_account"); seen.add(a.id); const debt = R.parse(a.debt); need(debt.n >= 0n, "debt");
    return { id: a.id, debt, repaid: R.ZERO, was_eligible: false, coll: new Map(Object.entries(a.collateral).map(([k, c]) => { need(assets.has(k), "unknown_collateral"); const q = R.parse(c.quantity); need(q.n >= 0n, "quantity"); return [k, { q, lt: unit(c.threshold) }]; })) }; });

  const adjusted = (a) => R.sum([...a.coll].map(([k, c]) => R.mul(R.mul(c.q, assets.get(k).oracle), c.lt)));
  const eligible = (a) => a.debt.n > 0n && R.lt(adjusted(a), a.debt);
  const open = () => accounts.filter(eligible);
  const first = open(), start_debt = R.sum(accounts.map((a) => a.debt)); for (const a of first) a.was_eligible = true;
  const initially = R.sum(first.map((a) => a.debt)), rounds = []; let settled = false;

  for (let n = 1; n <= s.max_rounds; n++) {
    const now = open(); for (const a of now) a.was_eligible = true;
    let paid = R.ZERO;
    if (!s.liquidations_paused) {
      const health = new Map(now.map((a) => [a, R.div(adjusted(a), a.debt)]));
      for (const a of [...now].sort((x, y) => R.cmp(health.get(x), health.get(y)) || compare(x.id, y.id))) {
        let budget = R.mul(a.debt, close); if (R.lt(budget, dust)) budget = a.debt; // close what is left once it is small
        for (const [k, c] of [...a.coll].sort(([i, x], [j, y]) => R.cmp(R.mul(y.q, assets.get(j).oracle), R.mul(x.q, assets.get(i).oracle)) || compare(i, j))) {
          const m = assets.get(k); if (budget.n <= 0n || c.q.n <= 0n || m.oracle.n <= 0n) continue;
          const perUnit = R.div(m.oracle, R.add(R.ONE, bonus)), want = R.min(c.q, R.div(budget, perUnit)), t = takeBids(m.bids, want, perUnit);
          const pay = R.mul(t.filled, perUnit); if (t.filled.n === 0n) continue;
          m.bids = t.rest; m.sold = R.add(m.sold, t.filled); c.q = R.sub(c.q, t.filled); a.debt = R.sub(a.debt, pay); a.repaid = R.add(a.repaid, pay); budget = R.sub(budget, pay); paid = R.add(paid, pay);
        }
      }
    }
    let moved = false;
    for (const m of assets.values()) if (m.sold.n > 0n && m.bids.length && R.lt(m.bids[0].price, m.market)) { m.market = m.bids[0].price; if (m.mode === "live") { m.oracle = m.market; } moved = true; }
    rounds.push({ round: n, eligible_accounts: now.length, repaid: R.toString(paid) });
    if (paid.n === 0n && !moved) { settled = true; break; }
  }

  // What is left has no single value. At best every unit is worth the best remaining bid. At worst it must be
  // sold into the remaining bids, by every borrower who may have to sell, in the worst order. That is a borrower
  // past the limit at the feed price or at the market price, which a late feed hides, and one whose collateral
  // would not repay the debt even if nobody else sold. The others are counted in `left_out`: each of them could
  // repay alone, and nothing is said about all of them selling at once.
  // The shortfall is one number only when both agree. Without a bid there is no mark at all.
  const remaining = R.sum(accounts.map((a) => a.debt)), mark = (a) => R.sum([...a.coll].map(([k, c]) => R.mul(c.q, assets.get(k).bids[0]?.price ?? R.ZERO)));
  const short = accounts.filter((a) => R.lt(mark(a), a.debt)), gap = R.sum(short.map((a) => R.sub(a.debt, mark(a))));
  const unmarked = [...assets].filter(([k, m]) => !m.bids.length && accounts.some((a) => a.debt.n > 0n && a.coll.get(k)?.q.n > 0n)).map(([k]) => k).sort(compare);
  // A borrower who holds nothing of an unmarked asset has a known gap, whatever that asset is worth.
  const certain = R.sum(short.filter((a) => !unmarked.some((k) => a.coll.get(k)?.q.n > 0n)).map((a) => R.sub(a.debt, mark(a))));
  const left = open(), stuckColl = new Map(); for (const a of left) a.was_eligible = true; for (const a of left) for (const [k, c] of a.coll) stuckColl.set(k, R.add(stuckColl.get(k) ?? R.ZERO, c.q));
  const worth = (a, f) => R.sum([...a.coll].map(([k, c]) => f(assets.get(k), c))), past = (a) => R.lt(worth(a, (m, c) => R.mul(R.mul(c.q, m.market), c.lt)), a.debt), stranded = (a) => R.lt(worth(a, (m, c) => takeBids(m.bids, c.q).proceeds), a.debt);
  const owing = accounts.filter((a) => a.debt.n > 0n), sellers = owing.filter((a) => eligible(a) || past(a) || stranded(a)), out = owing.filter((a) => !sellers.includes(a)), left_out = { accounts: out.length, debt: R.toString(R.sum(out.map((a) => a.debt))) };
  const upper = forcedSale(sellers, assets), exact = settled && !unmarked.length && R.eq(gap, upper);
  const sale = R.sum([...stuckColl].map(([k, q]) => takeBids(assets.get(k).bids, q).proceeds)), leftDebt = R.sum(left.map((a) => a.debt)), str = R.toString;
  return deepFreeze({
    schema: "dsi-cascade/1", evidence_class: "deterministic_calculation", input_digest: digest(s), state: settled ? "settled" : "not_converged", rounds,
    debt: { at_start: str(start_debt), eligible_at_shock: str(initially), eligible_at_any_time: str(R.sum(accounts.filter((a) => a.was_eligible).map((a) => R.add(a.debt, a.repaid)))), repaid: str(R.sum(accounts.map((a) => a.repaid))), still_eligible: str(leftDebt), remaining: str(remaining) },
    // Before the cascade settles the final shortfall is only known to lie in this range.
    shortfall: exact ? { value: str(gap), basis: "the best remaining bid, which is deep enough for everybody who may have to sell", left_out } : { value: null, reason: !settled ? "not_converged" : unmarked.length ? `no_bid:${unmarked.join(",")}` : "bids_too_thin", bounds: { lower: str(settled ? certain : R.ZERO), upper: str(settled ? upper : remaining) }, left_out: settled ? left_out : { accounts: 0, debt: "0" } },
    stuck: { accounts: left.map((a) => a.id).sort(compare), joint_sale_proceeds: str(sale), joint_sale_shortfall: str(R.max(R.ZERO, R.sub(leftDebt, sale))) },
    assets: Object.fromEntries([...assets].sort(([a], [b]) => compare(a, b)).map(([k, m]) => [k, { best_bid: m.bids.length ? str(m.bids[0].price) : null, last_price: str(m.market), oracle_price: str(m.oracle), sold: str(m.sold), depth_left: str(R.sum(m.bids.map((l) => l.size))) }])),
    accounts: accounts.map((a) => ({ id: a.id, eligible_at_any_time: a.was_eligible, repaid: str(a.repaid), debt: str(a.debt) })),
    assumptions: ["bids are not refilled", "liquidators sell at break-even or better and hold no inventory", "no new collateral, repayment or borrowing", "liquidated collateral is sold in the same asset's recorded bids"],
  });
}

/**
 * The most debt that can stay unpaid when these borrowers sell everything into the remaining bids, in any order.
 * Two limits hold for every order, and the smaller one is given: every borrower gets only what the last seller
 * gets, or all debt less all proceeds, plus what each borrower could at most receive beyond the own debt.
 */
function forcedSale(sellers, assets) {
  const total = new Map(), sold = new Map(), proceeds = (k, q) => takeBids(assets.get(k).bids, q).proceeds; for (const a of sellers) for (const [k, c] of a.coll) total.set(k, R.add(total.get(k) ?? R.ZERO, c.q));
  for (const [k, q] of total) sold.set(k, proceeds(k, q));
  const debt = R.sum(sellers.map((a) => a.debt)), above = (x, y) => R.max(R.ZERO, R.sub(x, y)), take = (a, f) => R.sum([...a.coll].filter(([, c]) => c.q.n > 0n).map(([k, c]) => f(k, c.q)));
  const last = R.sum(sellers.map((a) => above(a.debt, take(a, (k, q) => R.sub(sold.get(k), proceeds(k, R.sub(total.get(k), q))))))), wasted = R.sum(sellers.map((a) => above(take(a, proceeds), a.debt)));
  return R.min(last, R.add(R.sub(debt, R.sum([...sold.values()])), wasted));
}
