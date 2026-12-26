import test from "node:test";
import assert from "node:assert/strict";
import { RAY, RELEASES, WAD, account, assess, exact } from "../../../evaluation/network-coverage/verification/aave.mjs";
import { boundaryAccount, forkCase, leg, verify } from "../../../evaluation/network-coverage/verification/compare.mjs";
import { current, forkState } from "../../../evaluation/network-coverage/verification/history.mjs";
import { fixedAccount, validateSnapshot } from "../../../src/domain/lending/position.mjs";
import { PROFILES, profile } from "../../../src/domain/lending/profiles.mjs";
import { prng } from "../../../evaluation/network-coverage/generate.mjs";

const C = (n, lt, o) => leg("collateral", n, lt, o), B = (n, o) => leg("debt", n, 0, o), ONE = 100_000_000n, OLD = "v3.0", NEW = "v3.7", ALL = Object.keys(RELEASES);
const cases = (name, n, f) => { for (let i = 0; i < n; i++) f(prng(`${name}:${i}`), i); };

test("health factor boundary: exactly one is not liquidatable", () => {
  for (const v of ALL) {
    assert.deepEqual([account([C(ONE, 8000), B(80_000_000n)], v)].map((a) => [a.hf, a.liquidatable]), [[WAD, false]]);
    assert.equal(account([C(ONE, 8000), B(80_000_001n)], v).liquidatable, true); assert.equal(account([C(ONE, 8000)], v).hf, null);
  }
});

test("rounding direction of balances, worked by hand", () => {
  // 1 unit at index 1.5 is 1.5: half up gives 2, down gives 1, up gives 2. At 1.25: 1, 1 and 2.
  const at = (index) => ({ index, price: 1n, decimals: 0 }), i15 = (3n * RAY) / 2n, i125 = (5n * RAY) / 4n;
  const v = (r, i) => { const a = account([C(1, 5000, at(i)), B(1, at(i))], r); return [a.collateral, a.debt]; };
  assert.deepEqual(v("v3.4", i15), [2n, 2n]); assert.deepEqual(v("v3.5", i15), [1n, 2n]); assert.deepEqual(v("v3.4", i125), [1n, 1n]); assert.deepEqual(v("v3.5", i125), [1n, 2n]);
  // Value 3 units at price 5 with one decimal is 1.5: debt down is 1, up is 2.
  const p = { price: 5n, decimals: 1 }; assert.equal(account([B(3, p)], "v3.4").debt, 1n); assert.equal(account([B(3, p)], "v3.5").debt, 2n);
});

test("the average threshold is cut before v3.5 and not after", () => {
  // Values 1 at 50% and 2 at 99.99%: weighted 24998, average 8332.67, cut to 8332.
  const legs = [C(ONE, 5000), C(2n * ONE, 9999), B(ONE)];
  assert.equal(account(legs, OLD).average, 8332n); assert.equal(account(legs, OLD).hf, 2_499_600_000_000_000_000n); assert.equal(account(legs, NEW).hf, 2_499_800_000_000_000_000n);
});

test("zero-threshold collateral: left out, counted, and never an effect on v3.7 health", () => {
  const legs = [C(100n * ONE, 8000), B(10n * ONE)], zero = C(2_000_000n * ONE, 0);
  for (const v of ALL) assert.equal(account([...legs, zero], v).hf, 8n * WAD, v);
  assert.equal(account([...legs, zero], "v3.5").collateral, 100n * ONE); assert.equal(account([...legs, zero], "v3.6").collateral, 2_000_100n * ONE); assert.equal(account([...legs, zero], "v3.6").average, 0n);
  assert.equal(account([C(ONE, 8000, { enabled: false }), B(1)], NEW).hf, 0n);
});

test("equal values in different decimals give equal results", () => cases("decimals", 300, (r) => {
  const n = BigInt(r.int(1, 10 ** 9)), d = BigInt(r.int(1, 10 ** 9)), lt = r.int(1, 9900), price = BigInt(r.int(1, 10 ** 9)), at = (x, k) => [x * 10n ** BigInt(k), { decimals: 6 + k, price }];
  const make = (a, b) => { const [x, ox] = at(n, a), [y, oy] = at(d, b); return [C(x, lt, ox), B(y, oy)]; };
  for (const v of [OLD, NEW]) assert.deepEqual(account(make(0, 0), v), account(make(12, 30), v));
}));

test("leg order never matters, and rounding stays within its bound", () => cases("order", 500, (r) => {
  const legs = boundaryAccount(r), e = exact(legs);
  for (const v of ALL) assert.deepEqual(account(r.shuffle(legs), v), account(legs, v));
  // v3.5+ rounds against the borrower, apart from one half-up step of at most half a unit in 10^18.
  const a = account(legs, NEW); assert.ok((a.hf * 2n - 1n) * e.debt <= 2n * WAD * e.weighted, "never flatters");
  if (e.liquidatable && (e.debt - e.weighted) * WAD > e.debt) assert.ok(a.liquidatable, "an account clearly below one is found");
}));

test("health moves the right way where the rules require it", () => cases("monotone", 500, (r) => {
  const legs = boundaryAccount(r), a = account(legs, NEW).hf, more = BigInt(r.int(1, 10 ** 9)), i = legs.findIndex((l) => l.side === "collateral");
  const change = (k, over) => account(legs.map((l, j) => (j === k ? { ...l, ...over } : l)), NEW).hf;
  assert.ok(change(i, { scaled: legs[i].scaled + more }) >= a); assert.ok(change(i, { price: legs[i].price + more }) >= a); assert.ok(change(i, { lt: Math.min(10_000, legs[i].lt + 50) }) >= a);
  assert.ok(change(legs.length - 1, { scaled: legs.at(-1).scaled + more }) <= a); assert.ok(account([...legs, C(more, r.int(0, 9900))], NEW).hf >= a, "extra collateral");
}));

test("before v3.5, extra collateral can lower the health factor, because the average is cut", () => {
  // 1000000 at 80% covers a debt of 800000. Adding 100 at 1% gives an average of 7999.21, cut to 7999,
  // and 1000100 x 79.99% = 799980 no longer covers the debt.
  const legs = [C(1_000_000, 8000), B(800_000)], more = [...legs, C(100, 100)];
  assert.equal(account(legs, OLD).hf, WAD); assert.equal(account(more, OLD).liquidatable, true); assert.equal(account(more, NEW).liquidatable, false); assert.equal(exact(more).liquidatable, false);
});

test("missing, stale and future prices withhold the whole account", () => {
  const at = 1000, p = (o) => ({ value: ONE, observed: 990, known: 995, ...o }), legs = (q) => [{ ...C(ONE, 8000), price: p() }, { ...B(ONE), price: q }], run = (q) => assess(legs(q), NEW, { at, max_age_s: 60 });
  assert.equal(run(p()).status, "computed"); assert.equal(run(p({ observed: 940 })).status, "computed");
  for (const [q, reason] of [[null, "missing"], [p({ observed: 939 }), "stale"], [p({ known: 1001 }), "not_yet_known"], [p({ observed: 1001, known: 1001 }), "not_yet_known"]]) assert.deepEqual(run(q), { status: "withheld", gaps: [{ leg: 1, reason }] });
  assert.throws(() => run(p({ value: 0n })), /price/);
  for (const t of [undefined, NaN, "990", 990.5]) { assert.equal(run(p({ observed: t })).gaps[0].reason, "untimed"); assert.equal(run(p({ known: t })).gaps[0].reason, "untimed"); assert.throws(() => assess(legs(p()), NEW, { at: t, max_age_s: 60 }), /time/); assert.throws(() => assess(legs(p()), NEW, { at, max_age_s: t }), /time/); }
  assert.equal(run(p({ observed: 996 })).gaps[0].reason, "known_before_observed");
});

test("large valid numbers are exact and overflow is refused", () => {
  const big = (1n << 128n) - 1n; assert.equal(account([C(big, 10_000, { decimals: 0, price: 1n }), B(big, { decimals: 0, price: 1n })], NEW).hf, WAD);
  assert.throws(() => account([C((1n << 255n), 8000)], NEW), /uint256_overflow/); assert.throws(() => account([C(big, 8000), B(1), C(1n << 200n, 1)], NEW), /uint256_overflow/);
  for (const bad of [[C(-1, 1)], [C(1, 10_001)], [C(1, 1, { price: 0n })], [C(1, 1, { index: 0n })], [C(1, 1, { decimals: 1.5 })]]) assert.throws(() => account(bad, NEW), TypeError);
  assert.throws(() => account([], "v9"), /unknown_release/); assert.equal(account([C(10n ** 20n, 8000), B(1)], NEW).hf, 8n * 10n ** 37n);
});

test("chain replacement at, below and above the held tip", () => {
  const h = (n, x) => ({ number: n, hash: x }), stored = [h(1, "a1"), h(2, "a2"), h(3, "a3")], at = (served, head, finalized) => forkState({ stored, source: (n) => served.find((x) => x.number === n) ?? null, head, finalized });
  assert.deepEqual(at([...stored, h(4, "a4")], 4, 1), { kind: "same", ancestor: 3 });
  assert.deepEqual(at([h(1, "a1"), h(2, "a2"), h(3, "b3")], 3, 2), { kind: "replaced", ancestor: 2, first_replaced: 3 }); assert.equal(at([h(1, "a1"), h(2, "a2"), h(3, "b3")], 3, 3).kind, "finalized_replaced");
  assert.deepEqual(at([h(1, "a1"), h(2, "b2")], 2, 1), { kind: "replaced", ancestor: 1, first_replaced: 2 }); assert.equal(at([h(1, "a1"), h(2, "a2")], 2, 3).kind, "finalized_replaced", "the source lost a finalized block");
  assert.deepEqual(at(stored, 2, 1), { kind: "replaced", ancestor: 2, first_replaced: 3 }, "a header above the stated head does not count");
  assert.equal(at([h(1, "b1"), h(2, "b2"), h(3, "b3")], 3, 1).reason, "older_than_held"); assert.equal(at([h(1, "a1"), h(3, "a3")], 3, 1).reason, "source_has_no_header"); assert.equal(at([h(1, "a1"), h(2, "b2"), h(3, "a3")], 3, 1).reason, "source_contradicts_itself");
});

test("late revisions: order never matters with a source revision, and is ambiguous without one", () => {
  const d = [{ value: "100", known: 1, revision: 1 }, { value: "101", known: 2, revision: 2 }, { value: "100", known: 3, revision: 1 }], bare = d.map(({ value, known }) => ({ value, known }));
  assert.deepEqual(current(d, 9), { status: "known", value: "101" }); assert.deepEqual(current([...d].reverse(), 9), { status: "known", value: "101" }); assert.equal(current(d, 1).value, "100"); assert.equal(current(d, 0).status, "missing");
  assert.deepEqual(current(bare, 9), { status: "ambiguous", readings: ["100", "101"] }); assert.deepEqual(current(bare, 2), { status: "known", value: "101" });
  assert.equal(current([d[0], { ...d[0], value: "7" }], 9).status, "conflict");
  const tied = [{ value: "100", known: 1 }, { value: "101", known: 1 }]; for (const x of [tied, [...tied].reverse()]) assert.deepEqual(current(x, 9), { status: "ambiguous", readings: ["100", "101"] });
  const mixed = [{ value: "101", known: 1, revision: 2 }, { value: "100", known: 2 }]; for (const x of [mixed, [...mixed].reverse()]) assert.equal(current(x, 9).status, "ambiguous");
});

test("generated forks: the reference agrees with how each case was built", () => cases("fork", 500, (r) => {
  const c = forkCase(r), by = new Map(c.source.map((h) => [h.number, h])), s = forkState({ stored: c.stored, source: (n) => by.get(n) ?? null, head: c.incoming.number, finalized: c.finalized });
  const split = Math.max(...c.source.filter((h) => h.hash.startsWith("a")).map((h) => h.number)), tip = c.stored.at(-1).number;
  assert.equal(s.kind, split === tip ? "same" : split + 1 <= c.finalized ? "finalized_replaced" : "replaced"); assert.equal(s.ancestor, split);
}));

test("the lending module of #22 agrees with this separate reference on every release it supports", () => {
  const seen = "2025-12-31T23:59:00Z", ids = Object.keys(PROFILES); assert.ok(ids.length >= 5);
  cases("module", 400, (r) => {
    const legs = boundaryAccount(r), [a] = validateSnapshot({ schema: "dsi-lending-snapshot/1", as_of: "2026-01-01T00:00:00Z", base_currency: { symbol: "SYNTH", decimals: 8 }, max_price_age_seconds: 3600, accounts: [{ account_id: "a", legs: legs.map((l, i) => ({ leg_id: `l${i}`, side: l.side, decimals: l.decimals, scaled_balance: String(l.scaled), index_ray: String(l.index), price: { status: "observed", value: String(l.price), observed_at: seen, known_at: seen, source_id: "synthetic:oracle" }, ...(l.side === "collateral" ? { liquidation_threshold_bps: l.lt, ltv_bps: 0, enabled_as_collateral: true } : {}) })) }] });
    for (const id of ids) { const x = fixedAccount(a.legs, profile(id)), y = account(legs, id.replace("aave-", "")); assert.deepEqual([x.collateral, x.debt, x.avgLt, x.hf], [y.collateral, y.debt, y.average, y.hf], id); }
  });
});

test("the differences reported with PR 52, against the pinned website", { skip: !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website clone that has the locked commit" }, () => {
  const r = verify(process.env.DSI_WEBSITE_REPO, { runs: 300 }); assert.equal(r.unexplained, 0);
  const same = Object.entries(r.minimal).filter(([, m]) => m.reference === m.website).map(([k]) => k);
  assert.deepEqual(same, ["truncated_average_replay", "next_block_reveals_replacement", "next_block_reveals_finalized"]);
});

test("the same questions against website main of 2026-12-25: what is fixed and what is not", { skip: !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website clone that has the locked commit" }, () => {
  const r = verify(process.env.DSI_WEBSITE_REPO, { runs: 300, revision: "current" }); assert.equal(r.unexplained, 0);
  const open = Object.entries(r.minimal).filter(([, m]) => m.reference !== m.website).map(([k]) => k); assert.deepEqual(open, ["zero_threshold_position", "old_value_returns_later"]);
  assert.equal(r.generated.lending["equals_v3.0"], 300); assert.ok(r.generated.lending["v3.0_and_v3.7_verdicts_differ"] > 0, "a version difference remains");
});
