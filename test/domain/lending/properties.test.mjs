import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { forAll, prng } from "../../../src/domain/replay/lib/prng.mjs";
import { reconstruct, validateSnapshot, SnapshotError, priceProblem } from "../../../src/domain/lending/position.mjs";
import { scaledBalances, TapeError } from "../../../src/domain/lending/events.mjs";
import { PROFILES, profile } from "../../../src/domain/lending/profiles.mjs";
import { WAD, RAY, U256_MAX, YEAR_SECONDS, mulDiv, linearFactor, compoundFactor, FixedError } from "../../../src/domain/lending/fixed.mjs";

const golden = JSON.parse(readFileSync(new URL("./golden.v1.json", import.meta.url)));
const AS_OF = "2026-01-01T00:00:00Z", OBS = "2025-12-31T23:59:00Z";
const ids = Object.keys(PROFILES);
const price = (value) => ({ status: "observed", value: String(value), observed_at: OBS, known_at: OBS, source_id: "synthetic:oracle" });
const legOf = (r, i, side) => {
  const decimals = r.pick([0, 2, 6, 8, 18]);
  const l = { leg_id: `${side}-${i}`, asset: `synthetic:${i}`, side, decimals, scaled_balance: r.big(0n, 10n ** BigInt(decimals + r.int(0, 7))).toString(),
    index_ray: r.pick([RAY, r.big(RAY, 4n * RAY), RAY + RAY / 2n, RAY + 1n]).toString(), price: price(r.big(1n, 10n ** BigInt(r.int(1, 13)))) };
  if (side === "collateral") { l.liquidation_threshold_bps = r.pick([0, 8000, 8001, r.int(1, 9999)]); l.ltv_bps = r.int(0, l.liquidation_threshold_bps); l.enabled_as_collateral = r.bool(0.9); }
  return l;
};
const snap = (r, accounts = 2) => ({ schema: "dsi-lending-snapshot/1", as_of: AS_OF, base_currency: { symbol: "SYNTH", decimals: 8 }, max_price_age_seconds: 3600,
  accounts: Array.from({ length: accounts }, (_, a) => ({ account_id: `acct-${a}`, legs: [
    ...Array.from({ length: r.int(0, 4) }, (_, i) => legOf(r, i, "collateral")), ...Array.from({ length: r.int(0, 3) }, (_, i) => legOf(r, i, "debt"))] })) });

test("Python and JavaScript references agree on every golden case and 2,000 generated snapshots", (t) => {
  const probe = spawnSync("python3", ["--version"]);
  if (probe.status !== 0) return t.skip("python3 is not available: the second reference did not run");
  const jobs = [];
  for (const c of golden.cases) for (const p of ids) jobs.push({ profile: p, snapshot: c.snapshot });
  for (let i = 0; i < 2000; i++) jobs.push({ profile: ids[i % ids.length], snapshot: snap(prng(910_000 + i)) });
  const out = spawnSync("python3", ["-I", fileURLToPath(new URL("./reference.py", import.meta.url))], { input: jobs.map((j) => JSON.stringify(j)).join("\n"), encoding: "utf8", maxBuffer: 1 << 28 });
  assert.equal(out.status, 0, out.stderr);
  const lines = out.stdout.trim().split("\n").map((l) => JSON.parse(l));
  assert.equal(lines.length, jobs.length);
  let determined = 0;
  jobs.forEach((j, i) => {
    const js = reconstruct(j.snapshot, j.profile).accounts.map((a) => a.health_state === "undetermined" ? { account_id: a.account_id, undetermined: true }
      : (determined++, { account_id: a.account_id, undetermined: false, health_factor: a.exact.health_factor, ltv: a.exact.ltv, buffer: a.exact.buffer, fixed: a.fixed }));
    assert.deepEqual(js, lines[i], `job ${i} ${j.profile}`);
  });
  assert.ok(determined > 3500);
});

test("property: every leg order gives the same result", () => {
  forAll({ seed: 11, runs: 300, gen: (r) => { const s = snap(r); return { s, shuffled: { ...s, accounts: r.shuffle(s.accounts).map((a) => ({ ...a, legs: r.shuffle(a.legs) })) } }; },
    prop: ({ s, shuffled }) => { for (const p of ids) assert.deepEqual(reconstruct(s, p).accounts, reconstruct(shuffled, p).accounts); } });
});

test("property: rescaling token decimals leaves exact values unchanged", () => {
  forAll({ seed: 12, runs: 300, gen: (r) => ({ s: snap(r), up: r.int(1, 12) }), prop: ({ s, up }) => {
    const scaled = structuredClone(s);
    for (const a of scaled.accounts) for (const l of a.legs) { l.decimals += up; l.scaled_balance = (BigInt(l.scaled_balance) * 10n ** BigInt(up)).toString(); }
    assert.deepEqual(reconstruct(scaled, "aave-v3.5").accounts.map((a) => a.exact), reconstruct(s, "aave-v3.5").accounts.map((a) => a.exact));
  } });
});

test("property: raising a collateral price never lowers HF; raising a debt price never raises it", () => {
  forAll({ seed: 13, runs: 300, gen: (r) => ({ s: snap(r, 1), side: r.pick(["collateral", "debt"]) }), prop: ({ s, side }) => {
    const moved = structuredClone(s);
    for (const l of moved.accounts[0].legs) if (l.side === side) l.price.value = (BigInt(l.price.value) * 2n).toString();
    const a = reconstruct(s, "aave-v3.5").accounts[0].exact.health_factor, b = reconstruct(moved, "aave-v3.5").accounts[0].exact.health_factor;
    if (a === null) return true;
    const c = R.cmp(R.parse(b), R.parse(a));
    return side === "collateral" ? c >= 0 || "fell" : c <= 0 || "rose";
  } });
});

test("property: the directed profile never states a higher value-weighted position than the exact one", () => {
  forAll({ seed: 14, runs: 400, gen: (r) => snap(r, 1), prop: (s) => {
    for (const p of ["aave-v3.5", "aave-v3.7"]) {
      const a = reconstruct(s, p).accounts[0];
      const base = 10n ** 8n;
      if (R.cmp(R.rat(BigInt(a.fixed.total_debt_base), base), R.parse(a.exact.debt_value)) < 0) return "debt understated";
      if (R.cmp(R.rat(BigInt(a.fixed.total_collateral_base), base), R.parse(a.exact.collateral_value)) > 0) return "collateral overstated";
      if (a.exact.health_factor !== null && R.cmp(R.rat(BigInt(a.fixed.health_factor_wad), WAD), R.add(R.parse(a.exact.health_factor), R.rat(1n, WAD))) > 0) return "HF overstated";
      if (a.exact.debt_value !== "0" && a.fixed.total_debt_base === "0") return "debt vanished";
    }
  } });
});

test("property: bounds from a missing price contain the value once the price arrives", () => {
  let tested = 0;
  forAll({ seed: 15, runs: 600, gen: (r) => ({ s: snap(r, 1), k: r.int(0, 20) }), prop: ({ s, k }) => {
    const legs = s.accounts[0].legs; if (!legs.length) return true;
    const full = reconstruct(s, "aave-v3.5").accounts[0];
    if (full.exact.health_factor === null) return true;
    const dark = structuredClone(s); dark.accounts[0].legs[k % legs.length].price = { status: "unavailable", reason: "provider_timeout" };
    const a = reconstruct(dark, "aave-v3.5").accounts[0];
    if (a.health_state !== "undetermined") return true; // the leg was empty or disabled
    tested++;
    const hf = R.parse(full.exact.health_factor);
    if (a.bounds.lower && R.lt(hf, R.parse(a.bounds.lower))) return "below lower bound";
    if (a.bounds.upper && R.lt(R.parse(a.bounds.upper), hf)) return "above upper bound";
    if (a.liquidation_eligible === true && !R.lt(hf, R.ONE)) return "wrong certain breach";
    if (a.liquidation_eligible === false && R.lt(hf, R.ONE)) return "wrong certain safety";
  } });
  assert.ok(tested > 200, `only ${tested} informative cases`);
});

test("property: directed mint and burn can never leave a balance below zero or strand debt", () => {
  forAll({ seed: 16, runs: 2000, gen: (r) => ({ s: r.big(1n, 10n ** 24n), i: r.big(RAY, 9n * RAY) }), prop: ({ s, i }) => {
    const aBalance = mulDiv(s, i, RAY, "floor"), burned = mulDiv(aBalance, RAY, i, "ceil");
    if (burned > s) return "withdrawing the full balance burns more than was held";
    const owed = mulDiv(s, i, RAY, "ceil"), cleared = mulDiv(owed, RAY, i, "floor");
    if (cleared < s) return "repaying the full debt leaves a remainder";
  } });
});

const ev = (block, tx_index, log_index, kind, amount, extra = {}) => ({ chain: "synthetic:1", block, block_hash: `h${block}`, tx_index, log_index, kind, account_id: "a", asset: "x", amount: String(amount), index_ray: RAY.toString(), ...extra });
test("events: arrival order and duplicates have no economic effect", () => {
  const tape = [ev(1, 0, 0, "supply", 100), ev(1, 0, 1, "borrow", 40), ev(2, 3, 0, "repay", 10), ev(3, 0, 0, "withdraw", 25), ev(3, 0, 4, "supply", 5)];
  const want = scaledBalances(tape, "aave-v3.5");
  assert.deepEqual(want.balances.map((b) => [b.side, b.scaled_balance]), [["collateral", "80"], ["debt", "30"]]);
  for (let s = 0; s < 50; s++) { const r = prng(s); const got = scaledBalances(r.shuffle([...tape, r.pick(tape), r.pick(tape)]), "aave-v3.5"); assert.deepEqual(got.balances, want.balances); assert.equal(got.duplicates, 2); }
});
test("events: contradictions are refused", () => {
  const code = (tape, c) => assert.throws(() => scaledBalances(tape, "aave-v3.5"), (e) => e instanceof TapeError && e.code === c);
  code([ev(1, 0, 0, "supply", 1), ev(1, 0, 0, "supply", 2)], "conflicting_duplicate");
  code([ev(1, 0, 0, "supply", 1), ev(1, 0, 1, "supply", 1, { block_hash: "other" })], "two_hashes_at_height");
  code([ev(1, 0, 0, "withdraw", 1)], "negative_scaled_balance");
  code([ev(1, 0, 0, "flashloan", 1)], "unknown_event_kind");
  code([ev(-1, 0, 0, "supply", 1)], "bad_ordinal");
});
test("events: rounding direction by release on an inexact index", () => {
  const i = { index_ray: (3n * RAY).toString() };
  const run = (kind, p) => scaledBalances([ev(1, 0, 0, kind, 5, i)], p).balances[0].scaled_balance; // 5/3 = 1.67
  assert.equal(run("supply", "aave-v3.5"), "1"); assert.equal(run("borrow", "aave-v3.5"), "2");
  assert.equal(run("supply", "aave-v3.4"), "2"); assert.equal(run("borrow", "aave-v3.4"), "2");
  const after = (first, second, p) => scaledBalances([ev(1, 0, 0, first, 30, i), ev(2, 0, 0, second, 5, i)], p).balances[0].scaled_balance;
  assert.equal(after("supply", "withdraw", "aave-v3.5"), "8"); assert.equal(after("borrow", "repay", "aave-v3.5"), "9");
});

test("mulDiv: directions, ties and 256-bit refusal", () => {
  assert.deepEqual(["floor", "half_up", "ceil"].map((m) => mulDiv(5n, 1n, 2n, m)), [2n, 3n, 3n]);
  assert.deepEqual(["floor", "half_up", "ceil"].map((m) => mulDiv(4n, 1n, 3n, m)), [1n, 1n, 2n]);
  assert.equal(mulDiv(6n, 1n, 3n, "ceil"), 2n);
  assert.throws(() => mulDiv(U256_MAX, 2n, 1n, "floor"), (e) => e instanceof FixedError && e.code === "u256_overflow");
  assert.throws(() => mulDiv(U256_MAX, 1n, 3n, "half_up"), (e) => e.code === "u256_overflow");
  assert.equal(mulDiv(U256_MAX, 1n, 1n, "floor"), U256_MAX);
  assert.throws(() => mulDiv(1n, 1n, 0n, "floor"), (e) => e.code === "division_by_zero");
  assert.throws(() => mulDiv(-1n, 1n, 1n, "floor"), (e) => e.code === "u256_underflow");
  assert.throws(() => mulDiv(1n, 1n, 1n), TypeError);
});
test("interest: 10% for one year against exact series values", () => {
  const rate = RAY / 10n;
  assert.equal(linearFactor(rate, YEAR_SECONDS), RAY + RAY / 10n);
  // 1 + 0.1 + 0.005 + 0.000166.. = 1.105166666..
  assert.equal(compoundFactor(rate, YEAR_SECONDS, "taylor3"), 1105166666666666666666666667n);
  assert.equal(compoundFactor(rate, 0n, "taylor3"), RAY);
  // Independent rational evaluation of the three-term binomial expansion.
  const n = YEAR_SECONDS, r = R.rat(1n, 10n * n);
  const want = [R.ONE, R.mul(R.rat(n), r), R.mul(R.rat(n * (n - 1n), 2n), R.mul(r, r)), R.mul(R.rat(n * (n - 1n) * (n - 2n), 6n), R.mul(r, R.mul(r, r)))].reduce(R.add);
  const got = R.rat(compoundFactor(rate, n, "binomial3"), RAY);
  // The cubed per-second rate keeps only two digits (31 of 31.88 ray units), so
  // the older method underpays by about 4.6e-6 over a year. That is a property
  // of the release, not an error in this reference.
  const gap = R.sub(want, got);
  assert.ok(R.lt(R.rat(4n, 10n ** 6n), gap) && R.lt(gap, R.rat(5n, 10n ** 6n)), R.toFixed(gap, 12, "halfUp"));
  assert.equal(compoundFactor(rate, 1n, "binomial3"), RAY + rate / YEAR_SECONDS);
  assert.throws(() => compoundFactor(rate, 1n, "exp"), TypeError);
});

test("price usability is decided at the exact limits", () => {
  const p = (o, k = o, v = "1") => ({ status: "observed", value: v, observed_at: o, known_at: k });
  assert.equal(priceProblem(p("2025-12-31T23:00:00Z"), AS_OF, 3600), null);
  assert.equal(priceProblem(p("2025-12-31T22:59:59Z"), AS_OF, 3600), "stale");
  assert.equal(priceProblem(p(AS_OF), AS_OF, 3600), null);
  assert.equal(priceProblem(p("2025-12-31T23:59:59Z", "2026-01-01T00:00:01Z"), AS_OF, 3600), "not_yet_known");
  assert.equal(priceProblem(p(AS_OF, OBS), AS_OF, 3600), "observed_after_known");
  assert.equal(priceProblem(p(OBS, OBS, "0"), AS_OF, 3600), "non_positive");
  assert.equal(priceProblem(p(OBS, OBS, "-5"), AS_OF, 3600), "malformed");
  assert.equal(priceProblem(p(OBS, OBS, 5), AS_OF, 3600), "malformed");
  assert.equal(priceProblem({ status: "withheld" }, AS_OF, 3600), "withheld");
  assert.equal(priceProblem(undefined, AS_OF, 3600), "missing");
});
test("snapshot validation refuses ambiguous input", () => {
  const s = golden.cases[0].snapshot;
  const bad = (f, code) => { const c = structuredClone(s); f(c); assert.throws(() => validateSnapshot(c), (e) => e instanceof SnapshotError && e.code === code, code); };
  bad((c) => { c.schema = "x"; }, "unsupported_schema");
  bad((c) => { c.accounts.push(c.accounts[0]); }, "duplicate_account");
  bad((c) => { c.accounts[0].legs.push(c.accounts[0].legs[0]); }, "duplicate_or_missing_leg");
  bad((c) => { c.accounts[0].legs[0].scaled_balance = 100; }, "expected_uint_string");
  bad((c) => { c.accounts[0].legs[0].scaled_balance = "1e18"; }, "expected_uint_string");
  bad((c) => { c.accounts[0].legs[0].index_ray = "1"; }, "index_below_one");
  bad((c) => { c.accounts[0].legs[0].ltv_bps = 8001; }, "ltv_above_threshold");
  bad((c) => { c.accounts[0].legs[0].liquidation_threshold_bps = 10001; }, "expected_bps");
  bad((c) => { c.accounts[0].legs[0].side = "other"; }, "bad_side");
  bad((c) => { c.accounts[0].legs[0].decimals = -1; }, "bad_decimals");
  bad((c) => { delete c.accounts[0].legs[0].enabled_as_collateral; }, "bad_collateral_flag");
  bad((c) => { c.max_price_age_seconds = -1; }, "bad_max_price_age");
  bad((c) => { c.base_currency = {}; }, "bad_base_currency");
  assert.throws(() => profile("aave-v9"), /unsupported_rounding_profile/);
  assert.throws(() => profile("toString"), /unsupported_rounding_profile/);
});
test("unknown debt with no collateral is a certain breach; no debt at all is certain safety", () => {
  const dark = { status: "unavailable", reason: "x" };
  const mk = (legs) => ({ ...golden.cases[0].snapshot, accounts: [{ account_id: "a", legs }] });
  const debt = { leg_id: "d", asset: "d", side: "debt", scaled_balance: "5", index_ray: RAY.toString(), decimals: 0, price: dark };
  const col = { leg_id: "c", asset: "c", side: "collateral", scaled_balance: "5", index_ray: RAY.toString(), decimals: 0, price: dark, liquidation_threshold_bps: 8000, ltv_bps: 1, enabled_as_collateral: true };
  assert.equal(reconstruct(mk([debt]), "aave-v3.5").accounts[0].liquidation_eligible, true);
  assert.equal(reconstruct(mk([col]), "aave-v3.5").accounts[0].liquidation_eligible, false);
  const both = reconstruct(mk([col, debt]), "aave-v3.5");
  assert.equal(both.accounts[0].liquidation_eligible, null); assert.equal(both.portfolio.state, "undetermined");
});
test("zero-threshold collateral: counted from v3.6, HF unchanged", () => {
  const s = structuredClone(golden.cases[0].snapshot);
  s.accounts[0].legs.push({ ...s.accounts[0].legs[0], leg_id: "zero", liquidation_threshold_bps: 0, ltv_bps: 0 });
  const f = (p) => reconstruct(s, p).accounts[0].fixed;
  assert.equal(f("aave-v3.5").total_collateral_base, "10000000000"); assert.equal(f("aave-v3.6").total_collateral_base, "20000000000");
  assert.equal(f("aave-v3.5").health_factor_wad, f("aave-v3.6").health_factor_wad);
});
// ---- regressions from the independent review -------------------------------
test("property: a verdict from bounds never contradicts the release's own integer verdict", () => {
  const settled = { true: 0, false: 0 };
  forAll({ seed: 16, runs: 6000, gen: (r) => {
    // Accounts within a few units of the line, where rounding decides the verdict.
    const decimals = r.pick([0, 2, 6]), one = 10n ** BigInt(decimals), leg = (i, side, units, x = {}) => ({ leg_id: `${side}-${i}`, asset: `synthetic:${side}${i}`, side, decimals, scaled_balance: units.toString(), index_ray: r.pick([RAY, RAY + RAY / 4n, RAY + 1n]).toString(), price: price(r.pick([1n, 7n, 10n ** 8n])), ...(side === "collateral" ? { liquidation_threshold_bps: r.pick([1, 7999, 8000]), ltv_bps: 0, enabled_as_collateral: true } : {}), ...x });
    const c = leg(0, "collateral", r.big(1n, 5000n) * one, { liquidation_threshold_bps: 8000 }), value = (l) => BigInt(l.scaled_balance) * BigInt(l.index_ray) * BigInt(l.price.value);
    const d = leg(0, "debt", 1n); d.scaled_balance = (value(c) * 8n / 10n / (BigInt(d.index_ray) * BigInt(d.price.value)) + BigInt(r.int(-3, 3))).toString(); if (BigInt(d.scaled_balance) < 1n) d.scaled_balance = "1";
    const dark = r.bool() ? leg(1, "collateral", r.big(1n, 20n)) : leg(1, "debt", r.big(1n, 20n)), s = snap(r, 1); s.accounts[0].legs = r.shuffle([c, d, dark]); return { s, dark: dark.leg_id, p: r.pick(ids) };
  }, prop: ({ s, dark, p }) => {
    const hidden = structuredClone(s); hidden.accounts[0].legs.find((l) => l.leg_id === dark).price = { status: "unavailable", reason: "provider_timeout" };
    const a = reconstruct(hidden, p).accounts[0].liquidation_eligible, b = reconstruct(s, p).accounts[0].liquidation_eligible;
    if (a !== null) { settled[a]++; if (a !== b) return `${p}: bound says ${a}, priced says ${b}`; }
  } });
  assert.ok(settled.true > 100 && settled.false > 100, JSON.stringify(settled));
});
test("the worst health factor is unknown while any account is undetermined", () => {
  const s = snap(prng(1), 2), leg = (side, units, x = {}) => ({ leg_id: side, asset: `synthetic:${side}`, side, decimals: 0, scaled_balance: units, index_ray: RAY.toString(), price: price(1), ...x }), col = (units) => leg("collateral", units, { liquidation_threshold_bps: 8000, ltv_bps: 0, enabled_as_collateral: true });
  s.accounts[0].legs = [col("1000"), leg("debt", "1000"), leg("debt", "5", { leg_id: "dark", price: { status: "unavailable", reason: "provider_timeout" } })]; s.accounts[1].legs = [col("1000"), leg("debt", "100")];
  const { portfolio } = reconstruct(s, "aave-v3.7"); assert.equal(portfolio.worst_health_factor, null); assert.equal(portfolio.worst_known_health_factor, "8");
});
test("events: mixed chains and amounts that are not plain integers are refused", () => {
  assert.throws(() => scaledBalances([ev(1, 0, 0, "supply", 100), ev(1, 0, 0, "withdraw", 60, { chain: "synthetic:2", block_hash: "z" })], "aave-v3.7"), (e) => e instanceof TapeError && e.code === "mixed_chains");
  for (const amount of ["", "0x10", "-1", "01", 5, null]) assert.throws(() => scaledBalances([ev(1, 0, 0, "supply", 1, { amount })], "aave-v3.7"), (e) => e.code === "expected_uint_string"); assert.throws(() => scaledBalances([ev(1, 0, 0, "supply", 1, { index_ray: "0" })], "aave-v3.7"), (e) => e.code === "index_below_one");
});
// ---- gaps found by the mutation run -----------------------------------------
test("events: a withdrawal needs an earlier supply by block, transaction and log position", () => {
  const ok = (a, b) => scaledBalances([{ ...ev(...b, "withdraw", 5) }, ev(...a, "supply", 5)], "aave-v3.7"), no = (a, b) => assert.throws(() => ok(a, b), (e) => e.code === "negative_scaled_balance");
  for (const [a, b] of [[[1, 9, 9], [2, 0, 0]], [[1, 1, 9], [1, 2, 0]], [[1, 1, 1], [1, 1, 2]]]) { assert.deepEqual(ok(a, b).balances[0].scaled_balance, "0"); no(b, a); }
  const two = scaledBalances([ev(1, 0, 0, "supply", 1, { account_id: "b" }), ev(1, 0, 1, "supply", 1, { account_id: "a" }), ev(1, 0, 2, "borrow", 1, { account_id: "a" })], "aave-v3.7"); assert.deepEqual(two.balances.map((b) => b.account_id + b.side), ["acollateral", "adebt", "bcollateral"]);
});
const plain = (side, units, x = {}) => ({ leg_id: side, asset: `synthetic:${side}`, side, decimals: 0, scaled_balance: String(units), index_ray: RAY.toString(), price: price(1), ...(side === "collateral" ? { liquidation_threshold_bps: 8000, ltv_bps: 5000, enabled_as_collateral: true } : {}), ...x });
const single = (...legs) => ({ ...snap(prng(1), 1), accounts: [{ account_id: "a", legs }] });
test("the uniform price drop to the threshold is exact, and absent once past it", () => {
  const drop = (debt) => reconstruct(single(plain("collateral", 1000), ...(debt ? [plain("debt", debt)] : [])), "aave-v3.7").accounts[0]; const found = (a) => JSON.stringify(a).match(/"uniform_price_drop_to_threshold":("[^"]*"|null)/)[1];
  assert.equal(found(drop(600)), '"1/4"'); assert.equal(found(drop(800)), '"0"'); assert.equal(found(drop(801)), "null"); assert.equal(found(drop(0)), "null"); assert.equal(drop(400).fixed.available_borrows_base, "100"); assert.equal(drop(500).fixed.available_borrows_base, "0"); assert.equal(drop(600).fixed.available_borrows_base, "0");
});
test("snapshot limits are inclusive, and wrong types are refused", () => {
  const good = (f) => { const s = single(plain("collateral", 1)); f(s, s.accounts[0].legs[0]); assert.doesNotThrow(() => validateSnapshot(s)); }, bad = (f, code) => { const s = single(plain("collateral", 1)); f(s, s.accounts[0].legs[0]); assert.throws(() => validateSnapshot(s), (e) => e instanceof SnapshotError && e.code === code, code); };
  good((s, l) => { l.decimals = 36; }); good((s, l) => { l.liquidation_threshold_bps = 10000; }); good((s) => { s.max_price_age_seconds = 0; }); good((s) => { s.base_currency.decimals = 0; }); good((s) => { s.base_currency.decimals = 36; });
  bad((s, l) => { l.decimals = 37; }, "bad_decimals"); bad((s, l) => { l.decimals = 1.5; }, "bad_decimals"); bad((s, l) => { l.ltv_bps = 0.5; }, "expected_bps"); bad((s, l) => { l.ltv_bps = -1; }, "expected_bps"); bad((s) => { s.max_price_age_seconds = 1.5; }, "bad_max_price_age"); for (const d of [-1, 37, 1.5]) bad((s) => { s.base_currency.decimals = d; }, "bad_base_currency");
  bad((s) => { s.accounts[0].account_id = ""; }, "bad_account_id"); bad((s) => { s.accounts[0].account_id = 5; }, "bad_account_id"); bad((s, l) => { l.leg_id = ""; }, "duplicate_or_missing_leg"); bad((s, l) => { l.leg_id = 5; }, "duplicate_or_missing_leg");
  assert.equal(priceProblem("x", AS_OF, 1), "missing"); assert.equal(priceProblem({ status: "unavailable", reason: "timeout" }, AS_OF, 1), "timeout"); assert.equal(priceProblem({ status: "disputed" }, AS_OF, 1), "disputed"); assert.equal(priceProblem({}, AS_OF, 1), "missing");
});
test("the worst known health factor is the lowest one, and accounts are listed by id", () => { const s = single(plain("collateral", 1000), plain("debt", 100)); s.accounts = [{ account_id: "z", legs: s.accounts[0].legs }, { account_id: "b", legs: [plain("collateral", 1000), plain("debt", 400)] }]; const out = reconstruct(s, "aave-v3.7"); assert.deepEqual(out.accounts.map((a) => a.account_id), ["b", "z"]); assert.equal(out.portfolio.worst_known_health_factor, "2"); assert.equal(out.portfolio.worst_health_factor, "2"); });
test("the basis of a verdict is stated, and the 256-bit limit is the real one", () => { const dark = { status: "unavailable", reason: "x" }, basis = (...legs) => reconstruct(single(...legs), "aave-v3.7").accounts[0].eligibility_basis; assert.equal(basis(plain("collateral", 1), plain("debt", 1)), "fixed"); assert.equal(basis(plain("debt", 1, { price: dark })), "bound"); assert.equal(basis(plain("collateral", 1, { price: dark }), plain("debt", 1)), "undetermined"); assert.equal(U256_MAX, BigInt(`0x${"f".repeat(64)}`)); });
// ---- gaps found by the mutation run -----------------------------------------
test("compound interest by hand: at 100% a second the first terms are exact powers of two", () => { const r = RAY * YEAR_SECONDS; assert.deepEqual([1n, 2n, 3n].map((n) => compoundFactor(r, n, "binomial3")), [2n * RAY, 4n * RAY, 8n * RAY]); assert.equal(compoundFactor(r, 5n, "binomial3"), 26n * RAY, "1 + 5 + 10 + 10"); });
test("a price that is null, a number or a text is missing", () => { for (const p of [null, undefined, 5, "5"]) assert.equal(priceProblem(p, AS_OF, 60), "missing", String(p)); });
test("untruncated health factor: half up at the finer scale can carry into the last unit", async () => { const { fixedAccount } = await import("../../../src/domain/lending/position.mjs"), leg = (side, v, lt) => ({ side, scaled: BigInt(v), index: RAY, price: { value: "1" }, unit: 1n, lt, ltv: 0n }); /* 1e18 / 100003000090002 is 9999.7: rounded up to 10000, then divided by 10000 */ assert.equal(fixedAccount([leg("collateral", 1n, 1n), leg("debt", 100_003_000_090_002n, 0n)], PROFILES["aave-v3.7"]).hf, 1n); assert.equal(fixedAccount([leg("collateral", 1n, 1n), leg("debt", 100_006_000_360_021n, 0n)], PROFILES["aave-v3.7"]).hf, 0n); });
