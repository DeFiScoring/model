import test from "node:test";
import assert from "node:assert/strict";
import { canonicalJson, digest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { Q, q, fromDouble, sqrtFixed, isqrt } from "../../src/validation/kernel/rational.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";
import { wilson, flawlessN, signTest, clusterBootstrapMean } from "../../src/validation/kernel/stats.mjs";

test("canonical JSON: key order is irrelevant, unrepresentable values are refused", () => {
  assert.equal(digest({ a: 1, b: [2, { c: 3, d: 4 }] }), digest({ b: [2, { d: 4, c: 3 }], a: 1 }));
  for (const bad of [{ a: undefined }, { a: NaN }, { a: Infinity }, { a: 1n }, Array(2), { a: new Date(0) }, { a: () => 1 }]) assert.throws(() => canonicalJson(bad));
  const loop = {}; loop.self = loop;
  assert.throws(() => canonicalJson(loop));
  const shared = { x: 1 };
  assert.equal(canonicalJson([shared, shared]), '[{"x":1},{"x":1}]');
});
test("seal detects any later change", () => {
  const s = seal({ v: 1 });
  assert.ok(sealed(s));
  assert.ok(!sealed({ ...s, v: 2 }));
  assert.ok(!sealed({ ...s, extra: 1 }));
  assert.ok(!sealed({ v: 1 }));
});
test("strict UTC time refuses impossible dates", () => {
  assert.equal(utcMs("2026-02-28T00:00:00Z"), Date.UTC(2026, 1, 28));
  for (const s of ["2026-02-30T00:00:00Z", "2026-02-28", "2026-02-28T00:00:00+01:00", 5, null]) assert.equal(utcMs(s), null);
});
test("rationals are exact, and floats must be converted explicitly", () => {
  assert.ok(q("0.1").add("0.2").eq("0.3"));
  assert.ok(!fromDouble(0.1).eq("0.1"));
  assert.throws(() => q(0.1));
  assert.throws(() => q("1e3"));
  assert.throws(() => new Q(1n, 0n));
  assert.equal(q("-7/2").floor(), -4n);
  assert.equal(q("-7/2").ceil(), -3n);
  assert.equal(q("-5/2").round(), -2n);            // as Math.round
  assert.equal(q("-5/2").round("half_away"), -3n);
  assert.equal(q("-1/200").toFixed(2, "half_away"), "-0.01");
  assert.equal(q("1.005").toFixed(2), "1.01");      // the double 1.005 would give 1.00
});
test("exact square roots", () => {
  assert.equal(sqrtFixed("2", 10), "1.4142135624");
  assert.equal(sqrtFixed("0.25", 0), "1");          // exact tie rounds up
  assert.equal(sqrtFixed("0", 3), "0.000");
  for (let i = 0n; i < 2000n; i++) { const r = isqrt(i); assert.ok(r * r <= i && (r + 1n) * (r + 1n) > i); }
});
test("the generator is reproducible, unbiased at the edges and pinned", () => {
  const a = rng("s"), b = rng("s");
  assert.deepEqual(Array.from({ length: 50 }, () => a.int(0, 9)), Array.from({ length: 50 }, () => b.int(0, 9)));
  const g = rng("cover"), seen = new Set(); for (let i = 0; i < 500; i++) seen.add(g.int(3, 7));
  assert.deepEqual([...seen].sort(), [3, 4, 5, 6, 7]);
  assert.throws(() => rng("x").int(2, 1));
});
test("Wilson bounds agree with the sample sizes published in website qualification-targets.md", () => {
  for (const [t, n] of [[0.5, 4], [0.7, 9], [0.8, 16], [0.85, 22], [0.9, 35], [0.95, 73], [0.99, 381]]) assert.equal(flawlessN(t), n, `target ${t}`);
  assert.equal(flawlessN(1), null);
  assert.equal(wilson(0, 0), null);
  assert.equal(wilson(5, 4), null);
  assert.equal(wilson(1.5, 4), null);
});
test("sign test is exact", () => {
  assert.equal(signTest(0, 0), 1);
  assert.equal(signTest(5, 0), 0.0625);
  assert.equal(signTest(3, 3), 1);
  assert.equal(signTest(8, 2), 0.109375);
});
test("cluster bootstrap: refuses few families, and is wider than an i.i.d. reading of siblings", () => {
  const few = Array.from({ length: 100 }, (_, i) => ({ family: `f${i % 3}`, value: i % 2 }));
  assert.equal(clusterBootstrapMean(few, { seed: 1 }).ci, null);
  const sib = Array.from({ length: 200 }, (_, i) => ({ family: `f${i % 20}`, value: (i % 20) < 10 ? 1 : 0 }));
  const iid = sib.map((r, i) => ({ ...r, family: `u${i}` }));
  const w = (rows) => { const { ci } = clusterBootstrapMean(rows, { seed: 1 }); return ci[1] - ci[0]; };
  assert.ok(w(sib) > 2 * w(iid));
  assert.deepEqual(clusterBootstrapMean(sib, { seed: 1 }), clusterBootstrapMean(sib, { seed: 1 }));
  assert.throws(() => clusterBootstrapMean(sib, {}));
});
test("sign test and bootstrap refuse unusable input and stay finite for large samples", () => {
  assert.throws(() => signTest(-1, 5)); assert.throws(() => signTest(5, -5)); assert.throws(() => signTest(1.5, 2));
  // Normal approximation with continuity correction as an outside check.
  const p = signTest(500, 700); assert.ok(p > 5e-9 && p < 1.2e-8, String(p));
  assert.ok(signTest(400, 800) > 0 && signTest(400, 800) < 1e-28); assert.equal(signTest(600, 600), 1);
  const rows = Array.from({ length: 12 }, (_, i) => ({ family: `f${i}`, value: i }));
  for (const bad of [NaN, "1", null, Infinity]) assert.throws(() => clusterBootstrapMean([...rows, { family: "x", value: bad }], { seed: 1 }));
  for (const o of [{ reps: 0 }, { min_families: 0 }, { level: 1 }]) assert.throws(() => clusterBootstrapMean(rows, { seed: 1, ...o }));
});
