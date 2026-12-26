// Compound III and Morpho Blue references: hand cases, a second implementation and general properties.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { fallPpm, liquidationPrice } from "../../../src/domain/lending/boundary.mjs";
import * as comet from "../../../src/domain/lending/comet.mjs";
import { WAD } from "../../../src/domain/lending/fixed.mjs";
import * as blue from "../../../src/domain/lending/morpho.mjs";
import { fromUnits, rescale, toUnits } from "../../../src/domain/lending/units.mjs";
import { prng } from "../../../evaluation/network-coverage/generate.mjs";

const pct = (n) => (BigInt(n) * WAD) / 100n, E8 = 10n ** 8n, USDC = 10n ** 6n;
const asset = (o = {}) => ({ balance: WAD, price: 1000n * E8, scale: WAD, borrowFactor: pct(80), liquidateFactor: pct(90), liquidationFactor: pct(95), ...o });
const acct = (debt, assets, o = {}) => ({ principal: BigInt(debt), borrowIndex: comet.INDEX_SCALE, base: { price: E8, scale: USDC }, assets, ...o });
const book = (o = {}) => ({ borrowAssets: 1000n * USDC, borrowShares: 1000n * USDC * blue.VIRTUAL_SHARES, lltv: pct(80), ...o });

test("Comet: liquidation starts below the threshold, not at it", () => {
  // 1 unit at 1,000 with 90%: the limit is a debt value of 900.
  assert.equal(comet.account(acct(900n * USDC, [asset()])).liquidatable, false); assert.equal(comet.account(acct(900n * USDC + 1n, [asset()])).liquidatable, true);
  assert.equal(comet.account(acct(800n * USDC, [asset()])).collateralized, true); assert.equal(comet.account(acct(800n * USDC + 1n, [asset()])).collateralized, false, "borrowing stops earlier than liquidation starts");
  assert.equal(comet.account(acct(300n * USDC, [asset()])).capacity, 500n * USDC); assert.equal(comet.account(acct(0n, [])).liquidatable, false); assert.equal(comet.account(acct(0n, [asset()])).health, null);
});
test("Comet: a debt worth less than one price unit is not liquidatable, because its value rounds down to zero", () => {
  const a = comet.account(acct(1n, [], { base: { price: E8, scale: WAD } })); assert.deepEqual([a.debt, a.debtValue, a.liquidatable], [1n, 0n, false]);
});
test("Comet: an unread price or balance is refused, never counted as zero", () => {
  for (const [bad, code] of [[{ price: null }, /missing_price/], [{ price: 0n }, /missing_price/], [{ price: -1n }, /missing_price/], [{ balance: null }, /missing_balance/], [{ balance: undefined }, /missing_balance/], [{ borrowFactor: pct(95) }, /bad_factor/], [{ liquidateFactor: 2n * WAD }, /bad_factor/]]) assert.throws(() => comet.account(acct(1n, [asset(), asset(bad)])), code);
  assert.throws(() => comet.account(acct(1n, [], { base: { price: 0n, scale: USDC } })), /missing_price/); assert.throws(() => comet.account(acct(-1n, [])), /bad_principal/);
  assert.doesNotThrow(() => comet.account(acct(1n, [asset({ balance: 0n, price: null })])), "an asset that is not held needs no price");
});
test("Comet: interest is simple inside one accrual and compounds at each", () => {
  const curve = { base: 0n, low: 0n, high: 0n, kink: pct(80) }, m = { supplyIndex: comet.INDEX_SCALE, borrowIndex: comet.INDEX_SCALE, supplyBase: 100n, borrowBase: 50n, supply: curve, borrow: { ...curve, base: 10n ** 12n } }; // one millionth each second
  assert.equal(comet.accrue(m, 100_000n).borrowIndex, 1_100_000_000_000_000n); assert.equal(comet.accrue(comet.accrue(m, 50_000n), 50_000n).borrowIndex, 1_102_500_000_000_000n);
  assert.equal(comet.accrue(m, 0n), m); assert.throws(() => comet.accrue(m, -1n), /time_reversed/);
  const k = { base: 1n * 10n ** 9n, low: 2n * 10n ** 9n, high: 50n * 10n ** 9n, kink: pct(80) }, at = (borrowBase) => comet.rates({ ...m, borrowBase, borrow: k });
  assert.equal(at(80n).borrowRate, 2_600_000_000n, "the kink belongs to the low slope"); assert.equal(at(90n).borrowRate, 7_600_000_000n); assert.equal(comet.rates({ ...m, supplyBase: 0n }).utilization, 0n);
});
test("Comet: absorb takes all collateral, and the rest is a shortfall or a balance", () => {
  // Value 1,000 x 95% = 950. Debt 920 leaves 30 to the account. Debt 1,000 leaves 50 to the reserves.
  assert.deepEqual(comet.absorb(acct(920n * USDC, [asset()])), { absorbed: true, credit: 950n * E8, supplied: 30n * USDC, shortfall: 0n });
  assert.equal(comet.absorb(acct(1000n * USDC, [asset()])).shortfall, 50n * USDC); assert.deepEqual(comet.absorb(acct(900n * USDC, [asset()])), { absorbed: false });
  // Discount 60% of 5% is 3%: 970 of base buys one unit at 1,000.
  assert.equal(comet.quote({ amount: 970n * USDC, base: { price: E8, scale: USDC }, asset: asset(), storeFrontFactor: pct(60) }), WAD);
});
test("Morpho: debt rounds up with one virtual asset and a million virtual shares", () => {
  const m = { borrowAssets: 999n, borrowShares: 1_000_000n, lltv: pct(80) }; // 1000 / 2,000,000 per share
  assert.equal(blue.toAssetsUp(1n, m), 1n); assert.equal(blue.toAssetsDown(1n, m), 0n); assert.equal(blue.toAssetsUp(1_000_000n, m), 500n); assert.equal(blue.toSharesUp(1n, m), 2000n);
});
test("Morpho: the limit is included, and interest is added before the check", () => {
  const price = 125n * 10n ** 24n, m = { borrowAssets: 100n * USDC - 1n, borrowShares: 100n * USDC * 10n ** 6n - 10n ** 6n, lltv: pct(80) }, p = { shares: m.borrowShares + 10n ** 6n, collateral: WAD };
  assert.deepEqual(blue.position(p, m, price), { debt: 100n * USDC, value: 125n * USDC, limit: 100n * USDC, liquidatable: false, health: { numerator: 100n * USDC, denominator: 100n * USDC }, capacity: 0n });
  assert.equal(blue.position(p, blue.accrue(m, 10n ** 9n, 3600n), price).liquidatable, true); assert.equal(blue.position({ shares: 0n, collateral: 0n }, m, price).liquidatable, false);
  for (const bad of [null, -1n, undefined]) assert.throws(() => blue.position(p, m, bad), /missing_price/); assert.throws(() => blue.position({ shares: null, collateral: 1n }, m, price), /missing_balance/); assert.throws(() => blue.accrue(m, 1n, -1n), /time_reversed/);
});
test("Morpho: the incentive, a partial liquidation and bad debt", () => {
  // 1 / (1 - 0.3 x 0.2) = 1.0638297...; at 38.5% the cap of 1.15 holds.
  assert.equal(blue.incentive(pct(80)), 1_063_829_787_234_042_553n); assert.equal(blue.incentive((385n * WAD) / 1000n), pct(115));
  const m = book(), p = { shares: 100n * USDC * 10n ** 6n, collateral: WAD }, price = 90n * 10n ** 24n, r = blue.liquidate(p, m, price, { seize: WAD });
  assert.equal(r.liquidated, true); assert.equal(r.collateral, 0n); assert.equal(r.shares, 0n); 
  // The incentive was cut, so 90 / 1.06382... is a little above 84.6 and rounds up.
  assert.equal(r.repaid, 84_600_001n); assert.equal(r.badDebt, 15_399_999n);
  assert.equal(blue.liquidate(p, m, price, { seize: WAD / 2n }).badDebt, 0n, "collateral is left, so nothing is written off");
  assert.deepEqual(blue.liquidate(p, m, 126n * 10n ** 24n, { seize: 1n }), { liquidated: false }); assert.throws(() => blue.liquidate(p, m, price, { seize: 1n, repayShares: 1n }), /one_amount/); assert.throws(() => blue.liquidate(p, m, price, {}), /one_amount/); assert.throws(() => blue.liquidate(p, m, price, { seize: 2n * WAD }), /exceeds_position/);
});
test("Morpho: a price of zero is an answer, and it makes every debt liquidatable", () => {
  const m = { borrowAssets: 100n, borrowShares: 100_000_000n, lltv: pct(50) }, p = { shares: 100_000_000n, collateral: 200n }; assert.deepEqual([blue.position(p, m, 0n).limit, blue.position(p, m, 0n).liquidatable, blue.position({ shares: 0n, collateral: 200n }, m, 0n).liquidatable], [0n, true, false]);
  // Collateral that is worth nothing repays nothing, so the suppliers carry all of it. 10^8 shares of 10^8 + 10^6, times 101, is 100 exactly.
  const r = blue.liquidate(p, m, 0n, { seize: 200n }); assert.deepEqual([r.repaid, r.repaidShares, r.badDebt, r.shares, r.market.borrowAssets, r.market.borrowShares], [0n, 0n, 100n, 0n, 0n, 0n]);
  assert.throws(() => blue.liquidate(p, m, 0n, { repayShares: 1n }), /division_by_zero/, "the contract divides by the price here and stops"); assert.throws(() => blue.liquidate({ ...p, shares: 100_000_001n }, m, 0n, { seize: 1n }), /inconsistent_market/);
});
test("Comet: what can be borrowed counts the rounding of the new principal", () => {
  const at = (principal, borrowIndex, limit, price = 1n) => comet.account({ principal, borrowIndex, base: { price, scale: 1n }, assets: [{ balance: limit, price: 1n, scale: 1n, borrowFactor: WAD, liquidateFactor: WAD, liquidationFactor: WAD }] }).capacity;
  assert.equal(at(0n, 2n * comet.INDEX_SCALE, 1n), 0n, "borrowing one makes a principal of one, which is a debt of two"); assert.equal(at(0n, 2n * comet.INDEX_SCALE, 3n), 2n); assert.equal(at(1n, 2n * comet.INDEX_SCALE, 4n), 2n); assert.equal(at(0n, comet.INDEX_SCALE, 7n, 2n), 3n); assert.equal(at(5n, comet.INDEX_SCALE, 4n), 0n);
  const p = { principal: 1n, borrowIndex: comet.INDEX_SCALE, base: { price: 1n, scale: 1n }, assets: [] }; for (const borrowIndex of [comet.INDEX_SCALE - 1n, comet.U64_MAX + 1n, 5, undefined]) assert.throws(() => comet.account({ ...p, borrowIndex }), /bad_index/); assert.equal(comet.account({ ...p, borrowIndex: comet.U64_MAX }).liquidatable, true);
  const seized = (liquidationFactor) => comet.absorb({ ...p, principal: 100n, assets: [{ balance: 100n, price: 1n, scale: 1n, borrowFactor: 0n, liquidateFactor: 0n, liquidationFactor }] }); for (const f of [2n * WAD, WAD + 1n, -1n, undefined]) assert.throws(() => seized(f), /bad_factor/); assert.equal(seized(WAD).shortfall, 0n); assert.equal(seized(0n).shortfall, 100n);
});
test("amounts: every change of decimals is exact or names its direction", () => {
  assert.equal(toUnits("1.5", 6), 1_500_000n); assert.equal(fromUnits(1_500_000n, 6), "1.5"); assert.equal(fromUnits(5n, 0), "5"); assert.equal(toUnits("0.0000019", 6, "floor"), 1n); assert.equal(toUnits("0.0000011", 6, "ceil"), 2n);
  assert.throws(() => toUnits("0.0000011", 6), /inexact/); assert.equal(toUnits("1.50000000", 6), 1_500_000n); for (const x of ["-1", "1e3", "01", ".5", "", "1,0"]) assert.throws(() => toUnits(x, 6), /bad_amount/);
  assert.equal(rescale(1n, 6, 18), 10n ** 12n); assert.throws(() => rescale(1n, 18, 6), /inexact/); assert.equal(rescale(1n, 18, 6, "floor"), 0n); assert.equal(rescale(1n, 18, 6, "ceil"), 1n);
  for (let i = 0; i < 300; i++) { const r = prng(`units:${i}`), d = r.int(0, 18), n = BigInt(r.int(0, 2 ** 40)); assert.equal(toUnits(fromUnits(n, d), d), n); assert.equal(rescale(rescale(n, d, d + 6), d + 6, d), n); }
});

const S = (x) => JSON.parse(JSON.stringify(x, (_, v) => (typeof v === "bigint" ? String(v) : v)));
const factor = (r) => (BigInt(r.int(1, 99)) * WAD) / 100n;
function cometCase(r) {
  const assets = Array.from({ length: r.int(1, 5) }, () => { const [a, b, c] = [factor(r), factor(r), factor(r)].sort((x, y) => (x < y ? -1 : 1)); return { balance: BigInt(r.int(0, 10 ** r.int(1, 14))), price: BigInt(r.int(1, 10 ** r.int(1, 13))), scale: 10n ** BigInt(r.pick([0, 6, 8, 18])), borrowFactor: a, liquidateFactor: b, liquidationFactor: c }; });
  const p = { principal: 1n, borrowIndex: comet.INDEX_SCALE + BigInt(r.int(0, 10 ** 15)), base: { price: BigInt(r.int(9 * 10 ** 7, 11 * 10 ** 7)), scale: 10n ** BigInt(r.pick([6, 18])) }, assets };
  const near = (comet.account(p).liquidation * p.base.scale) / p.base.price, debt = near + BigInt(r.int(-3, 3));
  return { ...p, principal: debt > 0n ? comet.principalOf(debt, p.borrowIndex) : 1n };
}
function morphoCase(r) {
  const borrowAssets = BigInt(r.int(1, 2 ** 45)), m = { borrowAssets, borrowShares: borrowAssets * BigInt(r.int(9 * 10 ** 5, 10 ** 6)), lltv: factor(r) }, part = m.borrowShares / BigInt(r.int(1, 9)) + 1n, shares = part < m.borrowShares ? part : m.borrowShares, price = BigInt(r.int(1, 10 ** 9)) * 10n ** BigInt(r.int(20, 34)), rate = BigInt(r.int(0, 10 ** 10)), seconds = BigInt(r.int(0, 10 ** 6));
  const debt = blue.toAssetsUp(shares, blue.accrue(m, rate, seconds)), collateral = (((debt * WAD) / m.lltv) * blue.PRICE_SCALE) / price + BigInt(r.int(-2, 2));
  return { market: m, position: { shares, collateral: collateral > 0n ? collateral : 1n }, price, rate, seconds, part: BigInt(r.int(1, 4)) };
}
test("a second implementation agrees on 4,000 generated cases at the boundary", () => {
  const jobs = Array.from({ length: 1000 }, (_, i) => {
    const r = prng(`markets:${i}`), c = cometCase(r), curve = () => ({ base: BigInt(r.int(0, 10 ** 9)), low: BigInt(r.int(0, 10 ** 10)), high: BigInt(r.int(0, 10 ** 11)), kink: factor(r) });
    return [["comet", c], ["morpho", morphoCase(r)], ["comet_accrue", { seconds: BigInt(r.int(0, 10 ** 7)), market: { supplyIndex: c.borrowIndex, borrowIndex: c.borrowIndex + 7n, supplyBase: BigInt(r.int(0, 10 ** 12)), borrowBase: BigInt(r.int(0, 10 ** 12)), supply: curve(), borrow: curve() } }], ["quote", { amount: BigInt(r.int(0, 10 ** 12)), base: c.base, asset: { ...c.assets[0], price: c.assets[0].price + 100n }, storeFrontFactor: factor(r) }]];
  }).flat();
  const mine = jobs.map(([kind, x]) => {
    if (kind === "comet") { const { health, collateralized, ...a } = comet.account(x), b = comet.absorb(x); assert.equal(collateralized, x.principal === 0n || a.borrowing >= a.debtValue); if (b.absorbed) { a.absorb = { credit: b.credit, supplied: b.supplied, shortfall: b.shortfall }; } assert.equal(health === null, a.debtValue === 0n); return a; }
    if (kind === "comet_accrue") { const a = comet.accrue(x.market, x.seconds); return { utilization: comet.rates(x.market).utilization, supplyIndex: a.supplyIndex, borrowIndex: a.borrowIndex }; }
    if (kind === "quote") return comet.quote(x);
    const m = blue.accrue(x.market, x.rate, x.seconds), { value: _value, health: _health, ...a } = blue.position(x.position, m, x.price), out = { borrowAssets: m.borrowAssets, ...a }, seize = x.position.collateral / x.part || 1n;
    if (a.liquidatable) { try { const l = blue.liquidate(x.position, m, x.price, { seize }); out.liquidate = { repaid: l.repaid, repaidShares: l.repaidShares, badDebt: l.badDebt, shares: l.shares }; } catch (e) { out.liquidate = e.code; } }
    return out;
  });
  const r = spawnSync("python3", ["-I", fileURLToPath(new URL("./markets_reference.py", import.meta.url))], { input: JSON.stringify(S(jobs)), encoding: "utf8", maxBuffer: 2 ** 28 }); assert.equal(r.status, 0, r.stderr);
  assert.deepEqual(S(mine), JSON.parse(r.stdout));
  const n = (f) => mine.filter(f).length; assert.ok(n((x) => x.liquidatable === true) > 300); assert.ok(n((x) => x.liquidatable === false) > 300);
});
test("the liquidation price is exact: liquidatable at it and not one unit above", () => {
  let found = 0;
  for (let i = 0; i < 400; i++) {
    const r = prng(`boundary:${i}`), c = cometCase(r), at = (price) => comet.account({ ...c, assets: [{ ...c.assets[0], price }, ...c.assets.slice(1)] }).liquidatable, now = c.assets[0].price, x = liquidationPrice(at, now);
    if (x.already) assert.equal(at(now), true); else if (x.at === null) assert.equal(at(1n), false); else { found++; assert.equal(at(x.at), true); assert.equal(at(x.at + 1n), false); }
    const m = morphoCase(r), mk = blue.accrue(m.market, m.rate, m.seconds), y = liquidationPrice((p) => blue.position(m.position, mk, p).liquidatable, m.price * 2n, { lowest: 0n }); if (y.at === null) assert.equal(blue.position(m.position, mk, 0n).liquidatable, false); else if (y.at !== undefined) { found++; assert.equal(blue.position(m.position, mk, y.at).liquidatable, true); assert.equal(blue.position(m.position, mk, y.at + 1n).liquidatable, false); }
  }
  const only = (p) => p === 0n; assert.deepEqual(liquidationPrice(only, 9n, { lowest: 0n }), { at: 0n }, "safe at 1 and not at 0"); assert.deepEqual(liquidationPrice(only, 9n), { at: null }); for (const lowest of [2n, -1n, 0]) assert.throws(() => liquidationPrice(only, 9n, { lowest }), /bad_lowest_price/);
  assert.ok(found > 300); assert.equal(fallPpm(1000n * E8, 750n * E8), 250_000n); assert.throws(() => liquidationPrice(() => true, null), /missing_price/);
});
test("more collateral, a higher price or less debt never makes a Comet or Morpho position worse", () => {
  for (let i = 0; i < 500; i++) {
    const r = prng(`mono:${i}`), c = cometCase(r), a = comet.account(c), more = (o) => comet.account({ ...c, assets: [{ ...c.assets[0], ...o }, ...c.assets.slice(1)] });
    for (const b of [more({ balance: c.assets[0].balance + 1n }), more({ price: c.assets[0].price + 1n })]) if (!a.liquidatable) assert.equal(b.liquidatable, false);
    const m = morphoCase(r); if (!blue.position(m.position, m.market, m.price).liquidatable) for (const [p, price] of [[{ ...m.position, collateral: m.position.collateral + 1n }, m.price], [m.position, m.price + 1n], [{ ...m.position, shares: m.position.shares - 1n }, m.price]]) assert.equal(blue.position(p, m.market, price).liquidatable, false);
  }
});
// ---- gaps found by the mutation run -----------------------------------------
test("Morpho: a liquidation by shares, up to the last share, by hand", () => {
  // One share is one millionth of a unit. At price 90 the collateral of 1 is worth 90 against a debt of 100.
  const m = book(), p = { shares: 100n * USDC * 10n ** 6n, collateral: WAD }, price = 90n * 10n ** 24n, half = blue.liquidate(p, m, price, { repayShares: 50n * USDC * 10n ** 6n });
  assert.equal(half.repaid, 50n * USDC); assert.equal(half.seized, ((50n * USDC * 1_063_829_787_234_042_553n) / WAD) * 10n ** 36n / price); assert.equal(half.badDebt, 0n); assert.equal(half.shares, 50n * USDC * 10n ** 6n); assert.equal(half.market.borrowAssets, 950n * USDC); assert.equal(half.collateral, WAD - half.seized);
  assert.throws(() => blue.liquidate(p, m, price, { repayShares: 100n * USDC * 10n ** 6n }), /exceeds_position/, "more collateral than there is"); const rich = { shares: p.shares, collateral: 13n * WAD / 10n }; assert.equal(blue.liquidate(rich, m, price, { repayShares: p.shares }).shares, 0n, "every share can be repaid"); assert.throws(() => blue.liquidate(rich, m, price, { repayShares: p.shares + 1n }), /exceeds_position/);
  for (const part of [{ seize: -1n }, { repayShares: -1n }, { seize: 1n, repayShares: -1n }]) assert.throws(() => blue.liquidate(p, m, price, part), /one_amount/);
  assert.deepEqual(blue.accrue(m, 5n, 0n), m); for (const lltv of [0n, WAD, -1n]) assert.throws(() => blue.position(p, { ...m, lltv }, price), /bad_factor/);
});
test("Comet: exact limits of factors, indices and the principal of a debt", () => {
  const curve = { base: 0n, low: 0n, high: 0n, kink: pct(80) }, m = { supplyIndex: comet.INDEX_SCALE, borrowIndex: (1n << 64n) - 1n, supplyBase: 100n, borrowBase: 50n, supply: curve, borrow: curve }; assert.equal(comet.accrue(m, 1n).borrowIndex, 18_446_744_073_709_551_615n); assert.throws(() => comet.accrue({ ...m, borrowIndex: 1n << 64n }, 1n), /u64_overflow/);
  assert.equal(comet.principalOf(10n, 3n * comet.INDEX_SCALE), 4n); assert.equal(comet.debtOf(4n, 3n * comet.INDEX_SCALE), 12n);
  for (const o of [{ borrowFactor: pct(90) }, { borrowFactor: 0n }, { liquidateFactor: WAD }]) assert.doesNotThrow(() => comet.account(acct(1n, [asset(o)])), JSON.stringify(Object.keys(o))); assert.throws(() => comet.account(acct(1n, [asset({ borrowFactor: -1n })])), /bad_factor/);
});
test("units and prices at their limits", () => {
  assert.equal(rescale(1n, 0, 77), 10n ** 77n); for (const d of [78, -1, 0.5, "6", undefined]) assert.throws(() => toUnits("1", d), /bad_decimals/, String(d)); for (const p of [0n, -1n, 5, undefined]) assert.throws(() => liquidationPrice(() => false, p), /missing_price/, String(p)); assert.deepEqual(liquidationPrice(() => true, 1n), { already: true }); assert.deepEqual(liquidationPrice((x) => x < 2n, 2n), { at: 1n });
});
