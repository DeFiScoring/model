import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { forAll, prng } from "../../../src/domain/replay/lib/prng.mjs";
import { volatility, maxDrawdown, historicalTail, tailBacktest, correlation, jointBounds, blockBootstrap, binomialCdf, normalCdf, normalQuantile, gammaCdf, gammaQuantile, onGrid, mean } from "../../../src/domain/risk/estimators.mjs";
import { executable, constantProductOut } from "../../../src/domain/risk/liquidity.mjs";
import { lookThrough, reuse, commonOracle, concentration } from "../../../src/domain/risk/exposure.mjs";
import { cascade } from "../../../src/domain/risk/cascade.mjs";
import { clear, iterate } from "../../../src/domain/risk/contagion.mjs";
import { declare, levelChange, anomalies, eventRate, simulatedBreach } from "../../../src/domain/risk/hypotheses.mjs";
import { runScenario, reproduce, sensitivity } from "../../../src/domain/risk/scenario.mjs";
import { METHODS, CATEGORIES, FIELDS } from "../../../src/domain/risk/catalog.mjs";

const day = (i) => new Date(Date.UTC(2025, 0, 1 + i)).toISOString(), G = { stepSeconds: 86_400 };
const series = (ps) => ps.map((p, i) => ({ t: day(i), price: p === null ? null : String(p) })).filter((p) => p.price !== undefined);
const n = (s) => R.toNumber(R.parse(s)), near = (a, b, tol = 1e-9, msg) => assert.ok(Math.abs(a - b) <= tol * Math.max(1, Math.abs(b)), msg ?? `${a} vs ${b}`);

// ---- estimators ------------------------------------------------------------
test("constant prices are degenerate, not zero risk", () => { const v = volatility(series(Array(30).fill(5)), { ...G, minReturns: 10 }); assert.equal(v.state, "degenerate"); assert.match(v.note, /frozen feed/); assert.equal(maxDrawdown(series([5, 5, 5]), G).value, "0"); assert.equal(correlation(Array(30).fill(1), Array.from({ length: 30 }, (_, i) => i), { minPairs: 10 }).reason, "constant_series"); });
test("gaps: no return across a gap, counted missing, and drawdown becomes a lower bound", () => {
  const ps = series([100, 110, null, 50, 55]), g = onGrid(ps, G); assert.equal(g.pairs.length, 2); assert.equal(g.missing, 1);
  const d = maxDrawdown(ps, G); assert.equal(d.relation, "at_least"); assert.equal(d.value, "6/11"); assert.equal(d.peak_at, day(1)); assert.equal(d.trough_at, day(3)); assert.equal(maxDrawdown(series([100, 110, 60, 50, 55]), G).relation, "exact_on_grid");
  assert.equal(volatility(ps, { ...G, minReturns: 3 }).reason, "too_few_returns"); assert.deepEqual(onGrid(series([1, 2, 3]).filter((_, i) => i !== 1), G).pairs, []);
  assert.throws(() => onGrid([{ t: day(0), price: "1" }, { t: "2025-01-02T01:00:00Z", price: "1" }], G), /off_grid/); assert.throws(() => onGrid([{ t: day(0), price: "0" }], G), /non_positive/); assert.throws(() => onGrid([{ t: day(0), price: "1" }, { t: day(0), price: "1" }], G), /duplicate_time/);
  assert.equal(maxDrawdown(series([5]), G).state, "abstained"); assert.equal(maxDrawdown(series([100, 90, 120]), G).baseline.value, "0");
});
test("sparse tails abstain and report only the worst observation", () => {
  const xs = Array.from({ length: 100 }, (_, i) => `${i}/1000`), a = historicalTail(xs, { level: "0.99", minTail: 5 }); assert.equal(a.state, "abstained"); assert.equal(a.known.worst_observed, "99/1000"); assert.equal(a.value_at_risk, undefined);
  const b = historicalTail(xs, { level: "0.95", minTail: 5 }); assert.equal(b.value_at_risk, "47/500"); assert.equal(b.expected_shortfall, "97/1000"); assert.ok(n(b.value_at_risk_interval.lower) < 0.094 && n(b.value_at_risk_interval.upper ?? "1") > 0.094);
  const c = historicalTail(xs.slice(0, 50), { level: "0.95", minTail: 2 }); assert.equal(c.tail_observations, "5/2"); assert.equal(c.expected_shortfall, R.toString(R.div(R.parse("0.1205"), R.parse("2.5")))); assert.equal(c.value_at_risk_interval.open_ended, true); assert.equal(historicalTail([], { level: "0.9", minTail: 1 }).known, null);
  assert.throws(() => historicalTail(xs, { level: "1", minTail: 1 }), /level/); assert.throws(() => historicalTail(xs, { level: "0.9" }), /min_tail/);
});
test("quantile interval covers the true quantile at about its stated rate", () => {
  let hit = 0; const runs = 400; for (let s = 0; s < runs; s++) { const r = prng(5000 + s), t = historicalTail(Array.from({ length: 150 }, () => r.big(0n, 10n ** 9n).toString() + "/1000000000"), { level: "0.9", minTail: 5 }); if ((t.value_at_risk_interval.lower === null || n(t.value_at_risk_interval.lower) <= 0.9) && (t.value_at_risk_interval.upper === null || n(t.value_at_risk_interval.upper) >= 0.9)) hit++; }
  assert.ok(hit / runs >= 0.93, `${hit}/${runs}`);
});
test("backtest: both forecasts are judged on held-out losses; the normal baseline fails on a heavy tail", () => {
  const r = prng(77), xs = Array.from({ length: 2500 }, () => (r.bool(0.03) ? 0.2 + r.uniform() * 0.1 : r.uniform() * 0.01).toFixed(9)), b = tailBacktest(xs, { level: "0.95", window: 250, minTail: 5 }); assert.equal(b.trials, 2250); assert.ok(b.historical.p_value > 0.01); assert.ok(b.normal_baseline.p_value < 0.001); assert.equal(tailBacktest(xs.slice(0, 250), { level: "0.95", window: 250, minTail: 5 }).reason, "nothing_held_out");
});
test("dependence: unknown stays the full range, known marginals give sharp bounds", () => {
  const few = correlation([1, 2, null], [1, 3, 4], { minPairs: 5 }); assert.deepEqual(few.interval, { lower: -1, upper: 1 }); assert.equal(few.dropped, 1); const b = jointBounds(["0.1", "0.2", "0.05"]); assert.deepEqual(b.all, { lower: "0", upper: "1/20" }); assert.deepEqual(b.any, { lower: "1/5", upper: "7/20" }); assert.equal(b.independent_reference.all, "1/1000"); assert.deepEqual(jointBounds(["0.9", "0.8"]).all, { lower: "7/10", upper: "4/5" }); assert.throws(() => jointBounds(["1.2"]));
  const r = prng(9), x = Array.from({ length: 200 }, () => r.normal()), c = correlation(x, x.map((v) => v + r.normal()), { minPairs: 30 }); assert.ok(c.interval.lower < Math.SQRT1_2 && c.interval.upper > Math.SQRT1_2);
});
test("bootstrap is repeatable, seeded and contains the sample mean", () => { const r = prng(3), x = Array.from({ length: 100 }, () => r.normal()), o = { seed: 4, block: 5, draws: 400 }; assert.deepEqual(blockBootstrap(x, mean, o), blockBootstrap(x, mean, o)); const b = blockBootstrap(x, mean, o); assert.ok(b.lower < mean(x) && mean(x) < b.upper); assert.notEqual(blockBootstrap(x, mean, { ...o, seed: 5 }).lower, b.lower); assert.throws(() => blockBootstrap(x, mean, { block: 5, draws: 400 })); });

// ---- liquidity -------------------------------------------------------------
test("illiquid venue: size beyond the book is unfilled and never priced", () => {
  const book = [{ price: "99", size: "1" }, { price: "100", size: "2" }, { price: "50", size: "1" }], full = executable(book, { quantity: "3", reference: "100" }); assert.equal(full.proceeds, "299"); assert.equal(full.average_price, "299/3"); assert.equal(full.slippage, "1/300");
  const part = executable(book, { quantity: "10", reference: "100" }); assert.equal(part.state, "partial"); assert.equal(part.unfilled, "6"); assert.equal(part.proceeds, "349"); assert.equal(part.baseline.overstated_by, "651"); const none = executable([], { quantity: "1", reference: "100" }); assert.equal(none.state, "no_depth_recorded"); assert.equal(none.slippage, null); assert.equal(executable(book, { quantity: "4", reference: "100", limit: "99" }).unfilled, "1");
  assert.throws(() => executable(book, { quantity: "0", reference: "100" })); assert.throws(() => executable([{ price: "1", size: "-1" }], { quantity: "1", reference: "1" }));
});
test("property: slippage never falls with size, and splitting a sale changes nothing", () => {
  forAll({ seed: 51, runs: 300, gen: (r) => ({ book: Array.from({ length: r.int(1, 6) }, () => ({ price: String(r.int(1, 100)), size: String(r.int(1, 20)) })), a: r.int(1, 30), b: r.int(1, 30) }), prop: ({ book, a, b }) => { const run = (q) => executable(book, { quantity: String(q), reference: "100" }), x = run(a), y = run(a + b); assert.ok(n(y.slippage) >= n(x.slippage) - 1e-12); assert.ok(n(y.proceeds) >= n(x.proceeds)); assert.equal(R.toString(R.add(R.parse(y.filled), R.parse(y.unfilled))), String(a + b)); } });
  forAll({ seed: 52, runs: 200, gen: (r) => ({ x: r.int(100, 9999), y: r.int(100, 9999), d: r.int(1, 5000), fee: r.pick(["0", "0.003", "0.01"]) }), prop: ({ x, y, d, fee }) => { const o = R.parse(constantProductOut({ reserveIn: String(x), reserveOut: String(y), amountIn: String(d), fee }).amount_out), k = R.mul(R.rat(BigInt(x + d)), R.sub(R.rat(BigInt(y)), o)); assert.ok(R.cmp(k, R.rat(BigInt(x) * BigInt(y))) >= 0); if (fee === "0") assert.ok(R.eq(k, R.rat(BigInt(x) * BigInt(y)))); } });
});

// ---- exposure --------------------------------------------------------------
test("correlated collateral: wrappers resolve to one backing that is counted once", () => {
  const wraps = { wA: [{ underlying: "A", share: "1" }], lp: [{ underlying: "wA", share: "0.5" }, { underlying: "B", share: "0.4" }] }, x = lookThrough([{ holder: "h1", asset: "A", value: "10" }, { holder: "h2", asset: "wA", value: "20" }, { holder: "h3", asset: "lp", value: "100" }], wraps);
  assert.deepEqual(x.by_underlying, { A: "80", B: "40", "unresolved:lp": "10" }); assert.equal(x.total, "130"); assert.deepEqual(x.shared, [{ underlying: "A", holders: ["h1", "h2", "h3"] }]);
  assert.throws(() => lookThrough([{ holder: "h", asset: "a", value: "1" }], { a: [{ underlying: "b", share: "1" }], b: [{ underlying: "a", share: "1" }] }), /backing_cycle:a>b>a/); assert.throws(() => lookThrough([{ holder: "h", asset: "a", value: "1" }], { a: [{ underlying: "b", share: "0.6" }, { underlying: "c", share: "0.6" }] }), /shares_above_one/);
  assert.deepEqual(reuse([{ claimant: "x", pool: "P", value: "80" }, { claimant: "y", pool: "P", value: "70" }, { claimant: "z", pool: "Q", value: "1" }], { P: "100" }), [{ pool: "P", claimed: "150", backing: "100", counted: "100", claims_per_unit: "3/2", state: "over_claimed" }, { pool: "Q", claimed: "1", backing: null, counted: null, claims_per_unit: null, state: "backing_unknown" }]);
});
test("common oracle: two feed names with one upstream are one group; unknown upstream is flagged", () => {
  const g = commonOracle([{ position_id: "a", holder: "a", source_id: "f1", value: "60" }, { position_id: "b", holder: "b", source_id: "f2", value: "30" }, { position_id: "c", holder: "c", source_id: "f3", value: "10" }], { f1: { upstream_group: "U" }, f2: { upstream_group: "U" } }); assert.deepEqual(g.map((x) => [x.group, x.share, x.independence_known]), [["U", "9/10", true], ["unknown:f3", "1/10", false]]);
});
test("concentration has bounds when part of the holding is unattributed", () => { assert.deepEqual([concentration(["50", "50"]).lower, concentration(["50", "50"]).exact], ["1/2", true]); const c = concentration(["40", "10"], { unattributed: "50" }); assert.equal(c.lower, "17/100"); assert.equal(c.upper, "41/50"); assert.equal(concentration([]).state, "abstained"); assert.throws(() => concentration(["-1"])); });

// ---- cascade ---------------------------------------------------------------
const base = (o = {}) => ({ assets: { X: { price: "100", oracle: "o", bids: [{ price: "100", size: "5" }, { price: "95", size: "5" }, { price: "80", size: "100" }] } }, oracles: { o: "live" }, accounts: [{ id: "a", collateral: { X: { quantity: "10", threshold: "0.8" } }, debt: "790" }, { id: "b", collateral: { X: { quantity: "10", threshold: "0.8" } }, debt: "600" }],
  shock: { prices: { X: "0.1" }, depth_lost: "0" }, close_factor: "0.5", bonus: "0.05", liquidations_paused: false, max_rounds: 40, min_repay: "1", ...o });
test("cascade: a hand-worked case separates eligible, repaid and remaining debt", () => {
  // Price 90. Round 1 repays 395 at 600/7 per unit into the 90 bid. Round 2 finds 45/114 units left at 90
  // and repays 235/7. The best bid is then 85.5 and round 3 repays half of the remaining 2530/7.
  const c = cascade(base()); assert.deepEqual(c.rounds.map((r) => r.repaid), ["395", "235/7", "1265/7", "0"]); assert.equal(c.state, "settled"); assert.equal(c.debt.eligible_at_shock, "790"); assert.equal(c.debt.repaid, "4265/7"); assert.equal(c.debt.still_eligible, "0"); assert.equal(c.assets.X.best_bid, "171/2"); assert.equal(c.accounts[1].eligible_at_any_time, false);
});
test("governance freeze: debt is eligible and nothing is repaid", () => { const c = cascade(base({ liquidations_paused: true })); assert.equal(c.debt.eligible_at_shock, "790"); assert.equal(c.debt.repaid, "0"); assert.deepEqual(c.stuck.accounts, ["a"]); assert.equal(c.state, "settled"); });
test("illiquid venue: eligible debt stays unpaid when no bid breaks even", () => { const c = cascade(base({ shock: { prices: { X: "0.1" }, depth_lost: "1" } })); assert.equal(c.debt.repaid, "0"); assert.equal(c.stuck.joint_sale_proceeds, "0"); assert.equal(c.stuck.joint_sale_shortfall, "790"); });
test("a frozen shared oracle hides eligibility while a shortfall opens", () => {
  const c = cascade(base({ oracles: { o: "frozen" }, shock: { prices: { X: "0.5" }, depth_lost: "0" } })); assert.equal(c.debt.eligible_at_shock, "0"); assert.equal(c.shortfall.value, "390"); assert.equal(c.assets.X.oracle_price, "100"); assert.equal(c.assets.X.best_bid, "50");
  const two = base(); two.assets.Y = { ...two.assets.X }; two.accounts[1].collateral = { Y: two.accounts[1].collateral.X }; two.oracles.o = "frozen"; two.shock.prices = { X: "0.5", Y: "0.5" }; assert.equal(cascade(two).debt.eligible_at_shock, "0"); two.oracles.o = "live"; assert.equal(cascade(two).debt.eligible_at_shock, "1390");
});
test("extreme leverage ends in a shortfall, not in negative collateral", () => { const c = cascade(base({ accounts: [{ id: "a", collateral: { X: { quantity: "10", threshold: "0.99" } }, debt: "989" }], shock: { prices: { X: "0.4" }, depth_lost: "0" } })); assert.equal(c.state, "settled"); assert.ok(n(c.shortfall.value) > 380); assert.ok(n(c.assets.X.sold) <= 10); });
test("round limit: the shortfall is a range, not a number", () => { const c = cascade(base({ max_rounds: 1 })); assert.equal(c.state, "not_converged"); assert.equal(c.shortfall.value, null); assert.deepEqual(c.shortfall.bounds, { lower: "0", upper: "995" }); });
test("cascade refuses incomplete or impossible inputs", () => { const bad = (o, re) => assert.throws(() => cascade(base(o)), re); bad({ max_rounds: undefined }, /max_rounds/); bad({ liquidations_paused: undefined }, /paused/); bad({ min_repay: "0" }, /dust/); bad({ oracles: {} }, /oracle_mode/); bad({ shock: { prices: { Z: "0.1" }, depth_lost: "0" } }, /unknown_asset/); bad({ shock: { prices: { X: "1.1" }, depth_lost: "0" } }, /fraction/); bad({ accounts: [base().accounts[0], base().accounts[0]] }, /duplicate/); });
const randomCascade = (r) => { const ids = ["X", "Y"].slice(0, r.int(1, 2)); return { assets: Object.fromEntries(ids.map((k) => [k, { price: "100", oracle: r.pick(["o", "p"]), bids: Array.from({ length: r.int(0, 5) }, () => ({ price: String(r.bool(0.6) ? r.int(94, 100) : r.int(40, 100)), size: String(r.int(1, 40)) })) }])), oracles: { o: r.pick(["live", "live", "frozen"]), p: "live" }, accounts: Array.from({ length: r.int(1, 5) }, (_, i) => ({ id: `a${i}`, collateral: Object.fromEntries(ids.map((k) => [k, { quantity: String(r.int(0, 20)), threshold: `0.${r.int(50, 95)}` }])), debt: String(r.int(300, 2200)) })), shock: { prices: Object.fromEntries(ids.map((k) => [k, r.bool(0.7) ? `0.${r.int(1, 4)}` : `0.${r.int(0, 80)}`])), depth_lost: r.pick(["0", "0", "0.5", "1"]) }, close_factor: r.pick(["0.5", "1"]), bonus: r.pick(["0", "0.05", "0.1"]), liquidations_paused: r.bool(0.1), max_rounds: 25, min_repay: "5" }; };
test("property: collateral and debt are conserved, bids are used once, ids and order do not matter", () => {
  let settled = 0, repaid = 0; forAll({ seed: 53, runs: 400, gen: (r) => ({ s: randomCascade(r), k: r.int(0, 1e6) }), prop: ({ s, k }) => {
    const c = cascade(s), P = R.parse; if (c.state === "settled") settled++; if (c.debt.repaid !== "0") repaid++;
    assert.ok(R.eq(R.add(P(c.debt.repaid), P(c.debt.remaining)), P(c.debt.at_start))); assert.ok(R.cmp(P(c.debt.repaid), P(c.debt.eligible_at_any_time)) <= 0);
    for (const [id, a] of Object.entries(c.assets)) { const depth = R.mul(R.sum(s.assets[id].bids.map((b) => P(b.size))), R.sub(R.ONE, P(s.shock.depth_lost))), held = R.sum(s.accounts.map((x) => P(x.collateral[id].quantity))); assert.ok(R.eq(R.add(P(a.sold), P(a.depth_left)), depth)); assert.ok(R.cmp(P(a.sold), held) <= 0); }
    for (const a of c.accounts) { assert.ok(P(a.debt).n >= 0n); if (!a.eligible_at_any_time) assert.equal(a.repaid, "0"); }
    if (s.liquidations_paused) assert.equal(c.debt.repaid, "0"); const other = cascade({ ...s, accounts: prng(k).shuffle(s.accounts) }); assert.deepEqual(other.debt, c.debt); assert.deepEqual(other.assets, c.assets);
  } }); assert.ok(settled > 300 && repaid > 100, `${settled} settled, ${repaid} with repayments`);
});

// ---- contagion -------------------------------------------------------------
const net = (assets, owes) => ({ nodes: Object.keys(assets), assets, owes: owes.map(([from, to, amount], i) => ({ id: `o${i}`, from, to, amount })) });
test("clearing: one failure spreads, and causes are told apart", () => {
  const x = net({ A: "0", B: "5", C: "100" }, [["A", "B", "50"], ["B", "C", "40"]]), r = clear(x); assert.deepEqual(r.payments, { A: "0", B: "5", C: "0" }); assert.deepEqual(r.defaults, [{ node: "A", unpaid: "50", cause: "own_position", wave: 1 }, { node: "B", unpaid: "35", cause: "contagion", wave: 2 }]); assert.equal(r.equity.C, "105");
  const ring = clear(net({ A: "0", B: "0" }, [["A", "B", "10"], ["B", "A", "10"]])); assert.equal(ring.defaults.length, 0, "greatest solution: a closed ring can settle"); assert.throws(() => clear({ ...x, owes: [x.owes[0], x.owes[0]] }), /counted_twice/); assert.throws(() => clear({ ...x, assets: { A: "0", B: "1" } }), /assets_unknown/);
});
test("iteration: bounds hold the exact answer; at the limit it reports not converged", () => {
  const x = net({ A: "1", B: "0", C: "0" }, [["A", "B", "10"], ["B", "A", "9"], ["B", "C", "1"], ["C", "A", "1"]]), few = iterate(x, { maxIterations: 3, tolerance: "0.000001" }); assert.equal(few.state, "not_converged"); assert.equal(few.iterations, 3); const e = clear(x), many = iterate(x, { maxIterations: 5000, tolerance: "0.000001" }); assert.equal(many.state, "bounded");
  for (const b of [few, many]) for (const k of x.nodes) { const p = R.parse(e.payments[k]); assert.ok(R.cmp(R.parse(b.bounds[k].lower), p) <= 0 && R.cmp(p, R.parse(b.bounds[k].upper)) <= 0); }
});
const randomNet = (r) => { const names = "ABCDE".slice(0, r.int(2, 5)).split(""); return net(Object.fromEntries(names.map((k) => [k, String(r.int(0, 30))])), Array.from({ length: r.int(1, 9) }, () => { const a = r.pick(names); return [a, r.pick(names.filter((x) => x !== a)), String(r.int(1, 40))]; })); };
test("property: limited liability, priority, conservation, and more assets never hurt anyone", () => {
  forAll({ seed: 54, runs: 400, gen: (r) => { const x = randomNet(r); return { x, who: r.pick(x.nodes) }; }, prop: ({ x, who }) => { const r = clear(x), P = R.parse; assert.equal(r.state, "cleared"); assert.ok(R.eq(R.sum(Object.values(r.equity).map(P)), R.sum(Object.values(x.assets).map(P)))); for (const d of r.defaults) assert.equal(r.equity[d.node], "0"); for (const v of [...Object.values(r.equity), ...Object.values(r.payments)]) assert.ok(P(v).n >= 0n);
    const more = clear({ ...x, assets: { ...x.assets, [who]: String(Number(x.assets[who]) + 7) } }); for (const k of x.nodes) assert.ok(R.cmp(P(more.payments[k]), P(r.payments[k])) >= 0); const b = iterate(x, { maxIterations: 40, tolerance: "0" }); for (const k of x.nodes) assert.ok(R.cmp(P(b.bounds[k].upper), P(r.payments[k])) >= 0 && R.cmp(P(b.bounds[k].lower), P(r.payments[k])) <= 0); } });
});
test("independent references: brute-force clearing and the Python standard library agree", (t) => {
  if (spawnSync("python3", ["--version"]).status !== 0) return t.skip("python3 is not available: the second reference did not run");
  const nets = Array.from({ length: 400 }, (_, i) => randomNet(prng(880_000 + i))), stats = Array.from({ length: 40 }, (_, i) => { const r = prng(890_000 + i); return { prices: Array.from({ length: 80 }, () => String(r.int(50, 150))), level: "0.9" }; });
  const out = spawnSync("python3", ["-I", fileURLToPath(new URL("./reference.py", import.meta.url))], { input: [...nets.map((input) => ({ kind: "clearing", input })), ...stats.map((input) => ({ kind: "stats", input }))].map((j) => JSON.stringify(j)).join("\n"), encoding: "utf8" }); assert.equal(out.status, 0, out.stderr); const lines = out.stdout.trim().split("\n").map((l) => JSON.parse(l)); assert.equal(lines.length, 440);
  nets.forEach((x, i) => assert.deepEqual(clear(x).payments, lines[i], `network ${i}`));
  stats.forEach((s, i) => { const w = lines[400 + i], ps = series(s.prices), q = s.prices.map(R.parse), rets = q.slice(1).map((p, k) => Math.log(R.toNumber(R.div(p, q[k])))), losses = q.slice(1).map((p, k) => R.toString(R.sub(R.ONE, R.div(p, q[k])))), h = historicalTail(losses, { level: s.level, minTail: 5 }); near(volatility(ps, { ...G, minReturns: 10 }).value, w.sd); assert.equal(maxDrawdown(ps, G).value, w.drawdown); near(correlation(rets, rets.map((_, k) => Math.sin(7 * k)), { minPairs: 10 }).value, w.corr); assert.equal(h.value_at_risk, w.var); assert.equal(h.expected_shortfall, w.shortfall); });
  lines[400].cdf.forEach((v, i) => near(normalCdf((i - 28) / 4), v, 1e-13)); lines[400].binom.forEach((v, k) => near(binomialCdf(k, 40, 0.07), v, 1e-12)); lines[400].poisson.forEach((v, k) => near(1 - gammaCdf(k + 1, 3.7), v, 1e-12)); near(gammaQuantile(0.975, 1), -Math.log(0.025), 1e-10); near(normalQuantile(0.975), 1.959963984540054, 1e-12);
});

// ---- hypotheses ------------------------------------------------------------
const H = (test, o = {}) => declare({ id: "h", test, statement: "synthetic", would_refute: "synthetic", alpha: 0.05, comparisons: 1, declared_at: "2025-01-01T00:00:00Z", ...o }), after = "2025-01-02T00:00:00Z";
test("exploratory methods need an unaltered hypothesis declared before the data", () => {
  const o = { hypothesis: H("level_change"), dataFrom: "2024-12-31T00:00:00Z", seed: 1, block: 1, minEach: 5 }, x = Array.from({ length: 40 }, (_, i) => i % 3); assert.equal(levelChange(x, o).reason, "declared_after_data_began"); assert.throws(() => levelChange(x, { ...o, hypothesis: undefined }), /declared_hypothesis/); assert.throws(() => levelChange(x, { ...o, hypothesis: H("anomaly") }), /declared_hypothesis/); assert.throws(() => levelChange(x, { ...o, hypothesis: { ...H("level_change"), alpha: 0.1 } }), /altered/); assert.throws(() => H("level_change", { alpha: 0.5 })); assert.throws(() => H("score")); assert.throws(() => H("anomaly", { comparisons: 0 }));
});
test("level change: finds a planted shift, holds its false-positive rate, abstains when short or constant", () => {
  const o = { hypothesis: H("level_change"), dataFrom: after, seed: 1, block: 1, minEach: 10, permutations: 199 }, r = prng(6), shifted = Array.from({ length: 120 }, (_, i) => r.normal() + (i >= 70 ? 2 : 0)), a = levelChange(shifted, o); assert.equal(a.rejects_no_change, true); assert.ok(Math.abs(a.candidate_index - 70) <= 4); near(a.shift, 2, 0.3);
  let wrong = 0; for (let s = 0; s < 200; s++) { const q = prng(7000 + s); if (levelChange(Array.from({ length: 60 }, () => q.normal()), { ...o, seed: s }).rejects_no_change) wrong++; } assert.ok(wrong <= 20, `${wrong}/200 false positives at 5%`);
  assert.equal(levelChange(Array(50).fill(1), o).reason, "constant_series"); assert.equal(levelChange(shifted.slice(0, 15), o).reason, "too_few_observations"); assert.throws(() => levelChange(shifted, { ...o, hypothesis: H("level_change", { comparisons: 50 }) }), /too_few_permutations/);
});
test("anomaly: flags an outlier against the window, corrects for many points, abstains without spread", () => { const r = prng(8), ref = Array.from({ length: 300 }, () => r.normal()), o = { hypothesis: H("anomaly"), dataFrom: after, minReference: 100 }, a = anomalies(ref, [0, 9, 2.3], o); assert.deepEqual(a.points.map((p) => p.flagged), [false, true, false]); assert.equal(anomalies(Array(120).fill(1), [2], o).reason, "no_spread_in_reference"); assert.equal(anomalies([1, 2], [2], o).reason, "reference_too_short"); });
test("event rate: abstains when the prior decides the answer, and never reports zero events as zero risk", () => {
  const priors = [{ shape: 1, rate: 1, basis: "synthetic A" }, { shape: 0.1, rate: 10, basis: "synthetic B" }], o = { hypothesis: H("event_rate"), dataFrom: after }, thin = eventRate({ events: 0, exposure: 5, priors, maxSpread: 2, minDataWeight: 0.3 }, o); assert.equal(thin.state, "abstained"); assert.equal(thin.reason, "prior_dominates"); assert.ok(thin.interval_95.upper > 0.5); near(thin.by_prior[0].posterior_mean, 1 / 6); assert.equal(eventRate({ events: 400, exposure: 1000, priors, maxSpread: 2, minDataWeight: 0.3 }, o).state, "estimated"); assert.throws(() => eventRate({ events: 1, exposure: 5, priors: priors.slice(1), maxSpread: 2, minDataWeight: 0.3 }, o), /two_or_more/);
});
test("simulation: agrees with its closed form, is repeatable, and abstains when events are rare", () => { const o = { hypothesis: H("simulated_breach"), dataFrom: after }, p = { sigma: 0.05, periods: 10, fall: 0.2, draws: 20_000, seed: 11 }, a = simulatedBreach(p, o); assert.equal(a.state, "estimated"); assert.ok(Math.abs(a.modelled_probability - a.closed_form) < 4 * a.standard_error); near(a.closed_form, normalCdf((Math.log(0.8) + 0.0125) / Math.sqrt(0.025)), 1e-10); assert.deepEqual(simulatedBreach(p, o), a); assert.equal(simulatedBreach({ ...p, sigma: 0.01, draws: 1000 }, o).reason, "too_few_simulated_events"); });

// ---- scenario records ------------------------------------------------------
const spec = (o = {}) => ({ id: "s1", method: "cascade/1", evidence: [{ digest: "a".repeat(64), revision: 1 }], assumptions: ["synthetic"], input: base(), ...o });
test("a scenario record reproduces from evidence, seed and assumptions; tampering shows", () => {
  const r = runScenario(spec()); assert.equal(reproduce(JSON.parse(JSON.stringify(r))).reproduced, true); const bad = JSON.parse(JSON.stringify(r)); bad.spec.input.bonus = "0.06"; assert.equal(reproduce(bad).reproduced, false); const forged = JSON.parse(JSON.stringify(r)); forged.result.debt.repaid = "0"; assert.equal(reproduce(forged).reproduced, false);
  assert.throws(() => runScenario(spec({ evidence: [] })), /versioned_evidence/); assert.throws(() => runScenario(spec({ evidence: [{ digest: "a".repeat(64), revision: 1 }, { digest: "a".repeat(64), revision: 2 }] })), /twice/); assert.throws(() => runScenario(spec({ assumptions: [] })), /assumptions/); assert.throws(() => runScenario(spec({ method: "score/1" })), /unknown_method/); assert.equal(runScenario(spec({ method: "clearing/1", input: net({ A: "1", B: "0" }, [["A", "B", "2"]]) })).result.state, "cleared");
});
test("sensitivity: ranks parameters and covers corners, including undefined ones", () => {
  const s = sensitivity((v) => (v.d === "0" ? null : R.toString(R.div(R.mul(R.parse(v.c), R.parse(v.t)), R.parse(v.d)))), { c: ["90", "100", "110"], t: ["0.79", "0.8", "0.81"], d: ["60", "80", "90"] }); assert.equal(s.base, "1"); assert.deepEqual(s.single.map((x) => x.parameter), ["d", "c", "t"]); assert.equal(s.corners.evaluated, 8); assert.equal(s.corners.lowest, "79/100"); assert.equal(s.corners.highest, "297/200"); const u = sensitivity((v) => (v.d === "0" ? null : "1"), { d: ["0", "1", "2"] }); assert.equal(u.corners.undefined, 1); assert.equal(u.single[0].swing, null); assert.throws(() => sensitivity(() => "1", { a: ["2", "1", "3"] }), /not_ordered/);
});
test("shock size: eligible debt and shortfall never fall as the shock grows, when no liquidation runs", () => { let e = -1, g = -1; for (let k = 0; k <= 9; k++) { const c = cascade(base({ liquidations_paused: true, shock: { prices: { X: `0.${k}` }, depth_lost: "0" } })); assert.ok(n(c.debt.eligible_at_shock) >= e && n(c.shortfall.value) >= g); e = n(c.debt.eligible_at_shock); g = n(c.shortfall.value); } assert.equal(e, 1390); });

// ---- catalog ---------------------------------------------------------------
test("catalog: every category is covered, every field is stated, every named calculator exists", async () => {
  assert.deepEqual([...new Set(METHODS.map((m) => m.category))].sort(), [...CATEGORIES].sort()); assert.equal(new Set(METHODS.map((m) => m.id)).size, METHODS.length);
  for (const m of METHODS) { for (const f of FIELDS) if (f !== "implemented_by") assert.ok(m[f]?.length, `${m.id}.${f}`); if (m.implemented_by === null) { assert.ok(m.gap); continue; } const [file, name] = m.implemented_by.split("#"), mod = await import(new URL(`../../../src/domain/risk/${file}`, import.meta.url)); assert.equal(typeof mod[name], "function", m.implemented_by); }
});
test("no result carries a score, grade or rating", () => {
  const o = { hypothesis: H("simulated_breach"), dataFrom: after }, out = [cascade(base()), clear(net({ A: "1", B: "0" }, [["A", "B", "2"]])), historicalTail(Array.from({ length: 50 }, (_, i) => `${i}/99`), { level: "0.9", minTail: 5 }), simulatedBreach({ sigma: 0.05, periods: 2, fall: 0.05, draws: 1000, seed: 1 }, o), runScenario(spec())];
  const keys = (v) => (v && typeof v === "object" ? Object.entries(v).flatMap(([k, x]) => [k, ...keys(x)]) : []); for (const k of out.flatMap(keys)) assert.doesNotMatch(k, /score|grade|rating|band/i);
});

// ---- regressions from the independent review -------------------------------
test("review 4: agreeing priors without data give no rate", () => { const o = { hypothesis: H("event_rate"), dataFrom: after }, x = eventRate({ events: 0, exposure: 0.001, maxSpread: 2, minDataWeight: 0.5, priors: [{ shape: 1, rate: 1, basis: "A" }, { shape: 2, rate: 2, basis: "B" }] }, o); assert.equal(x.state, "abstained"); assert.equal(x.reason, "too_little_data"); });
test("review 5: a marked reserve and the claims on it count once, through nested wrappers", () => {
  const wraps = { wA: [{ underlying: "A", share: "1" }], lp: [{ underlying: "wA", share: "0.5" }, { underlying: "B", share: "0.5" }] }, h = (holder, asset, value, backs) => ({ holder, asset, value, ...(backs ? { backs } : {}) });
  const one = lookThrough([h("wrapper", "A", "100", "wA"), h("user", "wA", "100")], wraps); assert.deepEqual([one.total, one.sum_of_claims, one.counted_twice], ["100", "200", "100"]); assert.equal(lookThrough([h("wrapper", "A", "100", "wA"), h("user", "wA", "60")], wraps).total, "100");
  assert.equal(lookThrough([h("w1", "A", "70", "wA"), h("w2", "A", "30", "wA"), h("user", "wA", "100")], wraps).total, "100");
  const two = lookThrough([h("user", "lp", "100"), h("pool", "wA", "75", "lp"), h("pool", "B", "50", "lp"), h("wrapper", "A", "90", "wA")], wraps); assert.deepEqual(two.by_underlying, { A: "90", B: "50" }); assert.throws(() => lookThrough([h("x", "B", "1", "wA")], wraps), /not_a_reserve/); assert.throws(() => lookThrough([h("x", "A", "-1")]), /negative_value/);
});
test("review 6, 7, 17: no bid means no mark; a total loss does not crash; stuck debt is part of eligible debt", () => {
  const one = (o) => cascade(base({ accounts: [{ id: "a", collateral: { X: { quantity: "10", threshold: "0.8" } }, debt: "850" }], ...o })), gone = one({ shock: { prices: {}, depth_lost: "1" } }); assert.equal(gone.shortfall.value, null); assert.equal(gone.shortfall.reason, "no_bid:X"); assert.deepEqual(gone.shortfall.bounds, { lower: "0", upper: "850" }); assert.equal(gone.assets.X.best_bid, null); assert.equal(gone.stuck.joint_sale_shortfall, "850");
  const zero = one({ shock: { prices: { X: "1" }, depth_lost: "0" } }); assert.equal(zero.debt.repaid, "0"); assert.equal(zero.stuck.joint_sale_shortfall, "850"); forAll({ seed: 55, runs: 200, gen: (r) => ({ ...randomCascade(r), max_rounds: 1 }), prop: (s) => { const c = cascade(s); assert.ok(n(c.debt.still_eligible) <= n(c.debt.eligible_at_any_time) + 1e-9); } });
});
test("review 8, 11, 12, 22: unstated or unusable settings are refused", () => {
  const noise = Array.from({ length: 60 }, (_, i) => Math.sin(i * i)), l = { hypothesis: H("level_change"), dataFrom: after, seed: 1, minEach: 10, permutations: 199 }; for (const block of [undefined, 0, 1.5]) assert.throws(() => levelChange(noise, { ...l, block }), /block/); assert.throws(() => blockBootstrap(noise, mean, { seed: 1, block: 60, draws: 200 }), /eight_blocks/);
  assert.throws(() => anomalies([1, 2, 3], [9], { hypothesis: H("anomaly"), dataFrom: after }), /min_reference/); assert.throws(() => simulatedBreach({ sigma: 0.05, periods: 1.5, fall: 0.05, draws: 1000, seed: 1 }, { hypothesis: H("simulated_breach"), dataFrom: after }), /simulation_inputs/);
  let flagged = 0; for (let s = 0; s < 3000; s++) { const r = prng(9000 + s); if (anomalies(Array.from({ length: 100 }, () => r.normal()), [r.normal()], { hypothesis: H("anomaly"), dataFrom: after, minReference: 100 }).points[0].flagged) flagged++; } assert.ok(flagged / 3000 < 0.08, `${flagged}/3000 at a nominal 5%`);
});
test("review 9, 10, 21: gaps that hide a move, two feeds under one position, and collinear samples", () => {
  assert.equal(volatility(series([5, 5, null, 9, 9]), { ...G, minReturns: 2 }).reason, "movement_only_across_gaps"); const e = (position_id, source_id, value = "100") => ({ position_id, holder: position_id, source_id, value }), src = { f1: { upstream_group: "U" }, f2: { upstream_group: "U" }, f3: { upstream_group: "V" } };
  assert.deepEqual(commonOracle([e("p", "f1"), e("p", "f2"), e("q", "f3")], src).map((g) => [g.group, g.value, g.share]), [["U", "100", "1/2"], ["V", "100", "1/2"]]); assert.throws(() => commonOracle([e("p", "f1"), e("p", "f2", "5")], src), /conflict/); const c = correlation([1, 2, 3, 4], [2, 4, 6, 8], { minPairs: 4 }); assert.equal(c.reason, "collinear_sample"); assert.deepEqual(c.interval, { lower: -1, upper: 1 });
});
test("review 16: a self-supporting ring is flagged as not unique", () => { assert.equal(clear(net({ A: "0", B: "0" }, [["A", "B", "10"], ["B", "A", "10"]])).unique, false); assert.equal(clear(net({ A: "0", B: "1" }, [["A", "B", "10"], ["B", "A", "10"]])).unique, true); });
test("seeded methods record their seed; other methods refuse one", () => { const s = { id: "m", method: "simulated-breach/1", seed: 7, evidence: spec().evidence, assumptions: ["log-normal"], input: { parameters: { sigma: 0.05, periods: 2, fall: 0.05, draws: 1000 }, gate: { hypothesis: H("simulated_breach"), dataFrom: after } } }, a = runScenario(s); assert.equal(a.result.seed, 7); assert.equal(reproduce(JSON.parse(JSON.stringify(a))).reproduced, true); assert.throws(() => runScenario({ ...s, seed: null }), /seed_required/); assert.throws(() => runScenario(spec({ seed: 3 })), /uses_no_seed/); });
test("second review: the shortfall uses the best remaining bid even when nothing sells", () => { const b = base({ accounts: [{ id: "a", collateral: { X: { quantity: "1", threshold: "0.8" } }, debt: "90" }], shock: { prices: {}, depth_lost: "0" } }); b.assets = structuredClone(b.assets); b.assets.X.price = "100"; b.assets.X.bids = [{ price: "50", size: "10" }]; const c = cascade(b); assert.equal(c.shortfall.value, "40"); assert.equal(c.shortfall.basis, "best remaining bid"); assert.equal(c.stuck.joint_sale_shortfall, "40"); });
test("second review: uniqueness is exact, against bounds that meet or stay apart", () => {
  assert.equal(clear(net({ X: "10", A: "0", B: "0" }, [["X", "A", "10"], ["A", "B", "5"], ["B", "A", "5"]])).unique, true); let apart = 0;
  forAll({ seed: 77, runs: 300, gen: (r) => { const ids = ["A", "B", "C", "D"], e = Object.fromEntries(ids.map((x) => [x, String(r.bool(0.7) ? 0 : r.int(1, 9))])), o = []; for (const a of ids) for (const b of ids) if (a !== b && r.bool(0.35)) o.push([a, b, String(r.int(1, 9))]); return net(e, o); }, prop: (g) => { const c = clear(g); if (c.state !== "cleared") return true; const wide = Number(n(iterate(g, { maxIterations: 400, tolerance: "0.000001" }).widest)) > 0.01; if (wide) apart++; return c.unique === !wide || `unique ${c.unique}, bounds apart ${wide}`; } }); assert.ok(apart > 10, `${apart}`);
});
test("second review: gamma quantiles hold at extreme shapes", () => { const s = 1e8, z = -1.959963984540054, wh = s * (1 - 1 / (9 * s) + z / Math.sqrt(9 * s)) ** 3; near(gammaQuantile(0.025, s) / wh, 1, 1e-8); const q = gammaQuantile(0.025, 0.01); assert.ok(q > 1e-162 && q < 1e-158, String(q)); assert.throws(() => gammaCdf(2e9, 1), /shape_out_of_range/); });
