// Protocol mechanics: hand cases, refusals, general properties and a second implementation in Python.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { asOf } from "../../../src/domain/protocols/asof.mjs";
import { syntheticAaveV3Core } from "../../../src/domain/protocols/synthetic.mjs";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { prng } from "../../../src/domain/replay/lib/prng.mjs";
import * as amm from "../../../src/domain/risk/mechanics/amm.mjs";
import { reconcile } from "../../../src/domain/risk/mechanics/bridge.mjs";
import { identify } from "../../../src/domain/risk/mechanics/deployment.mjs";
import { exitWindow, operationState } from "../../../src/domain/risk/mechanics/governance.mjs";
import { METHODS } from "../../../src/domain/risk/mechanics/methods.mjs";
import { composed, delayEffect, reading } from "../../../src/domain/risk/mechanics/oracle.mjs";
import { borrowCapacity, factorLoss, loanToValue, valueOf } from "../../../src/domain/risk/mechanics/portfolio.mjs";
import { staking, vault } from "../../../src/domain/risk/mechanics/shares.mjs";
import { backing, pegModule, redemptionRun } from "../../../src/domain/risk/mechanics/stablecoin.mjs";

const E18 = 10n ** 18n, big = (r, hi) => BigInt(r.int(1, 1_000_000)) * 10n ** BigInt(r.int(0, hi)) + BigInt(r.int(0, 999));

test("every method states units, rounding, assumptions, version and source, and its file exists", () => {
  for (const [id, m] of Object.entries(METHODS)) { for (const k of ["units", "rounding", "version"]) assert.ok(m[k], `${id}.${k}`); assert.ok(m.assumptions.length && m.source.length, id); assert.ok(existsSync(new URL(`../../../src/domain/risk/mechanics/${m.file}`, import.meta.url)), id); }
});
test("constant-product pool by hand", () => {
  assert.equal(amm.amountOut(1_000n, 10_000n, 10_000n), 906n); assert.equal(amm.amountIn(906n, 10_000n, 10_000n), 1_000n); assert.equal(amm.amountOut(1n, 10_000n, 100n), 0n); assert.equal(amm.slippagePpm(1_000n, 10_000n, 10_000n), 94_000n);
  const first = amm.mint({ a: 0n, b: 0n, supply: 0n }, 4_000n, 9_000n); assert.deepEqual(first, { shares: 5_000n, pool: { a: 4_000n, b: 9_000n, supply: 6_000n } }); assert.equal(amm.mint(first.pool, 400n, 90_000n).shares, 600n, "the scarcer side decides, the rest is a gift");
  assert.deepEqual(amm.burn(first.pool, 5_000n), { a: 3_333n, b: 7_500n, pool: { a: 667n, b: 1_500n, supply: 1_000n } });
  assert.equal(amm.againstHolding({ a: 100n, b: 100n }, { a: 50n, b: 200n }, "4"), "-1/5", "the price moved four times, so the provider is 20% behind"); assert.deepEqual([0n, 1n, 3n, 4n, 99n, 100n].map(amm.isqrt), [0n, 1n, 1n, 2n, 9n, 10n]);
  for (const f of [() => amm.amountIn(100n, 5n, 100n), () => amm.amountOut(0n, 1n, 1n), () => amm.amountOut(1, 1n, 1n), () => amm.mint({ a: 0n, b: 0n, supply: 0n }, 1_000n, 1_000n), () => amm.mint({ a: 10n ** 9n, b: 10n ** 9n, supply: 5n }, 1n, 1n), () => amm.burn(first.pool, 6_001n), () => amm.burn({ a: 1n, b: 1n, supply: 10n }, 1n), () => amm.isqrt(-1n)]) assert.throws(f, { name: "RangeError" });
});
test("vault shares by hand, and what a donation does to the next depositor", () => {
  const start = vault({ assets: 0n, supply: 0n }).deposit(1n); assert.equal(start.shares, 1n); const gift = vault(start.next).revalue(10_000n), hit = vault(gift).deposit(10_000n); assert.equal(hit.shares, 1n); assert.equal(vault(hit.next).worth(hit.shares), 6_667n, "a third of the deposit is gone");
  const safe = vault(vault(vault({ assets: 0n, supply: 0n, offset: 6 }).deposit(1n).next).revalue(10_000n)).deposit(10_000n); assert.equal(vault(safe.next).worth(safe.shares), 9_999n, "six more share decimals leave the loss with the attacker");
  const v = vault({ assets: 299n, supply: 199n }); assert.deepEqual([v.deposit(10n).shares, v.withdraw(10n).shares, v.mint(3n).assets, v.redeem(3n).assets], [6n, 7n, 5n, 4n]); assert.throws(() => v.withdraw(300n), /more_than_vault_holds/); assert.throws(() => v.redeem(200n), /more_than_vault_holds/); assert.throws(() => v.revalue(-300n), /loss_above_assets/); assert.throws(() => vault({ assets: 1n, supply: 1n, offset: 19 }), /bad_offset/); assert.throws(() => v.deposit(5), /amount_required/);
});
test("staking receipt by hand: rewards and slashing move the rate and not the shares", () => {
  const p = staking({ ether: 110n, shares: 100n }); assert.deepEqual([p.sharesFor(11n), p.etherFor(10n), p.etherFor(1n), p.etherForUp(1n), p.wrap(12n), p.unwrap(10n)], [10n, 11n, 1n, 2n, 10n, 11n]);
  assert.equal(staking(p.report(-22n)).unwrap(100n), 88n); assert.equal(staking(p.report(90n)).unwrap(100n), 200n); assert.throws(() => p.report(-110n), /loss_above_pool/); assert.throws(() => p.wrap(0n), /zero_amount/); assert.throws(() => staking({ ether: 0n, shares: 0n }), /empty_pool/);
});
test("peg module, backing and a run on reserves by hand", () => {
  const m = pegModule({ decimals: 6, feeIn: 10n ** 15n, feeOut: 2n * 10n ** 15n, reserve: 5_000_000n }); assert.deepEqual(m.sell(1_000_000n), { paid: E18 - 10n ** 15n, fee: 10n ** 15n, reserve: 6_000_000n }); assert.deepEqual(m.buy(1_000_000n), { cost: E18 + 2n * 10n ** 15n, fee: 2n * 10n ** 15n, reserve: 4_000_000n });
  assert.throws(() => m.buy(5_000_001n), /reserve_exhausted/); assert.throws(() => m.sell(0n), /positive/); assert.throws(() => pegModule({ decimals: 19, feeIn: 0n, feeOut: 0n, reserve: 0n }), /bad_decimals/); assert.throws(() => pegModule({ decimals: 6, feeIn: -1n, feeOut: 0n, reserve: 0n }), /bad_fee/);
  const res = (id, value, o = {}) => ({ id, value, haircut: "0", verified: true, liquid: false, ...o }); assert.deepEqual(backing([res("bills", "60", { liquid: true }), res("loans", "50", { haircut: "0.2" })], "100"), { ratio: { lower: "1", upper: "1", exact: true }, state: "covered", liquid: "60", unverified: [] });
  const b = backing([res("bills", "60"), res("other", "50", { verified: false, liquid: true })], "100"); assert.deepEqual([b.state, b.ratio, b.liquid], ["unknown", { lower: "3/5", upper: "11/10", exact: false }, "0"]); assert.equal(backing([res("bills", "60")], "100").state, "short"); assert.throws(() => backing([res("a", "1"), res("a", "1")], "1"), /twice/); assert.throws(() => backing([], "0"), /liabilities/);
  assert.deepEqual(redemptionRun({ supply: "100", liquid: "20", illiquid: "80", fire_discount: "0.25" }, "50"), { paid: "50", unpaid: "0", sale_loss: "10", assets_left: "40", backing_of_the_rest: "4/5" }); assert.deepEqual(redemptionRun({ supply: "100", liquid: "20", illiquid: "80", fire_discount: "1" }, "100").unpaid, "80"); assert.throws(() => redemptionRun({ supply: "1", liquid: "0", illiquid: "0", fire_discount: "0" }, "2"), /bad_run/);
});
const ev = (kind, message_id, amount, final = true) => ({ kind, message_id, amount, final });
test("bridge ledger: what is locked, claimed, on its way and unbacked", () => {
  const ok = reconcile([ev("mint", "1", 10n), ev("lock", "1", 10n), ev("lock", "1", 10n), ev("lock", "2", 5n), ev("burn", "3", 4n)]); assert.deepEqual([ok.state, ok.locked, ok.claims, ok.in_flight, ok.owed, ok.covered], ["consistent", 15n, 6n, 5n, 4n, true]);
  const bad = reconcile([ev("lock", "1", 10n), ev("mint", "1", 10n), ev("mint", "x", 90n)]); assert.deepEqual([bad.state, bad.unbacked, bad.covered, bad.faults[0].fault], ["faulty", 90n, false, "mint_without_lock"]);
  assert.equal(reconcile([ev("lock", "1", 10n), ev("mint", "1", 12n)]).unbacked, 2n); assert.equal(reconcile([ev("lock", "1", 10n, false), ev("mint", "1", 10n)]).paid_out_before_final, 10n); assert.equal(reconcile([ev("lock", "1", 10n, false), ev("mint", "1", 10n), ev("lock", "1", 10n)]).paid_out_before_final, 0n);
  assert.equal(reconcile([ev("lock", "1", 10n), ev("lock", "1", 11n)]).faults[0].fault, "message_with_two_amounts"); assert.throws(() => reconcile([ev("lock", "1", 0n)]), /bad_bridge_event/); assert.throws(() => reconcile([ev("move", "1", 1n)]), /bad_bridge_event/);
});
test("oracle readings: age, order, composition and what a delay hides", () => {
  const r = (round, answer, updated_at) => ({ round, answer, updated_at }), rounds = [r(1, 100n, 10), r(2, 90n, 20)]; assert.deepEqual(reading(rounds, { at: 25, max_age: 5 }), { state: "fresh", round: 2, answer: 90n, age: 5 }); assert.equal(reading(rounds, { at: 26, max_age: 5 }).state, "stale"); assert.equal(reading(rounds, { at: 19, max_age: 50 }).answer, 100n, "a later round is not known yet"); assert.equal(reading(rounds, { at: 9, max_age: 5 }).state, "none"); assert.equal(reading([r(1, 0n, 1)], { at: 1, max_age: 1 }).state, "invalid"); assert.equal(reading([r(2, 5n, 10), r(1, 5n, 20)], { at: 30, max_age: 99 }).reason, "time_went_back"); assert.throws(() => reading([r(1, 1n, 1), r(1, 2n, 2)], { at: 5, max_age: 5 }), /twice/);
  const leg = (id, upstream, answer, decimals, age, state = "fresh") => ({ id, upstream, decimals, reading: { state, answer, age } }), two = composed([leg("rate", "u", 12n * E18 / 10n, 18, 9), leg("eth", "u", 2_000n * 10n ** 8n, 8, 3)], 8); assert.deepEqual([two.state, two.answer, two.age, two.upstreams], ["fresh", 2_400n * 10n ** 8n, 9, ["u"]]);
  assert.equal(composed([{ ...leg("a", "u", 3n, 0, 1), inverse: true }], 2).answer, 33n); const old = composed([leg("a", null, 1n, 0, 1), leg("b", "v", 1n, 0, 99, "stale")], 0); assert.deepEqual([old.state, old.failed, old.upstreams], ["stale", [{ id: "b", state: "stale" }], ["unknown:a", "v"]]); assert.equal(composed([leg("a", "u", 1n, 0, 1), { id: "b", upstream: "u", decimals: 0, reading: { state: "none" } }], 0).state, "unusable"); assert.equal(composed([leg("a", "u", 1n, 8, 1)], 0).state, "unusable");
  assert.deepEqual(delayEffect([{ id: "a", at: 95n }, { id: "b", at: 80n }, { id: "c", at: 120n }], (x, p) => p < x.at, { seen: 100n, market: 90n }), { hidden: ["a"], premature: [], both: ["c"] }); assert.deepEqual(delayEffect([{ id: "a", at: 95n }], (x, p) => p < x.at, { seen: 90n, market: 100n }).premature, ["a"]);
});
test("upgrades: states of an operation and the time left to leave", () => {
  const op = { scheduled_at: 100, delay: 50, executed_at: 160, cancelled_at: null }, s = (at, o = op) => operationState(o, { at, min_delay: 50 }).state; assert.deepEqual([99, 100, 149, 150, 159, 160].map((t) => s(t)), ["unset", "waiting", "waiting", "ready", "ready", "done"]); assert.equal(s(130, { ...op, executed_at: null, cancelled_at: 120 }), "unset"); assert.equal(s(110, { ...op, executed_at: null, cancelled_at: 120 }), "waiting"); assert.throws(() => s(1_000, { ...op, delay: 49 }), /delay_below/); assert.throws(() => s(1_000, { ...op, executed_at: 149 }), /executed_early/); assert.throws(() => s(1_000, { ...op, cancelled_at: 155 }), /executed_early/);
  const w = (paths) => exitWindow(paths, { exit_seconds: 100, notice_seconds: 20 }); assert.deepEqual(w([{ id: "timelock", delay: 172_800 }, { id: "guardian", delay: 0 }]), { state: "cannot_leave_in_time", needed: 120, shortest: { id: "guardian", delay: 0 }, spare: -120, unknown: [], without_delay: ["guardian"] }); assert.equal(w([{ id: "t", delay: 120 }]).state, "can_leave_in_time"); assert.equal(w([{ id: "t", delay: 119 }]).state, "cannot_leave_in_time"); assert.equal(w([{ id: "t", delay: 500 }, { id: "x", delay: null }]).state, "unknown"); assert.equal(w([{ id: "x", delay: null }]).shortest, null); assert.throws(() => w([]), /time_required/);
});
test("deployment: the release at that block decides, from the dossier of issue #19", () => {
  const d = syntheticAaveV3Core(), calc = { "aave-v3@synthetic-3.0": "old-rules", "aave-v3@synthetic-3.1": "new-rules" }, at = (block, known_at = "2026-01-20T00:00:00Z", x = d) => identify(asOf(x, { block, known_at }), "pool", calc);
  const old = at(150); assert.deepEqual([old.state, old.calculation, old.release, old.valid], ["identified", "old-rules", "synthetic-3.0", { from_block: 100, to_block: 200 }]); assert.deepEqual([at(250).calculation, at(250).valid.from_block], ["new-rules", 200]);
  const before = at(150, "2026-01-13T00:00:00Z"); assert.equal(before.calculation, "old-rules"); assert.deepEqual(before.scheduled.map((x) => x.from_block), [200], "the announced upgrade is shown and not applied"); assert.equal(at(50).state, "refused"); assert.equal(identify(asOf(d, { block: 150, known_at: "2026-01-20T00:00:00Z" }), "pool", {}).reason, "no_calculation_for_release"); assert.equal(identify(asOf(d, { block: 150, known_at: "2026-01-20T00:00:00Z" }), "nobody", calc).reason, "contract_unknown");
  const two = structuredClone(d), c = two.claims.find((x) => x.id === "claim.impl-2"); two.claims.push({ ...structuredClone(c), id: "claim.impl-other", object: { entity: "pool-impl-1" } }); assert.equal(at(250, undefined, two).reason, "implemented_by_disputed");
  const guess = structuredClone(d); guess.claims.find((x) => x.id === "claim.impl-2-release").evidence_class = "expert_judgment"; assert.equal(at(250, undefined, guess).reason, "release_not_observed"); assert.throws(() => identify({}, "pool", calc), /dossier_view/);
});
test("portfolio ratios by hand", () => {
  const eth = { units: 2n * E18, decimals: 18, price: 2_000n * 10n ** 8n, price_decimals: 8, factor: "0.8" }, usd = { units: 1_000n * 10n ** 6n, decimals: 6, price: 10n ** 8n, price_decimals: 8 }; assert.equal(R.toString(valueOf(eth)), "4000"); assert.deepEqual(loanToValue([eth], [usd]), { state: "ok", ratio: "1/4", collateral: "4000", debt: "1000" }); assert.equal(borrowCapacity([eth], [usd], usd), 2_200n * 10n ** 6n); assert.equal(borrowCapacity([{ ...eth, units: 1n }], [usd], usd), 0n); assert.equal(borrowCapacity([eth], [], { decimals: 0, price: 3n, price_decimals: 0 }), 1_066n, "rounds down");
  assert.deepEqual([loanToValue([], [usd]).state, loanToValue([], [usd]).ratio, loanToValue([], []).state, loanToValue([usd], [eth]).state], ["debt_without_collateral", null, "empty", "under_water"]); assert.throws(() => valueOf({ ...eth, price: 0n }), /price_required/); assert.throws(() => valueOf({ ...eth, decimals: undefined }), /decimals/); assert.throws(() => borrowCapacity([{ ...eth, factor: "1.1" }], [], usd), /factor/);
  const l = factorLoss([{ id: "a", value: "100", factors: { eth: "1" } }, { id: "b", value: "100", factors: { eth: "0.9", peg: "1" } }], { eth: "0.5", peg: "0.6" }); assert.deepEqual([l.total, l.by_position, l.largest_factor_alone], ["150", { a: "50", b: "100" }, "95"], "b cannot lose more than itself"); assert.throws(() => factorLoss([{ id: "a", value: "1", factors: { x: "1" } }], {}), /without_shock/);
});

test("property: no sequence of steps takes value out of a pool, a vault or a receipt", () => {
  for (let i = 0; i < 1_500; i++) {
    const r = prng(7_000 + i); let [a, b] = [big(r, 18), big(r, 18)]; const k0 = a * b;
    for (let s = 0; s < 6; s++) { const x = big(r, 15), flip = r.bool(), out = flip ? amm.amountOut(x, b, a) : amm.amountOut(x, a, b); if (flip) { b += x; a -= out; } else { a += x; b -= out; } } assert.ok(a * b >= k0, "the product never falls"); assert.ok(a > 0n && b > 0n);
    const want = 1n + (b - 1n) / BigInt(r.int(2, 50)); if (want < b) { const need = amm.amountIn(want, a, b); assert.ok(amm.amountOut(need, a, b) >= want); if (need > 2n) assert.ok(amm.amountOut(need - 2n, a, b) <= want, "at most one unit more than needed"); }
    let v = { assets: big(r, 12), supply: big(r, 12), offset: r.int(0, 6) }, paid = 0n; const start = v; let held = 0n;
    for (let s = 0; s < 5; s++) { const step = r.pick(["deposit", "mint"]), x = vault(v)[step](big(r, 9)); v = x.next; paid += x.assets; held += x.shares; } while (held > 0n) { const part = r.bool() ? held : 1n + held / 2n, x = vault(v).redeem(part); v = x.next; paid -= x.assets; held -= part; } assert.ok(paid >= 0n, "a round trip never pays"); assert.ok(v.assets * (start.supply + 1n) >= start.assets * (v.supply + 1n) || v.supply !== start.supply, "others lose nothing");
    const p = staking({ ether: big(r, 20), shares: big(r, 20) }), amount = big(r, 18); assert.ok(p.etherFor(p.sharesFor(amount)) <= amount); assert.ok(p.etherForUp(p.sharesFor(amount)) - p.etherFor(p.sharesFor(amount)) <= 1n);
  }
});
test("property: a bridge tape gives the same ledger in any order and with repeats", () => {
  for (let i = 0; i < 600; i++) {
    const r = prng(9_000 + i), t = []; for (let m = 0; m < 8; m++) { const [first, second] = r.pick([["lock", "mint"], ["burn", "release"]]), n = BigInt(r.int(1, 50)); if (r.bool(0.9)) t.push(ev(first, `m${m}`, n, r.bool(0.8))); if (r.bool(0.7)) t.push(ev(second, `m${m}`, r.bool(0.9) ? n : n + 1n)); }
    const a = reconcile(t), b = reconcile(r.shuffle([...t, ...t.filter(() => r.bool(0.3))])); assert.deepEqual(b, a); if (a.state === "consistent") assert.equal(a.locked, a.claims + a.in_flight + a.owed); if (a.faults.some((f) => f.fault.includes("without"))) assert.ok(a.unbacked > 0n);
  }
});
test("a second implementation agrees on 4,000 generated cases", () => {
  const r = prng(515), jobs = [], S = (x) => (typeof x === "bigint" ? x.toString() : Array.isArray(x) ? x.map(S) : x && typeof x === "object" ? Object.fromEntries(Object.entries(x).map(([k, v]) => [k, S(v)])) : x), ours = [], add = (kind, input, value) => { jobs.push([kind, S(input)]); ours.push(S(value)); }, dec = () => `0.${r.int(0, 999)}`.replace(/^0\.(\d)$/, "0.00$1").replace(/^0\.(\d\d)$/, "0.0$1");
  for (let i = 0; i < 500; i++) {
    const a = big(r, 18), b = big(r, 18), x = big(r, 16), y = 1n + b / BigInt(r.int(2, 9)), s = big(r, 12), o = r.int(0, 6), d = r.int(0, 18), fee = BigInt(r.int(0, 10 ** 9)) * 10n ** 7n;
    add("swap", { x, a, b, y }, [amm.amountOut(x, a, b), y < b ? amm.amountIn(y, a, b) : -1n, amm.slippagePpm(x, a, b)]);
    add("pool", { a, b, x, y }, (() => { const m = amm.mint({ a: 0n, b: 0n, supply: 0n }, a + 2_000n, b + 2_000n), n = amm.mint(m.pool, x + 10n ** 9n * a, y + 10n ** 9n * b); return [m.shares, n.shares, amm.isqrt(a)]; })());
    const v = vault({ assets: a, supply: s, offset: o }); add("vault", { a, s, o, x }, [v.deposit(x).shares, v.mint(x).assets, x <= a && v.deposit(x).shares < s ? v.withdraw(x).shares : -1n, v.worth(s)]);
    const p = staking({ ether: a, shares: b }); add("stake", { a, b, x }, [p.sharesFor(x), p.etherFor(x), p.etherForUp(x)]);
    const m = pegModule({ decimals: d, feeIn: fee, feeOut: fee, reserve: x }); add("peg", { d, fee, x }, [m.sell(x).paid, m.buy(x).cost]);
    const run = { supply: "100", liquid: `${r.int(0, 60)}`, illiquid: `${r.int(0, 60)}`, fire_discount: dec() }, demand = `${r.int(0, 100)}`; add("run", { ...run, demand }, (({ paid, sale_loss, backing_of_the_rest: z }) => [paid, sale_loss, z])(redemptionRun(run, demand)));
    const c = { units: x, decimals: d, price: s, price_decimals: 8, factor: dec() }, debt = { units: big(r, 6), decimals: 6, price: big(r, 4), price_decimals: 8 }; add("ltv", { c, debt }, [loanToValue([c], [debt]).ratio, borrowCapacity([c], [debt], debt)]);
    const pos = ["p", "q", "r"].map((id) => ({ id, value: `${r.int(0, 999)}`, factors: { f: dec(), g: `${r.int(0, 2)}` } })), sh = { f: dec(), g: dec() }; add("factors", { pos, sh }, [factorLoss(pos, sh).total, factorLoss(pos, sh).largest_factor_alone]);
  }
  const run = spawnSync("python3", ["-I", fileURLToPath(new URL("./mechanics_reference.py", import.meta.url))], { input: JSON.stringify(jobs), encoding: "utf8", maxBuffer: 2 ** 28 }); assert.equal(run.status, 0, run.stderr); const theirs = JSON.parse(run.stdout); assert.equal(theirs.length, 4_000); for (const [i, t] of theirs.entries()) assert.deepEqual(ours[i], t, JSON.stringify(jobs[i]));
});
