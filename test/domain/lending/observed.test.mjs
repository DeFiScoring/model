// Failed, stale and mixed reads. The general test puts possible values in the
// place of unread ones and asks the full reference, so it does not repeat the
// bounds that it checks.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import * as comet from "../../../src/domain/lending/comet.mjs";
import * as blue from "../../../src/domain/lending/morpho.mjs";
import { WAD } from "../../../src/domain/lending/fixed.mjs";
import { change, cometPosition, morphoPosition, positions, readingProblem } from "../../../src/domain/lending/observed.mjs";
import { oraclePrice } from "../../../src/domain/lending/morpho-oracle.mjs";
import { VERSIONS, methodFor } from "../../../src/domain/lending/versions.mjs";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { prng } from "../../../evaluation/network-coverage/generate.mjs";

const ctx = { block: 100, as_of: 10_000, max_price_age: 3_600 }, pct = (n) => (BigInt(n) * WAD) / 100n, E8 = 10n ** 8n, USDC = 10n ** 6n;
const ok = (value, o = {}) => ({ status: "observed", value, block: 100, ...o }), px = (value, updated_at = 9_000) => ok(value, { updated_at }), failed = { status: "failed", reason: "timeout" };
const asset = (o = {}) => ({ id: "weth", balance: ok(WAD), price: px(1000n * E8), scale: WAD, liquidateFactor: pct(90), ...o });
const comp = (debt, assets, o = {}) => ({ id: "comp", principal: ok(debt), borrow_index: ok(comet.INDEX_SCALE), base: { price: px(E8), scale: USDC }, assets, assets_listed: true, ...o });
const book = (o = {}) => ({ borrowAssets: ok(1000n * USDC), borrowShares: ok(1000n * USDC * blue.VIRTUAL_SHARES), last_update: ok(10_000n), rate: ok(0n), ...o });
// 1 ether of collateral at 1,000 with 80%: the limit is a debt of 800.
const morpho = (debt, o = {}, m = {}) => ({ id: "morpho", shares: ok(debt * USDC * blue.VIRTUAL_SHARES), collateral: ok(WAD), price: px(1000n * 10n ** 24n), lltv: pct(80), market: book(m), ...o });
const says = (r) => [r.contract.liquidatable, r.current.liquidatable];

test("complete reads give the verdict of the reference", () => {
  const c = cometPosition(comp(900n * USDC, [asset()]), ctx); assert.equal(c.state, "complete"); assert.deepEqual(c.current, { liquidatable: false, health: { lower: "1", upper: "1" } }); assert.deepEqual(says(cometPosition(comp(900n * USDC + 1n, [asset()]), ctx)), [true, true]);
  const m = morphoPosition(morpho(400n), ctx); assert.equal(m.state, "complete"); assert.deepEqual(m.current, { liquidatable: false, health: { lower: "2", upper: "2" } }); assert.deepEqual(says(morphoPosition(morpho(801n), ctx)), [true, true]);
});
test("Comet: an unread collateral is neither zero nor enough", () => {
  const second = asset({ id: "wbtc", balance: failed });
  const low = cometPosition(comp(950n * USDC, [asset(), second]), ctx); assert.deepEqual(says(low), [null, null]); assert.deepEqual(low.current.health, { lower: "18/19", upper: null }); assert.deepEqual(low.unread, [{ field: "wbtc.balance", reason: "timeout" }]); assert.equal(low.state, "partial");
  assert.deepEqual(says(cometPosition(comp(900n * USDC, [asset(), second]), ctx)), [false, false], "the collateral that was read is enough alone");
  assert.deepEqual(says(cometPosition(comp(950n * USDC, [asset()], { assets_listed: false }), ctx)), [null, null]);
  assert.deepEqual(says(cometPosition(comp(950n * USDC, [asset(), { ...second, liquidateFactor: 0n }]), ctx)), [true, true], "it could not back the debt anyway");
  assert.deepEqual(says(cometPosition(comp(950n * USDC, [asset(), asset({ id: "none", balance: ok(0n), price: failed })]), ctx)), [true, true], "an asset that is not held needs no price");
});
test("Comet: an unread debt, index or base price", () => {
  assert.deepEqual(says(cometPosition(comp(1n, [asset()], { principal: failed }), ctx)), [null, null]); assert.deepEqual(says(cometPosition(comp(0n, [asset({ balance: failed })], { borrow_index: failed, base: { price: failed, scale: USDC } }), ctx)), [false, false], "no debt, whatever else failed");
  assert.deepEqual(says(cometPosition(comp(901n * USDC, [asset()], { borrow_index: failed }), ctx)), [true, true], "an index is at least one"); assert.deepEqual(says(cometPosition(comp(899n * USDC, [asset()], { borrow_index: failed }), ctx)), [null, null]);
  assert.deepEqual(says(cometPosition(comp(1n, [asset()], { borrow_index: failed }), ctx)), [false, false], "even the largest index keeps this debt small"); assert.deepEqual(says(cometPosition(comp(1n, [asset()], { base: { price: failed, scale: USDC } }), ctx)), [null, null]);
});
test("Morpho: an unread rate leaves the debt without an upper end", () => {
  const old = { last_update: ok(9_000n), rate: failed }; assert.deepEqual(says(morphoPosition(morpho(400n, {}, old), ctx)), [null, null]); assert.deepEqual(says(morphoPosition(morpho(801n, {}, old), ctx)), [true, true], "too much debt before any interest");
  assert.deepEqual(says(morphoPosition(morpho(400n, {}, { rate: failed }), ctx)), [false, false], "no time has passed"); assert.deepEqual(says(morphoPosition(morpho(400n, {}, { last_update: failed, rate: ok(1n) }), ctx)), [null, null]);
  const interest = { last_update: ok(9_000n), rate: ok(10n ** 12n) }; assert.deepEqual(says(morphoPosition(morpho(799n), ctx)), [false, false]); assert.deepEqual(says(morphoPosition(morpho(799n, {}, interest), ctx)), [false, false]); assert.deepEqual(says(morphoPosition(morpho(800n, {}, interest), ctx)), [true, true], "0.1% of interest");
});
test("Morpho: a price of zero is a reading, and an unread price can be zero", () => {
  const rich = { collateral: ok(10n ** 37n), lltv: pct(50) }, one = (o) => says(morphoPosition({ ...morpho(1n, { ...rich, ...o }), shares: ok(1n) }, ctx)); assert.deepEqual(one({ price: px(1n) }), [false, false], "the smallest price above zero is enough for this much collateral");
  assert.deepEqual(one({ price: failed }), [null, null], "so an unread price decides, because it can be zero"); assert.deepEqual(one({ price: px(0n) }), [true, true]); assert.deepEqual(one({ price: ok(0n) }), [null, null], "without its time it is not a usable reading");
  assert.deepEqual(one({ price: px(0n), collateral: failed }), [true, true], "no amount of worthless collateral covers a debt");
  assert.deepEqual(says(cometPosition(comp(1n, [asset({ price: px(0n) })]), ctx)), [null, null], "Compound's own feed never gives zero, so there it counts as unread");
});
test("Morpho: collateral, shares and totals", () => {
  assert.deepEqual(says(morphoPosition(morpho(1n, { collateral: failed }), ctx)), [null, null]); assert.deepEqual(says(morphoPosition(morpho(1n, { collateral: ok(0n), price: failed }, { borrowAssets: failed }), ctx)), [true, true], "a debt with no collateral");
  assert.deepEqual(says(morphoPosition(morpho(1n, { shares: failed }), ctx)), [null, null]); assert.deepEqual(says(morphoPosition(morpho(1n, { shares: failed, collateral: ok(0n) }), ctx)), [null, null], "perhaps there is no debt"); assert.deepEqual(says(morphoPosition(morpho(0n, { collateral: failed, price: failed }), ctx)), [false, false]); assert.deepEqual(says(morphoPosition(morpho(801n, {}, { borrowShares: failed }), ctx)), [null, null]);
});
test("a price that is too old: the contract still uses it, and the current verdict does not", () => {
  const c = cometPosition(comp(950n * USDC, [asset({ price: px(1000n * E8, 6_399) })]), ctx); assert.deepEqual(says(c), [true, null]); assert.deepEqual(c.unread, [{ field: "weth.price", reason: "stale" }]);
  assert.deepEqual(says(cometPosition(comp(950n * USDC, [asset({ price: px(1000n * E8, 6_400) })]), ctx)), [true, true], "exactly at the limit is in time"); assert.deepEqual(says(morphoPosition(morpho(400n, { price: px(1000n * 10n ** 24n, 0) }), ctx)), [false, null]);
});
test("a reading says why it cannot be used", () => {
  for (const [r, why, o] of [[null, "missing"], [undefined, "missing"], [{ status: "failed" }, "missing"], [{ status: "failed", reason: "" }, "missing"], [failed, "timeout"], [ok(5), "malformed"], [ok(null), "malformed"], [ok(1n, { block: 99 }), "other_block"], [ok(-1n), "not_positive"], [ok(0n), null], [px(0n), "not_positive", { price: true }], [ok(1n), "malformed", { price: true }], [px(1n, 10_001), "future", { price: true }], [px(1n, 10_000), null, { price: true }]]) assert.equal(readingProblem(r, ctx, o), why);
  assert.deepEqual(says(cometPosition(comp(950n * USDC, [asset({ balance: ok(WAD, { block: 101 }) })]), ctx)), [null, null], "a balance of another block belongs to another state");
});
test("ambiguous input is refused", () => {
  for (const [f, code] of [[() => cometPosition(comp(1n, [asset(), asset()]), ctx), /asset_listed_twice/], [() => cometPosition(comp(1n, [], { assets_listed: undefined }), ctx), /assets_listed_required/], [() => cometPosition(comp(1n, []), {}), /context_required/], [() => cometPosition(comp(1n, [asset({ scale: 0n })]), ctx), /bad_scale/], [() => cometPosition(comp(1n, [], { base: { price: px(1n), scale: 0n } }), ctx), /bad_scale/], [() => cometPosition(comp(1n, [asset({ liquidateFactor: 2n * WAD })]), ctx), /bad_factor/], [() => cometPosition(comp(1n, [], { borrow_index: ok(1n) }), ctx), /bad_index/], [() => morphoPosition(morpho(1n, { lltv: 0n }), ctx), /bad_factor/], [() => morphoPosition(morpho(1n, {}, { last_update: ok(10_001n) }), ctx), /time_reversed/]]) assert.throws(f, code);
});
const good = (id, h) => ({ id, current: { liquidatable: false, health: { lower: h, upper: h } }, contract: { liquidatable: false, health: { lower: h, upper: h } } }), all = [{ id: "comp", complete: true }, { id: "morpho", complete: true }];
test("several positions: never pooled, and a market that did not answer is not an empty market", () => {
  const safe = positions([good("a", "3"), good("b", "3/2")], all); assert.deepEqual([safe.state, safe.lowest_health.exact, safe.pooled_health], ["no_breach", "3/2", null]);
  const half = positions([good("a", "3")], [all[0], { id: "morpho", complete: false }]); assert.deepEqual([half.state, half.unanswered, half.lowest_health], ["undetermined", ["morpho"], { exact: null, at_most: "3" }], "3 is the lowest that was seen, not the lowest");
  const open = { id: "b", current: { liquidatable: null, health: { lower: "1/2", upper: null } } }; assert.deepEqual(positions([good("a", "3"), open], all).undetermined, ["b"]); assert.equal(positions([good("a", "3"), open], all).lowest_health.exact, null);
  const bad = positions([good("a", "3"), open, { id: "c", current: { liquidatable: true, health: { lower: "1/2", upper: "1/2" } } }], [{ id: "comp", complete: false }]); assert.deepEqual([bad.state, bad.breached], ["breach", ["c"]], "a certain breach stays one");
  const none = positions([{ id: "d", current: { liquidatable: false, health: { lower: null, upper: null } } }], all); assert.deepEqual([none.state, none.lowest_health.exact], ["no_breach", null], "no debt has no health factor");
  assert.throws(() => positions([good("a", "3"), good("a", "3")], all), /position_listed_twice/); assert.throws(() => positions([], []), /search_result_required/); assert.throws(() => positions([], all, "x"), /unknown_verdict/);
});
test("a failed read never looks like a fall of the health factor", () => {
  // The same account twice. At the second time one of two collaterals was not read.
  const both = (second) => positions([cometPosition(comp(1_000n * USDC, [asset(), asset({ id: "wbtc", balance: second })]), ctx)], all), first = both(ok(WAD)), second = both(failed);
  assert.equal(first.lowest_health.exact, "9/5"); assert.deepEqual(change(first, second), { state: "not_comparable", reason: "later_not_exact", by: null }); assert.equal(change(second, first).reason, "earlier_not_exact"); assert.deepEqual(change(first, both(ok(WAD / 2n))), { state: "comparable", reason: null, by: "-9/20" });
});

/** Calls f with every combination: a field that was read has one value, an unread one has all of its extremes. */
const each = (fields, f) => { const names = Object.keys(fields), go = (i, x) => { if (i === names.length) return f(x); const [r, xs] = fields[names[i]]; for (const v of r.status === "observed" ? [r.value] : xs) go(i + 1, { ...x, [names[i]]: v }); }; go(0, {}); };
const pick = (r, xs) => xs[r.int(0, xs.length - 1)], big = (r, a, b) => BigInt(r.int(a, b));
test("property: a verdict holds for every value of the unread fields, and none is withheld without need", () => {
  let sure = 0, open = 0;
  for (let i = 0; i < 1500; i++) {
    const r = prng(`observed:${i}`), truth = comp(big(r, 0, 3) * big(r, 1, 900) * USDC, Array.from({ length: 2 }, (_, k) => asset({ id: `x${k}`, balance: ok(big(r, 0, 2) * WAD / 2n), price: px(big(r, 1, 1000) * E8), liquidateFactor: pct(pick(r, [0, 50, 90])) })), { borrow_index: ok(comet.INDEX_SCALE + big(r, 0, 10 ** 9)) });
    const hide = (x) => (r.int(0, 3) === 0 ? failed : x), seen = { ...truth, principal: hide(truth.principal), borrow_index: hide(truth.borrow_index), base: { ...truth.base, price: hide(truth.base.price) }, assets: truth.assets.map((a) => ({ ...a, balance: hide(a.balance), price: hide(a.price) })) };
    const v = cometPosition(seen, ctx).current.liquidatable, found = new Set(), balances = [0n, WAD, 10n ** 43n], prices = [1n, E8, 10n ** 30n], [a, b] = seen.assets;
    each({ principal: [seen.principal, [0n, 1n, 10n ** 9n, 10n ** 25n]], index: [seen.borrow_index, [comet.INDEX_SCALE, comet.INDEX_SCALE * 2n, comet.U64_MAX]], base: [seen.base.price, [1n, E8, 10n ** 20n]], a0: [a.balance, balances], a1: [a.price, prices], b0: [b.balance, balances], b1: [b.price, prices] }, (x) => { const leg = (l, balance, price) => ({ ...l, borrowFactor: 0n, liquidationFactor: WAD, balance, price }); found.add(comet.account({ principal: x.principal, borrowIndex: x.index, base: { scale: USDC, price: x.base }, assets: [leg(a, x.a0, x.a1), leg(b, x.b0, x.b1)] }).liquidatable); });
    if (v === null) { open++; assert.equal(found.size, 2, `case ${i}: withheld, but only one verdict is possible`); } else { sure++; assert.deepEqual([...found], [v], `case ${i}`); }
  }
  assert.ok(sure > 300 && open > 300, `${sure} ${open}`);
});
test("property: the same for Morpho", () => {
  const NOW = 1_700_000_000, late = { ...ctx, as_of: NOW, max_price_age: NOW };
  let sure = 0, open = 0;
  for (let i = 0; i < 1500; i++) {
    const r = prng(`observed-morpho:${i}`), truth = morpho(big(r, 0, 2) * big(r, 1, 900), { collateral: ok(big(r, 0, 2) * WAD / 2n), price: px(big(r, 0, 9) === 0n ? 0n : big(r, 1, 1500) * 10n ** 24n) }, { last_update: ok(BigInt(NOW) - big(r, 0, 1) * 5_000n), rate: ok(big(r, 0, 10 ** 12)) }), hide = (x) => (r.int(0, 3) === 0 ? failed : x), T = truth.market;
    const seen = { ...truth, shares: hide(truth.shares), collateral: hide(truth.collateral), price: hide(truth.price), market: { borrowAssets: hide(T.borrowAssets), borrowShares: hide(T.borrowShares), last_update: hide(T.last_update), rate: hide(T.rate) } }, m = seen.market;
    const v = morphoPosition(seen, late).current.liquidatable, found = new Set();
    each({ A: [m.borrowAssets, [0n, 10n ** 9n, 10n ** 25n]], S: [m.borrowShares, [0n, 10n ** 15n, 10n ** 32n]], rate: [m.rate, [0n, 10n ** 11n, WAD]], last: [m.last_update, [BigInt(NOW), BigInt(NOW - 1), 0n]], shares: [seen.shares, [0n, 1n, 10n ** 22n]], collateral: [seen.collateral, [0n, WAD, 10n ** 35n]], price: [seen.price, [0n, 1n, 10n ** 27n, 10n ** 40n]] }, (x) => { const mk = blue.accrue({ borrowAssets: x.A, borrowShares: x.S, lltv: truth.lltv }, x.rate, BigInt(NOW) - x.last); found.add(blue.position({ shares: x.shares, collateral: x.collateral }, mk, x.price).liquidatable); });
    if (v === null) { open++; assert.equal(found.size, 2, `case ${i}: withheld, but only one verdict is possible`); } else { sure++; assert.deepEqual([...found], [v], `case ${i}`); }
  }
  assert.ok(sure > 300 && open > 300, `${sure} ${open}`);
});

const text = (h) => (h === null ? null : R.toString(R.rat(h.numerator, h.denominator))), seen = (v) => [v.liquidatable, v.health.lower, v.health.upper];
test("property: amounts of a few units, where every rounding step shows, give the reference's exact health", () => {
  let near = 0; const S = 1000n, odd = (r) => big(r, 1, 97);
  for (let i = 0; i < 3000; i++) {
    const r = prng(`uneven:${i}`), leg = (k) => asset({ id: `x${k}`, balance: ok(odd(r)), price: px(odd(r)), scale: 7n, liquidateFactor: WAD * 5n / 7n }), p = comp(odd(r) * 9n, [leg(0), leg(1)], { borrow_index: ok(comet.INDEX_SCALE + big(r, 0, 10 ** 9) * 10n ** 6n), base: { price: px(odd(r)), scale: 13n } });
    const want = comet.account({ principal: p.principal.value, borrowIndex: p.borrow_index.value, base: { scale: 13n, price: p.base.price.value }, assets: p.assets.map((a) => ({ ...a, borrowFactor: 0n, liquidationFactor: WAD, balance: a.balance.value, price: a.price.value })) }); assert.deepEqual(seen(cometPosition(p, ctx).current), [want.liquidatable, text(want.health), text(want.health)], `comet ${i}`);
    const m = morpho(0n, { shares: ok(odd(r) * S * 1000n), collateral: ok(odd(r) * S), price: px(odd(r) * blue.PRICE_SCALE / 7n), lltv: WAD * 5n / 7n }, { borrowAssets: ok(odd(r) * S), borrowShares: ok(odd(r) * S * 1000n) }), w = blue.position({ shares: m.shares.value, collateral: m.collateral.value }, { borrowAssets: m.market.borrowAssets.value, borrowShares: m.market.borrowShares.value, lltv: m.lltv }, m.price.value);
    assert.deepEqual(seen(morphoPosition(m, ctx).current), [w.liquidatable, text(w.health), text(w.health)], `morpho ${i}`); if (want.liquidation - want.debtValue < 5n && want.debtValue - want.liquidation < 5n) near++;
  }
  assert.ok(near > 10, `${near} close to the limit`);
});
test("the ends of each allowed range, and just outside", () => {
  for (const c of [{ ...ctx, block: -1 }, { ...ctx, block: 1.5 }, { ...ctx, block: undefined }, { ...ctx, as_of: -1 }, { ...ctx, as_of: 1.5 }, { ...ctx, as_of: undefined }, { ...ctx, max_price_age: -1 }, { ...ctx, max_price_age: undefined }]) assert.throws(() => cometPosition(comp(1n, []), c), /context_required/);
  const zero = { block: 0, as_of: 0, max_price_age: 0 }, at = (value, o = {}) => ok(value, { block: 0, ...o }); assert.equal(cometPosition(comp(1n, [], { principal: at(1n), borrow_index: at(comet.INDEX_SCALE), base: { price: at(E8, { updated_at: 0 }), scale: USDC } }), zero).state, "complete", "block, time and age zero are numbers like others");
  const f = (liquidateFactor) => cometPosition(comp(1000n * USDC, [asset({ liquidateFactor })]), ctx).current; assert.deepEqual(seen(f(WAD)), [false, "1", "1"]); for (const x of [-1n, WAD + 1n, 1]) assert.throws(() => f(x), /bad_factor/);
  const at_index = (i) => cometPosition(comp(1n, [asset()], { borrow_index: ok(i) }), ctx).current.liquidatable; assert.equal(at_index(comet.U64_MAX), false); for (const i of [comet.U64_MAX + 1n, comet.INDEX_SCALE - 1n]) assert.throws(() => at_index(i), /bad_index/);
  for (const lltv of [WAD, 1, -1n]) assert.throws(() => morphoPosition(morpho(1n, { lltv }), ctx), /bad_factor/); assert.throws(() => cometPosition(comp(1n, [asset({ scale: 1 })]), ctx), /bad_scale/); assert.throws(() => cometPosition(comp(1n, [], { base: { price: px(1n), scale: 1 } }), ctx), /bad_scale/);
  assert.deepEqual(cometPosition(comp(1n, [asset()], { base: { price: px(0n), scale: USDC } }), ctx).unread, [{ field: "base.price", reason: "not_positive" }]);
});
test("the lowest health factor of several positions, when one of them has no number at all", () => {
  const blank = { id: "u", current: { liquidatable: null, health: { lower: null, upper: null } } }, half = { id: "h", current: { liquidatable: false, health: { lower: "2", upper: null } } };
  // A certain breach whose debt has no upper end: its health factor is below 1/2, and nobody knows how far.
  const worse = { id: "w", current: { liquidatable: true, health: { lower: null, upper: "1/2" } } }; assert.deepEqual([positions([good("a", "3"), worse], all).state, positions([good("a", "3"), worse], all).lowest_health], ["breach", { exact: null, at_most: "1/2" }]); const only = { id: "w", current: { liquidatable: true, health: { lower: null, upper: null } } }; assert.deepEqual(positions([good("a", "3"), only], all).lowest_health, { exact: null, at_most: "3" });
  assert.deepEqual(positions([good("a", "3"), good("b", "3/2"), blank], all).lowest_health, { exact: null, at_most: "3/2" }); assert.deepEqual(positions([good("a", "3"), half], all).lowest_health, { exact: null, at_most: "3" }, "2 is possible for the second one"); assert.deepEqual([positions([good("a", "3"), half], all).state, positions([good("a", "3"), blank], all).state], ["no_breach", "undetermined"]);
});

test("Morpho oracle by hand: decimals, a cross price and a vault", () => {
  const usd = (n, decimals = 8) => ({ answer: BigInt(n) * 10n ** BigInt(decimals), decimals });
  // 2,000 loan tokens of 6 decimals for one collateral token of 18: 2000 x 10^(36 + 6 - 18).
  assert.deepEqual(oraclePrice({ decimals: 18, feeds: [usd(2000)], vault: null }, { decimals: 6, feeds: [], vault: null }), { price: 2000n * 10n ** 24n, scale_factor: 10n ** 16n, exact: (2000n * 10n ** 24n).toString(), lost_ppb: 0n });
  assert.equal(oraclePrice({ decimals: 18, feeds: [usd(2000)], vault: null }, { decimals: 8, feeds: [usd(50_000)], vault: null }).price, 4n * 10n ** 24n, "2,000 against 50,000 is 0.04");
  assert.equal(oraclePrice({ decimals: 18, feeds: [usd(2000)], vault: { sample: WAD, assets: (WAD * 11n) / 10n } }, { decimals: 6, feeds: [usd(1)], vault: null }).price, 2200n * 10n ** 24n, "a vault share worth 1.1");
  assert.equal(oraclePrice({ decimals: 18, feeds: [usd(2000)], vault: { sample: WAD, assets: WAD } }, { decimals: 6, feeds: [], vault: null }).price, 0n, "without a quote feed this sample is larger than the scale, and the contract would answer zero");
  assert.equal(oraclePrice({ decimals: 6, feeds: [], vault: null }, { decimals: 6, feeds: [], vault: null }).price, 10n ** 36n);
});
test("Morpho oracle: what precision can be lost, and what is refused", () => {
  // 36 + 0 - 18 - 18 leaves a scale of one: a price of 2/3 becomes nothing.
  const thin = oraclePrice({ decimals: 18, feeds: [{ answer: 2n, decimals: 18 }], vault: null }, { decimals: 0, feeds: [{ answer: 3n, decimals: 0 }], vault: null }); assert.deepEqual([thin.price, thin.scale_factor, thin.exact, thin.lost_ppb], [0n, 1n, "2/3", 1_000_000_000n]);
  assert.equal(oraclePrice({ decimals: 18, feeds: [{ answer: 0n, decimals: 8 }], vault: null }, { decimals: 6, feeds: [], vault: null }).price, 0n, "a zero answer is passed on by the contract"); assert.equal(blue.position({ shares: 1n, collateral: 1n }, { borrowAssets: 1n, borrowShares: 1n, lltv: pct(80) }, 0n).liquidatable, true, "and the market judges with it");
  const with_ = (o, f = []) => () => oraclePrice({ decimals: 0, feeds: f, vault: null, ...o }, { decimals: 0, feeds: [], vault: null }); assert.throws(with_({ decimals: -1 }), /bad_decimals/); assert.throws(with_({ decimals: 78 }), /bad_decimals/); for (const d of [-1, 78, 0.5]) assert.throws(with_({}, [{ answer: 1n, decimals: d }]), /bad_decimals/); assert.throws(with_({}, [{ answer: 1, decimals: 8 }]), /negative_answer/);
  for (const [sample, assets] of [[1, 1n], [1n, 1], [1n, -1n], [-1n, 1n]]) assert.throws(with_({ vault: { sample, assets } }), /bad_vault_rate/); assert.equal(with_({ vault: { sample: 1n, assets: 0n } })().price, 0n);
  // 77 is the largest number of decimals: 10^78 does not fit in 256 bits.
  assert.equal(oraclePrice({ decimals: 77, feeds: [], vault: null }, { decimals: 77, feeds: [], vault: null }).price, 10n ** 36n); assert.equal(oraclePrice({ decimals: 0, feeds: [{ answer: 10n ** 77n, decimals: 77 }], vault: null }, { decimals: 41, feeds: [], vault: null }).price, 10n ** 77n);
  // The scale is cut first when the vault sample does not divide it: 10^0 x 1 / 3 is 0.
  assert.equal(oraclePrice({ decimals: 36, feeds: [], vault: { sample: 3n, assets: 9n } }, { decimals: 0, feeds: [], vault: null }).price, 0n); assert.equal(oraclePrice({ decimals: 35, feeds: [], vault: { sample: 3n, assets: 9n } }, { decimals: 0, feeds: [], vault: null }).price, 27n, "10/3 is cut to 3 before it is multiplied by 9; the exact price is 30");
  const b = { decimals: 18, feeds: [], vault: null }; for (const [x, y, code] of [[{ ...b, decimals: 37 }, { ...b, decimals: 0 }, /scale_below_one/], [b, { ...b, feeds: [{ answer: 0n, decimals: 8 }] }, /quote_is_zero/], [{ ...b, feeds: [{ answer: -1n, decimals: 8 }] }, b, /negative_answer/], [{ ...b, feeds: [1, 1, 1] }, b, /at_most_two_feeds/], [{ ...b, vault: { sample: 0n, assets: 1n } }, b, /bad_vault_rate/], [{ ...b, decimals: 1.5 }, b, /bad_decimals/]]) assert.throws(() => oraclePrice(x, y), code);
});
test("Morpho oracle: a second implementation agrees on 1,000 generated oracles", () => {
  const jobs = Array.from({ length: 1000 }, (_, i) => {
    const r = prng(`oracle:${i}`), feeds = () => Array.from({ length: r.int(0, 2) }, () => ({ answer: big(r, 1, 10 ** 12), decimals: pick(r, [0, 6, 8]) })), side = () => { const v = r.int(0, 1) ? { sample: 10n ** big(r, 0, 6), assets: big(r, 1, 10 ** 7) } : { sample: 1n, assets: 1n }; return { decimals: pick(r, [0, 6, 8, 18]), feeds: feeds(), ...v }; };
    return { base: side(), quote: side() };
  }).filter(({ base: b, quote: q }) => 36 + q.decimals + q.feeds.reduce((n, f) => n + f.decimals, 0) - b.decimals - b.feeds.reduce((n, f) => n + f.decimals, 0) >= 0);
  const out = JSON.parse(spawnSync("python3", ["-I", fileURLToPath(new URL("./markets_reference.py", import.meta.url))], { input: JSON.stringify(jobs.map((x) => ["oracle", x]), (_, v) => (typeof v === "bigint" ? v.toString() : v)), encoding: "utf8", maxBuffer: 2 ** 26 }).stdout); let cut = 0;
  jobs.forEach(({ base, quote }, i) => { const f = ({ decimals, feeds, sample, assets }) => ({ decimals, feeds, vault: { sample, assets } }), x = oraclePrice(f(base), f(quote)); assert.equal(x.price.toString(), out[i].price, `case ${i}`); assert.equal(x.exact, out[i].d === "1" ? out[i].n : `${out[i].n}/${out[i].d}`); if (x.lost_ppb > 0n) cut++; }); assert.ok(cut > 100 && jobs.length > 900, `${cut} ${jobs.length}`);
  assert.throws(() => oraclePrice({ decimals: 0, feeds: [{ answer: 10n ** 41n, decimals: 0 }], vault: null }, { decimals: 1, feeds: [], vault: null }), /u256_overflow/);
});
test("versions: only a release whose source was read has a method", () => {
  assert.equal(methodFor("aave-v3.7").method, "reconstruct"); assert.equal(methodFor("morpho-blue@1.0.0").method, blue.METHOD.id); assert.equal(methodFor("compound-v3@extended-asset-list").method, comet.METHOD.id);
  for (const id of ["aave-v3.7", "morpho-blue@1.0.0", "compound-v3@extended-asset-list"]) assert.equal(methodFor(id).supported, true); assert.equal(methodFor("aave-v9").supported, false);
  for (const id of ["aave-v2", "aave-v4", "compound-v2", "compound-v3@asset-list-of-15"]) assert.deepEqual([methodFor(id).supported, typeof methodFor(id).reason], [false, "string"]); for (const id of ["aave-v9", "constructor", ""]) assert.equal(methodFor(id).reason, "unknown_release"); assert.ok(Object.isFrozen(VERSIONS["aave-v2"]));
});
