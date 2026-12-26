// Six stresses in every combination: agreement with the laboratory, bounds, convergence, and what may not be added up.
import test from "node:test";
import assert from "node:assert/strict";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { cascade } from "../../../src/domain/risk/cascade.mjs";
import { FACTORS, LEVELS, compareStresses, sign } from "../../../src/domain/risk/comparison.mjs";
import { STRESSES, assessStress, system } from "../../../src/domain/risk/laboratory.mjs";

const num = (x) => R.toNumber(R.parse(x)), whole = (r) => (r.exact ? Math.round(num(r.lower)) : [Math.round(num(r.lower)), Math.round(num(r.upper))]), all = Object.fromEntries(Object.keys(LEVELS).map((l) => [l, compareStresses(l)])), pair = (c, a, b) => c.pairs.find((p) => p.pair.join() === [a, b].sort().join()), one = (c, n) => c.factors.find((f) => f.factor === n);

test("a range that touches zero does not say that losses add up", () => { const z = R.ZERO, one = R.ONE, less = R.sub(z, one); assert.deepEqual([[z, z], [z, one], [less, z], [less, one], [one, one], [less, less]].map(sign), ["adds_up", "unknown", "unknown", "unknown", "more_together", "less_together"]); });
// The figures in the module's README.
test("the published comparison is what the code gives", () => {
  assert.deepEqual(Object.values(all).map((c) => [c.level, whole(c.together), whole(c.added_up), c.verdict, c.only_a_range, c.longest_cascade]), [["mild", [0, 12_600], 0, "unknown", 12, 10], ["middle", [34_370, 276_740], [35_381, 38_077], "unknown", 50, 17], ["severe", [293_791, 1_224_539], [190_925, 203_225], "more_together", 50, 17]]);
  const m = pair(all.middle, "collateral_fall", "thin_market"); assert.deepEqual([whole(m.together), m.verdict], [[119_688, 153_334], "more_together"], "the least that is certain is already more than the sum");
  const s = all.severe; assert.deepEqual([whole(pair(s, "collateral_fall", "concentration").together), pair(s, "collateral_fall", "concentration").verdict], [501_951, "more_together"]); assert.deepEqual([whole(pair(s, "collateral_fall", "shared_feed").together), pair(s, "collateral_fall", "shared_feed").verdict], [[96_800, 155_474], "less_together"]); assert.deepEqual([whole(pair(s, "collateral_fall", "thin_market").together), pair(s, "collateral_fall", "thin_market").verdict], [[59_221, 728_860], "unknown"]);
  assert.deepEqual([one(s, "concentration"), one(s, "stable_fall")].map((f) => [whole(f.alone), whole(f.last_of_all)]), [[0, [-591_719, 1_092_639]], [[35_100, 47_400], [-875_210, 949_061]]], "as the last of all nothing can be said"); assert.equal(Math.round(num(pair(s, "collateral_fall", "shared_feed").hidden_debt)), 788_000);
});
test("the comparison is complete, repeatable, and carries no probability", () => {
  for (const [level, c] of Object.entries(all)) { assert.deepEqual(compareStresses(level), c); assert.equal(c.evaluated, 64); assert.equal(c.pairs.length, 15); assert.equal(c.factors.length, Object.keys(FACTORS).length); assert.equal(c.probability, null); assert.equal(c.evidence_class, "hypothesis"); assert.deepEqual(c.without_stress, { lower: "0", upper: "0", exact: true }); assert.ok(c.longest_cascade < 60, "every cascade ends before its limit"); }
  assert.throws(() => compareStresses("worst"), /unknown_level/); assert.throws(() => compareStresses("constructor"), /unknown_level/);
});
test("one factor alone agrees with the laboratory", () => {
  const { fall, stable_fall } = LEVELS.severe; assert.equal(one(all.severe, "collateral_fall").alone.lower, STRESSES.collateral_price.metric({ fall, depth_lost: "0" })); assert.deepEqual({ at_most: one(all.severe, "stable_fall").alone.upper }, STRESSES.stablecoin_depeg.metric({ fall: stable_fall, depth_lost: "0" }));
  // Every ether and receipt borrower, in plain numbers.
  const hidden = system().accounts.filter((a) => !a.collateral.stable).reduce((t, a) => { const [k, c] = Object.entries(a.collateral)[0], v = num(c.quantity) * { ether: 2000, receipt: 2200 }[k], d = num(a.debt); return v * 0.8 > d && v * 0.6 * 0.8 < d ? t + d : t; }, 0); assert.ok(Math.abs(num(pair(all.severe, "collateral_fall", "shared_feed").hidden_debt) - hidden) < 1e-6);
});
test("bounds and verdicts are consistent for every pair", () => {
  let unknown = 0; for (const c of Object.values(all)) for (const p of c.pairs) {
    const [lo, hi] = [num(p.together.lower), num(p.together.upper)], [d0, d1] = [num(p.beyond_the_sum.lower), num(p.beyond_the_sum.upper)], alone = p.pair.map((n) => one(c, n).alone), sum = [num(alone[0].lower) + num(alone[1].lower), num(alone[0].upper) + num(alone[1].upper)];
    assert.ok(lo >= 0 && lo <= hi && hi <= 1.7e6); assert.ok(Math.abs(d0 - (lo - sum[1])) < 1e-6 && Math.abs(d1 - (hi - sum[0])) < 1e-6); assert.equal(p.verdict, d0 > 0 ? "more_together" : d1 < 0 ? "less_together" : d0 === 0 && d1 === 0 ? "adds_up" : "unknown"); if (p.verdict === "unknown") { unknown++; assert.ok(!p.together.exact || alone.some((a) => !a.exact), "only a range can leave it open"); }
  } assert.equal(unknown, 14);
});
test("convergence: more rounds change nothing, and a finer grid only widens a range", () => {
  for (const fall of ["0.12", "0.25", "0.4"]) { const s = system({ largest: "0.25" }), run = (max_rounds) => { const { input_digest: _digest, ...r } = cascade({ ...s, shock: { prices: { ether: fall, receipt: fall }, depth_lost: "0.6" }, max_rounds }); return r; }; assert.deepEqual(run(60), run(600)); }
  for (const id of Object.keys(STRESSES).filter((x) => x !== "provider_failure")) { const [a, b, c] = [3, 5, 9].map((points) => assessStress(id, { points }).range), low = [a, b, c].map((r) => num(r.lowest.value)), high = [a, b, c].map((r) => num(r.highest.value)); assert.ok(low[0] >= low[1] && low[1] >= low[2] && high[0] <= high[1] && high[1] <= high[2], id); }
});
