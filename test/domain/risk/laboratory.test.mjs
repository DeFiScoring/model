// The stress laboratory: ranges, stated uncertainty, and hand checks of single points.
import test from "node:test";
import assert from "node:assert/strict";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { cascade } from "../../../src/domain/risk/cascade.mjs";
import { STRESSES, assessStress, system, transmission } from "../../../src/domain/risk/laboratory.mjs";

const num = (x) => R.toNumber(R.parse(x)), val = (id, at) => { const v = STRESSES[id].metric(at); return num(v?.at_most ?? v); };
/** The invented system in plain floating point, written apart from the module. */
const plain = system().accounts.map((a) => { const [k, c] = Object.entries(a.collateral)[0]; return { k, v: num(c.quantity) * { ether: 2000, receipt: 2200, stable: 1 }[k], t: num(c.threshold), d: num(a.debt) }; });

test("the base system is healthy, so every loss comes from the stress", () => {
  assert.equal(plain.length, 22); assert.ok(plain.every((a) => a.v * a.t > a.d)); const r = cascade(system()); assert.equal(r.debt.eligible_at_any_time, "0"); assert.equal(r.shortfall.value, "0"); assert.ok(Math.abs(num(system({ largest: "0.6" }).accounts[0].collateral.ether.quantity) - 720) < 1e-9);
});
test("every stress gives a range, its driver and its limits, and never a probability", () => {
  const seen = new Set();
  for (const id of Object.keys(STRESSES)) {
    const a = assessStress(id), again = assessStress(id); assert.deepEqual(a, again); assert.equal(a.uncertainty.probability, null); assert.equal(a.evidence_class, "hypothesis"); assert.ok(a.assumptions.length && a.uncertainty.not_covered.length); assert.ok(num(a.range.lowest.value) <= num(a.base) && num(a.base) <= num(a.range.highest.value), id); assert.ok(num(a.range.highest.value) > num(a.range.lowest.value), `${id} reacts`); assert.ok(!JSON.stringify(a).match(/score|grade/)); seen.add(a.input_digest);
  }
  assert.equal(seen.size, Object.keys(STRESSES).length); assert.throws(() => assessStress("nothing"), /unknown_stress/); assert.throws(() => assessStress("liquidity", { points: 1 }), /points/);
});
test("single points agree with plain arithmetic", () => {
  const hidden = (fall, seen) => plain.filter((a) => a.k !== "stable" && a.v * (1 - fall) * a.t < a.d && a.v * (1 - fall * seen) * a.t >= a.d).reduce((s, a) => s + a.d, 0); for (const [f, p] of [["0.2", "0.3"], ["0.4", "0"], ["0.05", "0.9"]]) assert.ok(Math.abs(val("oracle_delay", { fall: f, passed_on: p }) - hidden(+f, +p)) < 1e-6);
  const interest = (r, d) => plain.filter((a) => a.v * a.t < a.d * (1 + (r * d) / 365)).reduce((s, a) => s + a.d * (1 + (r * d) / 365), 0); for (const [r, d] of [["1.5", "60"], ["0.2", "14"], ["1.5", "14"]]) assert.ok(Math.abs(val("borrowing_rate", { yearly_rate: r, days: d }) - interest(+r, +d)) < 1e-6);
  assert.equal(val("shared_protocol", { pool_loss: "0.05" }), 0); assert.equal(val("shared_protocol", { pool_loss: "0.15" }), 30_000 + 15_000, "at 15% the first two lenders miss 90,000 - 60,000 and 45,000 - 30,000, and the others can bear it");
  assert.equal(num(STRESSES.stablecoin_run.metric({ demand: "35", discount: "0.1" })), (76 - 10 / 0.9) / 65);
});
test("extremes inside a range are found, and points without a bid are counted", () => {
  assert.equal(assessStress("stablecoin_run").corners_missed_an_extreme, true); const c = assessStress("concentration"); assert.ok(c.range.upper_end_of_a_range > 0); assert.equal(c.range.without_number, 0);
  const s = system(), r = cascade({ ...s, assets: { ...s.assets, ether: { ...s.assets.ether, bids: [] } }, shock: { prices: { ether: "0.3" }, depth_lost: "0" } }), ether = plain.filter((a) => a.k === "ether").reduce((t, a) => t + a.d, 0); assert.deepEqual([r.shortfall.value, r.shortfall.bounds.lower], [null, "0"]); assert.ok(Math.abs(num(r.shortfall.bounds.upper) - ether) < 1e-6, "ether is taken as worthless, the other collateral is not");
});
test("one shock followed to the lenders", () => {
  const small = transmission({ fall: "0.05", depth_lost: "0", pool: "1200000" }), t = transmission({ fall: "0.45", depth_lost: "0.7", pool: "1200000" }); assert.deepEqual(small.upper.defaults, []); assert.equal(t.probability, null); assert.equal(Math.floor(num(t.shortfall.lower)), 262_000, "borrowers whose collateral still has bids"); assert.ok(num(t.lower.missed_payments) < num(t.upper.missed_payments)); assert.ok(num(t.shortfall.upper) > 400_000); assert.ok(t.lower.defaults.length < t.upper.defaults.length && t.lower.defaults.every((d) => t.upper.defaults.includes(d))); assert.ok(t.upper.defaults.includes("l1")); assert.ok(num(t.upper.missed_payments) >= num(t.upper.caused_by_others)); assert.throws(() => transmission({ fall: "0.1", depth_lost: "0", pool: "0" }), /pool_size/);
});
// The figures in the module's README. A change here is a change of the model and needs a new table there.
test("the published table of stresses is what the code gives", () => {
  const table = { collateral_price: [46_814, 0, 467_865, "depth_lost"], liquidity: [79_347, 884, 797_216, "depth_lost"], stablecoin_depeg: [6_040, 0, 248_580, "fall"], stablecoin_run: [0.998, 0, 1.013, "demand"], oracle_delay: [276_000, 0, 788_000, "passed_on"], borrowing_rate: [0, 0, 939_918, "yearly_rate"], shared_protocol: [91_500, 0, 782_774, "pool_loss"], provider_failure: [54_317, 0, 189_995, "fall"], concentration: [96_396, 0, 666_421, "largest"] }, digits = (id, x) => (id === "stablecoin_run" ? Math.round(x * 1_000) / 1_000 : Math.round(x));
  for (const [id, want] of Object.entries(table)) { const a = assessStress(id); assert.deepEqual([...[a.base, a.range.lowest.value, a.range.highest.value].map((x) => digits(id, num(x))), a.strongest], want, id); }
  assert.deepEqual(Object.keys(table).sort(), Object.keys(STRESSES).sort());
});
test("grid: size, whole-number parameters and what counts as inside", () => {
  const p = assessStress("provider_failure", { points: 3 }); assert.equal(p.range.evaluated, 9, "0, 1 and 2 failures by three falls"); assert.equal(assessStress("provider_failure", { points: 2 }).range.evaluated, 6); assert.equal(assessStress("shared_protocol", { points: 9 }).range.evaluated, 9); assert.equal(assessStress("shared_protocol").corners_missed_an_extreme, false); assert.equal(assessStress("stablecoin_run").unit, "units of backing for each coin"); assert.equal(assessStress("liquidity").unit, "quote currency"); assert.equal(assessStress("liquidity").range.upper_end_of_a_range, 0); for (const points of [10, 2.5, 0]) assert.throws(() => assessStress("shared_protocol", { points }), /points/);
});
test("transmission: a loss above the pool is the whole pool, and lenders carry it by share", () => {
  const t = transmission({ fall: "0.45", depth_lost: "0.7", pool: "1" }); assert.equal(t.upper.pool_loss, "1"); assert.throws(() => transmission({ fall: "0.1", depth_lost: "0", pool: "-5" }), /pool_size/); const known = transmission({ fall: "0.25", depth_lost: "0.3", pool: "1000000" }); assert.equal(known.shortfall.lower, known.shortfall.upper); assert.ok(num(known.upper.pool_loss) > 0.04 && num(known.upper.pool_loss) < 0.05);
});
test("transmission: losses from the pool itself are not counted as caused by others", () => {
  const at = (pool) => transmission({ fall: "0.45", depth_lost: "0.7", pool }).upper, own = at("3119100"); assert.ok(Math.abs(num(own.pool_loss) - 0.15) < 1e-4); assert.deepEqual(own.defaults, ["l1", "l2"]); assert.equal(own.caused_by_others, "0"); assert.ok(num(own.missed_payments) > 44_000);
  const all = at("1"); assert.ok(num(all.caused_by_others) > 0 && num(all.caused_by_others) < num(all.missed_payments));
});
