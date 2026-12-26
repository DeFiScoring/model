// Later mechanics: stable pools, price ranges, fees and queues on the way out,
// dependencies, and changes of parameters. Expected values are worked by hand.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import * as amm from "../../../src/domain/risk/mechanics/amm.mjs";
import * as stable from "../../../src/domain/risk/mechanics/stable-pool.mjs";
import { Q96, holdings, valueInB } from "../../../src/domain/risk/mechanics/range.mjs";
import { feeVault, finalize, shortCash } from "../../../src/domain/risk/mechanics/withdrawal.mjs";
import { KINDS, dependencyExposure } from "../../../src/domain/risk/mechanics/dependency.mjs";
import { parameterChange, repaymentToStaySafe } from "../../../src/domain/risk/mechanics/governance.mjs";
import { METHODS, UNSUPPORTED, method } from "../../../src/domain/risk/mechanics/methods.mjs";
import { prng } from "../../../evaluation/network-coverage/generate.mjs";

const ONE = 10n ** 18n, big = (r, a, b) => BigInt(r.int(a, b)), refuses = (cases) => { for (const [i, [f, re]] of cases.entries()) assert.throws(f, re, `case ${i}`); };
const FEE = stable.FEE_SCALE, pool = (balances, amp = 10_000n) => ({ balances, rates: balances.map(() => ONE), amp }), wide = (...xs) => pool(xs.map((x) => BigInt(x) * ONE));

test("a method or a variant that is not covered is refused by name", () => {
  assert.equal(method("stable-pool"), METHODS["stable-pool"]); for (const id of Object.keys(UNSUPPORTED)) { assert.ok(!Object.hasOwn(METHODS, id)); assert.throws(() => method(id), { message: "unsupported_variant", detail: id }); } assert.throws(() => method("constructor"), /unknown_method/); assert.ok(Object.values(UNSUPPORTED).every((x) => x.endsWith(".")));
});
test("reserves: the spot value can be raised by a swap, the fair value only by the fee", () => {
  const p = { a: 1_000n * ONE, b: 1_000n * ONE }; assert.deepEqual(amm.reserveValue(p, 1n, 1n), { spot: 2_000n * ONE, fair: 2_000n * ONE });
  const x = 9_000n * ONE, after = { a: p.a + x, b: p.b - amm.amountOut(x, p.a, p.b) }, v = amm.reserveValue(after, 1n, 1n); assert.ok(v.spot > 10_000n * ONE, "five times as much"); assert.ok(v.fair < 2_030n * ONE && v.fair > 2_000n * ONE);
  assert.deepEqual(amm.reservesAt({ a: 100n, b: 400n }, 1n, 1n), { a: 200n, b: 200n }); assert.deepEqual(amm.reservesAt({ a: 100n, b: 400n }, 16n, 1n), { a: 50n, b: 800n }); refuses([[() => amm.reserveValue({ a: 0n, b: 1n }, 1n, 1n), /positive_amount/], [() => amm.reservesAt(p, 0n, 1n), /positive_amount/]]);
});
test("protocol fee: a sixth of the growth of sqrt(k)", () => {
  // sqrt(k) from 1,000 to 1,200. A sixth of the 200 is 33.3 of 1,200, so the protocol gets 1/35 of the old shares.
  const p = { a: 1_200n, b: 1_200n, supply: 35_000n }; assert.equal(amm.protocolFeeShares(p, 1_000_000n), 1_000n); assert.equal(amm.protocolFeeShares(p, 0n), 0n, "the fee was off"); assert.equal(amm.protocolFeeShares(p, 1_440_000n), 0n); assert.equal(amm.protocolFeeShares(p, 2_000_000n), 0n); for (const last of [undefined, 5, -1n]) assert.throws(() => amm.protocolFeeShares(p, last), /last_k_required/);
});
test("stable pool: a balanced pool has D equal to its sum, and a depeg is not in its virtual price", () => {
  assert.equal(stable.invariant(wide(100, 100, 100)), 300n * ONE); assert.equal(stable.invariant(pool([0n, 0n])), 0n);
  const lopsided = wide(190, 10); assert.ok(stable.invariant(lopsided) < 200n * ONE); assert.equal(stable.virtualPrice(wide(100, 100), 200n * ONE), ONE);
  assert.equal(stable.marketValue(lopsided, [(ONE * 9n) / 10n, ONE]), 181n * ONE); assert.equal(stable.marketValue(wide(100, 100), [0n, ONE]), 100n * ONE); assert.equal(stable.virtualPrice(wide(100, 100), 200n * ONE), ONE, "no price goes in");
  const mixed = { balances: [100n * ONE, 100n * 10n ** 6n], rates: [ONE, 10n ** 30n], amp: 10_000n }; assert.equal(stable.invariant(mixed), 200n * ONE, "6 decimals are scaled");
  // With 101 of the first coin, 200 (101 + y) + 200 = 200 x 200 + 200^3 / (4 x 101 y) gives y = 99.00009901.
  assert.equal(stable.swap(mixed, 0, 1, ONE, { fee: 0n }).out, 999_900n, "one coin of 18 decimals for just under one of 6");
});
test("stable pool: every division cuts down, shown with a few units", () => {
  // Rates of 1/2 and 1/3 (cut): 7 units are 3 and 3 units are 0, so nothing is left to trade with.
  const half = ONE / 2n, small = { balances: [7n, 9n], rates: [half, half], amp: 10_000n }; assert.equal(stable.invariant(small), stable.invariant({ balances: [3n, 4n], rates: [ONE, ONE], amp: 10_000n }), "7/2 is 3 and 9/2 is 4"); assert.equal(stable.marketValue(small, [half, half]), 3n, "3/2 is 1 and 4/2 is 2"); assert.throws(() => stable.invariant({ ...small, balances: [1n, 9n] }), /coin_missing/);
  assert.equal(stable.virtualPrice(wide(1, 1), 3n * ONE), 666_666_666_666_666_666n); const p = wide(1_000, 1_000); assert.deepEqual(stable.swap({ ...p, rates: [half, ONE] }, 0, 1, 2n * ONE + 1n, { fee: 0n }).out, stable.swap({ ...p, rates: [half, ONE] }, 0, 1, 2n * ONE, { fee: 0n }).out, "half a unit more in is nothing");
  assert.equal(stable.swap(p, 0, 1, 1n, { fee: 0n }).out, 0n, "the unit that is held back takes it all"); assert.throws(() => stable.swap(wide(1_000, 1_000), 0, 1, 1n, { fee: FEE + 1n }), /bad_fee/); assert.equal(stable.swap(p, 0, 1, ONE, { fee: FEE }).out, 0n, "a fee of everything");
  const none = { balances: [ONE, ONE], rates: [ONE, ONE], amp: 99n }; assert.throws(() => stable.invariant(none), /bad_amplification/); assert.equal(stable.invariant({ ...none, amp: 100n }), 2n * ONE, "an amplification of one is the smallest"); assert.equal(stable.invariant(pool(Array(8).fill(ONE))), 8n * ONE); for (const n of [1, 9]) assert.throws(() => stable.invariant(pool(Array(n).fill(ONE))), /two_to_eight_coins/);
});
test("price range by hand: a few units, and no liquidity", () => {
  // Square root of the price 1.5 in the range 1 to 2: 10 x (2 - 1.5) / (2 x 1.5) = 1.67 of a, and 10 x 0.5 = 5 of b. The one unit of a is worth 1.5 x 1.5 = 2.25, cut once.
  const p = { liquidity: 10n, lower: Q96, upper: 2n * Q96 }, at = (3n * Q96) / 2n; assert.deepEqual(holdings(p, at), { a: 1n, b: 5n, active: true }); assert.equal(valueInB(p, at), 7n); const whole = { liquidity: 6n, lower: 5n * Q96, upper: 30n * Q96 }, below = (442n * Q96) / 100n; assert.deepEqual([holdings(whole, below).a, valueInB(whole, below)], [1n, 19n], "4.42 x 4.42 is 19.5"); assert.deepEqual(holdings({ ...p, liquidity: 0n }, at), { a: 0n, b: 0n, active: true }); assert.deepEqual([holdings(p, p.lower).active, holdings(p, p.upper).active], [true, false]);
});
test("leaving a pool: exact limits, and the unit that rounding decides", () => {
  const free = feeVault({ assets: 1_000n, supply: 1_000n, entry_bps: 10_000n, exit_bps: 10_000n }); assert.equal(free.deposit(100n).fee, 50n, "a fee of 100% on top is half of the total"); for (const f of [-1n, 10_001n, 5]) assert.throws(() => feeVault({ assets: 1n, supply: 1n, entry_bps: 0n, exit_bps: f }), /bad_fee/); assert.throws(() => feeVault({ assets: 1n, supply: 1n, entry_bps: 0n, exit_bps: 0n, cash: 2n }), /cash_above_assets/);
  const ask = [{ id: "a", amount: 7n }, { id: "b", amount: 4n }]; assert.deepEqual([shortCash(ask, 11n).state, shortCash(ask, 11n).unpaid, shortCash(ask, 10n).state], ["covered", 0n, "short"]); assert.deepEqual(shortCash(ask, 10n).by_share.map((x) => x.paid), [6n, 3n], "70/11 and 40/11, never more than the cash"); assert.deepEqual(shortCash(ask, 7n).by_order.map((x) => x.paid), [7n, 0n]);
  // 10 for 3 shares is a rate of 3.33 without end. At exactly the stored rate nothing is lost, although 3 x 3.33 is cut to 9.
  const RATE = 10n ** 27n, max_rate = (10n * RATE) / 3n, one = { id: 1, amount: 10n, shares: 3n, at: 5 }, pay = (rs, o = {}) => finalize(rs, { max_rate, budget: 10n, not_after: 5, ...o }); assert.deepEqual(pay([one]).finalized, [{ id: 1, paid: 10n, lost: 0n }]); assert.deepEqual(pay([one], { max_rate: max_rate - 1n }).finalized, [{ id: 1, paid: 9n, lost: 1n }]);
  assert.equal(pay([one], { not_after: 4 }).stopped, "too_recent"); assert.equal(pay([one], { budget: 9n }).stopped, "budget"); assert.equal(pay([one, { ...one, id: 2 }], { budget: 20n }).finalized.length, 2, "two requests of one moment"); for (const bad of [{ amount: 0n }, { shares: 0n }, { at: 1.5 }]) assert.throws(() => pay([{ ...one, ...bad }]), /bad_request/); for (const next of [{ id: 1 }, { id: 2, at: 4 }]) assert.throws(() => pay([one, { ...one, ...next }]), /queue_not_in_order/);
});
test("stable pool: the iteration stops as the published loop does, to the last unit", () => {
  // Expected values from a separate Python transcription of the loop. Stopping one step later or earlier changes each of them.
  for (const [balances, amp, amount, d, out] of [[[43n, 31n], 46_163n, 22n, 73n, 22n], [[25n, 10n, 41n], 15_642n, 9n, 75n, 8n], [[971_155_429n, 909_174_846n, 113_804_552n], 1_023n, 36n, 1_899_636_439n, 35n], [[925_871_724n, 718_183_203n, 777_431_127n], 488n, 37n, 2_419_124_475n, 34n]]) { const p = pool(balances, amp); assert.deepEqual([stable.invariant(p), stable.swap(p, 0, 1, amount, { fee: 0n }).out], [d, out]); }
  const p = wide(1, 1); for (const [i, j] of [[2, 0], [0, 2], [-1, 0], [0, -1], [0.5, 1], [1, 1]]) assert.throws(() => stable.swap(p, i, j, 1n, { fee: 0n }), /bad_coin/); for (const prices of [[ONE], [ONE, ONE, ONE], [ONE, -1n], [ONE, 1]]) assert.throws(() => stable.marketValue(p, prices), /price_for_each_coin/);
});
test("stable pool: fees, the part that leaves, and coins", () => {
  const p = wide(1_000, 1_000), free = stable.swap(p, 0, 1, 10n * ONE, { fee: 0n }), paid = stable.swap(p, 0, 1, 10n * ONE, { fee: 10n ** 8n, adminFee: 5n * 10n ** 9n }), fee = free.out / 100n;
  assert.equal(paid.out, free.out - fee); assert.equal(paid.admin, fee / 2n); assert.deepEqual(paid.pool.balances, [1_010n * ONE, 1_000n * ONE - paid.out - paid.admin]); assert.equal(free.admin, 0n);
  const near = stable.swap(wide(1_000, 1_000), 0, 1, 500n * ONE, { fee: 0n }).out, far = stable.swap(pool([1_000n * ONE, 1_000n * ONE], 200n), 0, 1, 500n * ONE, { fee: 0n }).out; assert.ok(near > far, "a higher amplification trades closer to one"); assert.ok(far > (500n * ONE * 1_000n) / 1_500n, "and always better than a constant product");
  refuses([[() => stable.swap(p, 0, 0, 1n, { fee: 0n }), /bad_coin/], [() => stable.swap(p, 0, 2, 1n, { fee: 0n }), /bad_coin/], [() => stable.swap(p, -1, 1, 1n, { fee: 0n }), /bad_coin/], [() => stable.swap(p, 0, 1, 0n, { fee: 0n }), /positive_amount/], [() => stable.swap(p, 0, 1, 1n, { fee: 10n ** 10n + 1n }), /bad_fee/], [() => stable.swap(p, 0, 1, 1n, { fee: 0n, adminFee: -1n }), /bad_fee/], [() => stable.invariant(pool([ONE])), /two_to_eight/], [() => stable.invariant(pool([ONE, 0n])), /coin_missing/], [() => stable.invariant(pool([ONE, ONE], 99n)), /bad_amplification/], [() => stable.invariant({ ...p, rates: [ONE, 0n] }), /bad_balance/], [() => stable.invariant({ ...p, balances: [1, 1] }), /bad_balance/], [() => stable.virtualPrice(p, 0n), /supply_required/], [() => stable.marketValue(p, [ONE]), /price_for_each/]]);
});
test("price range: one asset below, the other above, both inside", () => {
  // Square roots 1, 2 and 4: prices 1, 4 and 16. Liquidity 1,000.
  const p = { liquidity: 1_000n, lower: Q96, upper: 4n * Q96 }; assert.deepEqual(holdings(p, 2n * Q96), { a: 250n, b: 1_000n, active: true }, "1000 x (1/2 - 1/4) and 1000 x (2 - 1)");
  assert.deepEqual(holdings(p, Q96), { a: 750n, b: 0n, active: true }); assert.deepEqual(holdings(p, Q96 / 2n), { a: 750n, b: 0n, active: false }); assert.deepEqual(holdings(p, 4n * Q96), { a: 0n, b: 3_000n, active: false }); assert.deepEqual(holdings(p, 9n * Q96), { a: 0n, b: 3_000n, active: false });
  assert.equal(valueInB(p, 2n * Q96), 2_000n); assert.equal(valueInB(p, Q96 / 2n), 187n, "the whole position is the asset that fell"); assert.equal(valueInB(p, 9n * Q96), 3_000n, "no gain above the range");
  refuses([[() => holdings({ ...p, upper: Q96 }, Q96), /bad_range/], [() => holdings({ ...p, lower: 0n }, Q96), /bad_range/], [() => holdings(p, 0n), /bad_range/], [() => holdings({ ...p, liquidity: 1n << 128n }, Q96), /bad_range/], [() => holdings({ ...p, upper: 1n << 160n }, Q96), /bad_range/], [() => holdings({ ...p, liquidity: 1 }, Q96), /bad_range/]]);
});
test("vault with fees and little cash", () => {
  // 1,000 assets and 1,000 shares, 1% in, 2% out.
  const v = feeVault({ assets: 1_000n, supply: 1_000n, entry_bps: 100n, exit_bps: 200n, cash: 300n }); assert.deepEqual(v.deposit(101n), { paid: 101n, fee: 1n, shares: 100n, next: { assets: 1_100n, supply: 1_100n, offset: 0 } }); assert.deepEqual([v.mint(100n).paid, v.mint(100n).fee], [101n, 1n]);
  assert.deepEqual(v.redeem(102n), { received: 100n, fee: 2n, shares: 102n, next: { assets: 898n, supply: 898n, offset: 0 } }); assert.deepEqual([v.withdraw(100n).shares, v.withdraw(100n).fee], [102n, 2n]); assert.equal(v.withdraw(1n).fee, 1n, "a fee is never rounded away");
  assert.equal(v.redeem(300n).received, 294n); assert.throws(() => v.redeem(301n), /not_enough_cash/); assert.doesNotThrow(() => v.withdraw(294n)); assert.throws(() => v.withdraw(295n), /not_enough_cash/, "the fee has to be paid out as well");
  refuses([[() => feeVault({ assets: 1n, supply: 1n, entry_bps: 0n, exit_bps: 0n, cash: 2n }), /cash_above_assets/], [() => feeVault({ assets: 1n, supply: 1n, entry_bps: 10_001n, exit_bps: 0n }), /bad_fee/], [() => feeVault({ assets: 1n, supply: 1n, entry_bps: 1, exit_bps: 0n }), /bad_fee/], [() => v.deposit(-1n), /amount_required/]]);
});
test("short cash: order decides unless it is shared", () => {
  const asks = [{ id: "x", amount: 60n }, { id: "y", amount: 60n }]; assert.deepEqual(shortCash(asks, 90n), { state: "short", asked: 120n, unpaid: 30n, by_order: [{ id: "x", paid: 60n }, { id: "y", paid: 30n }], by_share: [{ id: "x", paid: 45n }, { id: "y", paid: 45n }] });
  const enough = shortCash(asks, 120n); assert.deepEqual([enough.state, enough.unpaid], ["covered", 0n]); assert.deepEqual(enough.by_order, enough.by_share); assert.equal(shortCash([], 0n).state, "covered"); assert.throws(() => shortCash([asks[0], asks[0]], 1n), /request_listed_twice/);
});
test("withdrawal queue: a loss is carried, a gain is not received, and nobody is passed over", () => {
  const E27 = 10n ** 27n, q = [{ id: 1, amount: 100n, shares: 100n, at: 10 }, { id: 2, amount: 220n, shares: 200n, at: 20 }, { id: 3, amount: 10n, shares: 10n, at: 30 }], go = (o) => finalize(q, { max_rate: (E27 * 105n) / 100n, budget: 1_000n, not_after: 30, ...o });
  assert.deepEqual(go(), { finalized: [{ id: 1, paid: 100n, lost: 0n }, { id: 2, paid: 210n, lost: 10n }, { id: 3, paid: 10n, lost: 0n }], waiting: [], stopped: null, locked: 320n, shares_burned: 310n, budget_left: 680n });
  assert.deepEqual([go({ budget: 309n }).waiting, go({ budget: 309n }).stopped], [[2, 3], "budget"], "the third would fit, and has to wait"); assert.equal(go({ budget: 310n }).finalized.length, 2); assert.deepEqual([go({ not_after: 19 }).waiting, go({ not_after: 19 }).stopped], [[2, 3], "too_recent"]); assert.equal(go({ not_after: 20 }).finalized.length, 2);
  refuses([[() => go({ max_rate: 0n }), /rate_required/], [() => go({ not_after: null }), /time_required/], [() => go({ budget: -1n }), /amount_required/], [() => finalize([q[1], q[0]], { max_rate: E27, budget: 1n, not_after: 30 }), /queue_not_in_order/], [() => finalize([q[0], { ...q[1], at: 9 }], { max_rate: E27, budget: 1n, not_after: 30 }), /queue_not_in_order/], [() => finalize([{ ...q[0], shares: 0n }], { max_rate: E27, budget: 1n, not_after: 30 }), /bad_request/]]);
});
const link = (from, to, kind = "backing") => ({ from, to, kind });
test("dependencies: one holding counts once for each thing it reaches", () => {
  const hold = [{ id: "1", asset: "receipt", value: "60" }, { id: "2", asset: "bridged", value: "30" }, { id: "3", asset: "cash", value: "10" }], links = [link("receipt", "ether"), link("bridged", "ether"), link("bridged", "bridge", "bridge"), link("bridge", "admin", "governance"), link("receipt", "feed", "price"), link("bridged", "feed", "price"), link("feed", "admin", "governance")];
  const r = dependencyExposure(hold, links), of = (n) => r.things.find((t) => t.name === n); assert.equal(r.total, "100"); assert.deepEqual(of("admin"), { name: "admin", value: "90", share: "9/10", at_most: "90", exact: true, holdings: ["1", "2"], kinds: ["governance"] }, "the second holding reaches it twice and counts once");
  assert.deepEqual(r.things.map((t) => [t.name, t.value]), [["admin", "90"], ["ether", "90"], ["feed", "90"], ["bridge", "30"]]); assert.deepEqual(r.shared, ["admin", "ether", "feed"]); assert.deepEqual(r.not_fully_known, { holdings: [], value: "0" });
  const open = dependencyExposure(hold, links, ["cash"]), b = open.things.find((t) => t.name === "bridge"); assert.deepEqual([b.value, b.at_most, b.exact], ["30", "40", false], "what is behind the cash is not known"); assert.deepEqual(open.not_fully_known, { holdings: ["3"], value: "10" });
  assert.equal(dependencyExposure(hold, [...links, link("ether", "receipt")]).things.find((t) => t.name === "receipt").value, "30", "a cycle ends, and an asset does not depend on itself"); assert.deepEqual(dependencyExposure([], []), { total: "0", things: [], shared: [], not_fully_known: { holdings: [], value: "0" } }); assert.equal(dependencyExposure([{ id: "z", asset: "a", value: "0" }], [link("a", "b")]).things[0].share, null);
  refuses([[() => dependencyExposure([hold[0], hold[0]], []), /holding_listed_twice/], [() => dependencyExposure(hold, [link("a", "b", "other")]), /unknown_kind/], [() => dependencyExposure(hold, [link("a", "a")]), /bad_link/], [() => dependencyExposure(hold, [link("", "a")]), /bad_link/], [() => dependencyExposure(hold, [link("a", "")]), /bad_link/], [() => dependencyExposure(hold, [], ["nowhere"]), { message: "not_in_the_graph", detail: "nowhere" }], [() => dependencyExposure([{ id: "n", asset: "a", value: "-1" }], []), /negative_value/]]); assert.equal(KINDS.length, 6);
});
test("a change of parameters liquidates accounts without any price move", () => {
  const accounts = [{ id: "safe", debt: 50n }, { id: "edge", debt: 78n }, { id: "gone", debt: 90n }, { id: "blind", debt: null }].reverse(), eligible = (a, t) => (a.debt === null ? null : a.debt > t); assert.deepEqual(parameterChange(accounts, eligible, 80n, 75n), { exposed: ["edge"], relieved: [], already: ["gone"], unknown: ["blind"] }); assert.deepEqual(parameterChange(accounts, eligible, 75n, 80n).relieved, ["edge"]);
  assert.throws(() => parameterChange([accounts[0], accounts[0]], eligible, 1n, 1n), /account_listed_twice/); assert.equal(repaymentToStaySafe(78n, (d) => d > 75n), 3n); assert.equal(repaymentToStaySafe(75n, (d) => d > 75n), 0n); assert.equal(repaymentToStaySafe(9n, () => true), null); assert.throws(() => repaymentToStaySafe(-1n, () => true), /debt_required/); assert.equal(repaymentToStaySafe(0n, () => false), 0n); assert.throws(() => repaymentToStaySafe(1, () => true), /debt_required/);
  const mode = (when) => (a, t) => (t === when ? null : a.debt > 1n); for (const when of [1n, 2n]) assert.deepEqual(parameterChange([{ id: "x", debt: 5n }], mode(when), 1n, 2n), { exposed: [], relieved: [], already: [], unknown: ["x"] }, "unknown on one side is enough");
});
test("a second implementation agrees on 2,400 generated cases", () => {
  const r = prng(626), jobs = [], ours = [], S = (x) => JSON.parse(JSON.stringify(x, (_, v) => (typeof v === "bigint" ? v.toString() : v))), add = (kind, q, v) => { jobs.push([kind, S(q)]); ours.push(S(v)); }; let worst = 0n;
  for (let i = 0; i < 400; i++) {
    const n = r.int(2, 4), decimals = Array.from({ length: n }, () => [6, 8, 18][r.int(0, 2)]), balances = decimals.map((d) => big(r, 10 ** 5, 10 ** 8) * 10n ** BigInt(d)), amp = big(r, 2, 2_000) * 100n, dx = big(r, 1, 10 ** 5) * 10n ** BigInt(decimals[0]), p = { balances, rates: decimals.map((d) => 10n ** BigInt(36 - d)), amp };
    const s = stable.swap(p, 0, 1, dx, { fee: 0n }); add("stable", { balances, decimals, amp, dx }, [stable.invariant(p), s.out * 10n ** BigInt(18 - decimals[1])]);
    const lower = big(r, 1, 10 ** 9) * (Q96 / 10n ** 6n), upper = lower + big(r, 1, 10 ** 9) * (Q96 / 10n ** 6n), at = big(r, 1, 2 * 10 ** 9) * (Q96 / 10n ** 6n), L = big(r, 0, 10 ** 12) * 10n ** 9n, h = holdings({ liquidity: L, lower, upper }, at); add("ranged", { L, lower, upper, p: at }, [h.a, h.b]);
    const a = big(r, 1, 10 ** 12), b = big(r, 1, 10 ** 12), k = big(r, 0, 3) * big(r, 1, 10 ** 12) * big(r, 1, 10 ** 12), supply = big(r, 1, 10 ** 12); add("growth", { a, b, s: supply, k }, [amm.protocolFeeShares({ a, b, supply }, k)]);
    const entry_bps = big(r, 0, 500), exit_bps = big(r, 0, 500), o = r.int(0, 6), x = big(r, 1, 10 ** 11), v = feeVault({ assets: a, supply, offset: o, entry_bps, exit_bps }), t = (f) => { try { return f(); } catch { return -1n; } }; add("fees", { a, s: supply, o, x, entry: entry_bps, exit: exit_bps }, [v.deposit(x).shares, t(() => v.redeem(x).received), t(() => v.withdraw(x).shares)]);
    const requests = Array.from({ length: r.int(1, 6) }, (_, j) => ({ id: j, amount: big(r, 1, 10 ** 9), shares: big(r, 1, 10 ** 9), at: j * 10 })), rate = big(r, 1, 2_000) * 10n ** 24n, budget = big(r, 0, 3 * 10 ** 9), limit = r.int(0, 60), f = finalize(requests, { max_rate: rate, budget, not_after: limit }); add("queue", { requests, rate, budget, limit }, [...f.finalized.map((z) => z.paid), f.budget_left]);
    const node = () => `n${r.int(0, 7)}`, links = Array.from({ length: r.int(0, 12) }, () => [node(), node()]).filter(([p1, p2]) => p1 !== p2), held = Array.from({ length: 3 }, (_, j) => ({ id: `${j}`, asset: node(), value: `${r.int(0, 99)}` })); add("depend", { links, holdings: held }, dependencyExposure(held, links.map(([p1, p2]) => link(p1, p2))).things.map((z) => `${z.name}=${z.value}`));
  }
  const run = spawnSync("python3", ["-I", fileURLToPath(new URL("./mechanics2_reference.py", import.meta.url))], { input: JSON.stringify(jobs), encoding: "utf8", maxBuffer: 2 ** 28 }); assert.equal(run.status, 0, run.stderr); const theirs = JSON.parse(run.stdout); assert.equal(theirs.length, 2_400);
  for (const [i, t] of theirs.entries()) { if (jobs[i][0] !== "stable") { assert.deepEqual(ours[i], t, JSON.stringify(jobs[i])); continue; } const unit = 10n ** BigInt(18 - jobs[i][1].decimals[1]); for (const [j, room] of [[0, 20n], [1, 20n + unit]]) { const gap = BigInt(t[j]) - BigInt(ours[i][j]), size = gap < 0n ? -gap : gap; assert.ok(size <= room, `${j} ${gap} ${JSON.stringify(jobs[i])}`); if (j === 0 && size > worst) worst = size; } }
  assert.ok(worst < 20n);
});
test("property: a swap never lowers D, and coming back never gains", () => {
  for (let i = 0; i < 400; i++) { const r = prng(`stable:${i}`), p = pool([big(r, 10 ** 3, 10 ** 6) * ONE, big(r, 10 ** 3, 10 ** 6) * ONE], big(r, 2, 1_000) * 100n), x = big(r, 1, 10 ** 5) * ONE, there = stable.swap(p, 0, 1, x, { fee: big(r, 0, 10 ** 8) }); assert.ok(stable.invariant(there.pool) >= stable.invariant(p) - 2n, `case ${i}`); const back = stable.swap(there.pool, 1, 0, there.out, { fee: 0n }); assert.ok(back.out <= x, `case ${i}`); }
});
test("property: fair value is at most spot value, equal only at the outside price, and no swap lowers it", () => {
  for (let i = 0; i < 400; i++) { const r = prng(`fair:${i}`), p = { a: big(r, 10 ** 6, 10 ** 12), b: big(r, 10 ** 6, 10 ** 12) }, [x, y] = [big(r, 1, 10 ** 6), big(r, 1, 10 ** 6)], v = amm.reserveValue(p, x, y); assert.ok(v.fair <= v.spot); const m = amm.reservesAt(p, x, y); assert.ok(m.a * x + m.b * y <= v.fair + 2n * (x + y)); const d = big(r, 1, 10 ** 12), q = { a: p.a + d, b: p.b - amm.amountOut(d, p.a, p.b) }; assert.ok(amm.reserveValue(q, x, y).fair >= v.fair); }
});
test("property: the value of a range never falls as the price of a rises, and stays below its top", () => {
  for (let i = 0; i < 200; i++) { const r = prng(`range:${i}`), u = Q96 / 1_000n, lower = big(r, 100, 2_000) * u, p = { liquidity: big(r, 10 ** 9, 10 ** 12), lower, upper: lower + big(r, 100, 3_000) * u }, xs = Array.from({ length: 8 }, () => big(r, 1, 6_000)).sort((a, b) => (a < b ? -1 : 1)).map((x) => valueInB(p, x * u)); for (let k = 1; k < xs.length; k++) assert.ok(xs[k] >= xs[k - 1] - 100n, `${i}`); assert.ok(xs.at(-1) <= holdings(p, p.upper).b); }
});
