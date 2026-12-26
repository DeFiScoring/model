import test from "node:test";
import assert from "node:assert/strict";
import * as R from "../../../src/domain/replay/lib/rational.mjs";
import { prng, shrinkList, forAll } from "../../../src/domain/replay/lib/prng.mjs";
import { instant, isInstant, knownAt, independence, EVIDENCE_CLASSES, DOSSIER_CLASS } from "../../../src/domain/replay/lib/evidence.mjs";
import { deepFreeze } from "../../../src/domain/replay/lib/canonical.mjs";

test("rationals: normal form, parsing and refusals", () => {
  assert.equal(R.toString(R.rat(6n, -8n)), "-3/4"); assert.equal(R.toString(R.parse("-1.250")), "-5/4"); assert.equal(R.toString(R.parse("10/4")), "5/2"); assert.equal(R.toString(R.rat(0n, -5n)), "0");
  for (const bad of ["1e5", "", " 1", ".5", "1.", "+1", "NaN", "1/-2"]) assert.throws(() => R.parse(bad), TypeError, bad); assert.throws(() => R.parse(1), TypeError); assert.throws(() => R.rat(1n, 0n)); assert.throws(() => R.div(R.ONE, R.ZERO)); assert.throws(() => R.parse("1/0"));
});
test("rounding modes on both signs and at ties", () => {
  const x = (n, d) => R.rat(BigInt(n), BigInt(d)); assert.deepEqual([x(7, 2), x(-7, 2), x(4, 1)].map(R.floor), [3n, -4n, 4n]); assert.deepEqual([x(7, 2), x(-7, 2), x(4, 1)].map(R.ceil), [4n, -3n, 4n]); assert.deepEqual([x(1, 2), x(-1, 2), x(1, 3), x(5, 3)].map(R.halfUp), [1n, -1n, 0n, 2n]);
  assert.equal(R.toFixed(x(-1, 3), 2, "floor"), "-0.34"); assert.equal(R.toFixed(x(1, 200), 2, "halfUp"), "0.01"); assert.equal(R.toFixed(x(7, 2), 0, "ceil"), "4"); assert.throws(() => R.toFixed(R.ONE, 2), /rounding_mode/);
});
test("rationals obey field laws; toNumber is close at extreme sizes", () => {
  forAll({ seed: 61, runs: 400, gen: (r) => Array.from({ length: 3 }, () => R.rat(r.big(-1000n, 1000n), r.big(1n, 1000n))), prop: ([a, b, c]) => { assert.ok(R.eq(R.mul(a, R.add(b, c)), R.add(R.mul(a, b), R.mul(a, c)))); assert.ok(R.eq(R.sub(R.add(a, b), b), a)); if (b.n) assert.ok(R.eq(R.mul(R.div(a, b), b), a)); assert.equal(R.cmp(a, b), -R.cmp(b, a) + 0); assert.ok(R.cmp(R.min(a, b), R.max(a, b)) <= 0); const f = R.rat(R.floor(a)); assert.ok(R.cmp(f, a) <= 0 && R.lt(R.sub(a, f), R.ONE)); assert.ok(Math.abs(R.toNumber(a) - Number(a.n) / Number(a.d)) < 1e-12); } });
  assert.equal(R.toNumber(R.rat(3n * 10n ** 400n, 10n ** 400n)), 3); assert.ok(Math.abs(R.toNumber(R.rat(1n, 10n ** 30n)) / 1e-30 - 1) < 1e-12);
});
test("generator matches the published SplitMix64 vectors, stays in range and shrinks", () => {
  const r = prng(1234567); assert.deepEqual([r.next(), r.next(), r.next()], [6457827717110365317n, 3203168211198807973n, 9817491932198370423n]);
  const q = prng(5), seen = new Set(Array.from({ length: 300 }, () => q.int(-1, 2))); assert.deepEqual([...seen].sort((a, b) => a - b), [-1, 0, 1, 2]); assert.throws(() => q.int(2, 1)); const xs = Array.from({ length: 20_000 }, () => q.normal()), m = xs.reduce((a, b) => a + b) / xs.length; assert.ok(Math.abs(m) < 0.03); assert.ok(Math.abs(xs.reduce((a, x) => a + x * x, 0) / xs.length - 1) < 0.05); assert.deepEqual([...q.shuffle([1, 2, 3, 4])].sort(), [1, 2, 3, 4]);
  assert.deepEqual(shrinkList([1, 9, 2, 7, 3, 4], (v) => v.includes(9) && v.includes(4)), [9, 4]); assert.throws(() => forAll({ seed: 1, runs: 50, gen: (r2) => r2.int(0, 9), prop: (x) => x < 9 }), /seed=1 case=\d+ reason=false/);
});
test("times are strict UTC; independence never counts an unknown upstream", () => {
  assert.equal(instant("2026-01-01T00:00:00.5Z") - instant("2026-01-01T00:00:00Z"), 500); for (const bad of ["2026-02-30T00:00:00Z", "2026-01-01", "2026-01-01T00:00:00+01:00", 5, null, "2026-01-01T24:00:00Z"]) assert.equal(isInstant(bad), false, String(bad)); assert.equal(knownAt({ known_at: "2026-01-02T00:00:00Z" }, "2026-01-02T00:00:00Z"), true); assert.equal(knownAt({ known_at: "2026-01-02T00:00:01Z" }, "2026-01-02T00:00:00Z"), false);
  assert.deepEqual(independence([{ id: "a", upstream_group: "u" }, { id: "b", upstream_group: "u" }, { id: "c" }]), { independent_groups: 1, groups: ["u"], unknown_upstream: ["c"] }); assert.deepEqual(Object.keys(DOSSIER_CLASS).sort(), [...EVIDENCE_CLASSES].sort()); assert.throws(() => { deepFreeze({ a: { b: 1 } }).a.b = 2; }, TypeError);
});
// ---- gaps found by the full mutation run -------------------------------------
test("rational: equal values compare equal, and zero has no sign", async () => {
  const R = await import("../../../src/domain/replay/lib/rational.mjs"), a = R.parse("1/2"), b = R.parse("0.50"); assert.deepEqual([R.cmp(a, b), R.lt(a, b), R.eq(a, b), R.eq(a, R.parse("1/3")), R.eq(a, R.parse("3/2"))], [0, false, true, false, false]); assert.equal(R.toFixed(R.ZERO, 2, "floor"), "0.00"); assert.equal(R.toFixed(R.parse("-0.001"), 2, "halfUp"), "0.00");
});
test("instant: only UTC with a Z, never a date object or an offset", async () => {
  const { instant } = await import("../../../src/domain/replay/lib/evidence.mjs"); for (const bad of ["2026-01-01T00:00:00", "2026-01-01T00:00:00+00:00", "2026-01-01", new Date(0), 0, null]) assert.throws(() => instant(bad), /invalid_instant/, String(bad)); assert.equal(instant("2026-01-01T00:00:00Z"), instant("2026-01-01T00:00:00.000Z"));
});
test("shrinking removes blocks as well as single items, and forAll runs as often as asked", async () => {
  const { shrinkList, forAll: all } = await import("../../../src/domain/replay/lib/prng.mjs"); assert.deepEqual(shrinkList([1], () => true), []); assert.deepEqual(shrinkList([1, 2, 3, 4], (x) => x.length % 2 === 0), [], "no single item can go"); let runs = 0; all({ seed: 1, runs: 7, gen: () => 1, prop: () => { runs++; return true; } }); assert.equal(runs, 7);
});
