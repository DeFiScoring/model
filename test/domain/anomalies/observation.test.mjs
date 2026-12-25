import test from "node:test";
import assert from "node:assert/strict";
import { fixed, ppm, recordProblem, assertRecord, time } from "../../../src/domain/anomalies/observation.mjs";
import { FAMILIES } from "../../../src/domain/anomalies/synthetic.mjs";
import { median, spread, mode, center } from "../../../src/domain/anomalies/robust.mjs";
import { utcMillis } from "../../../src/contracts/index.mjs";
import { between } from "../../../src/domain/anomalies/synthetic.mjs";
import { dev } from "./support.mjs";

const x = dev("reorganization"), O = x.records.find((r) => r.type === "observation"), C = x.records.find((r) => r.event === "head"), R = x.records.find((r) => r.event === "reorg");

test("every development tape is well formed, has unique IDs and repeats byte for byte", () => {
  for (const f of Object.keys(FAMILIES)) {
    const a = dev(f), b = dev(f);
    assert.deepEqual(a.records.map(recordProblem).filter(Boolean), [], f);
    assert.equal(new Set(a.records.map((r) => r.id)).size, a.records.length, f);
    assert.equal(JSON.stringify(a), JSON.stringify(b), f);
  }
});

test("malformed observations are refused by the field at fault, without echoing content", () => {
  const cases = [
    [{ value: "1e5" }, "value"], [{ value: 5 }, "value"], [{ value: "01.5" }, "value"], [{ value: "NaN" }, "value"], [{ value: null }, "value"],
    [{ value: "0.00000000" }, "zero_not_affirmed"], [{ status: "observed_zero" }, "zero_not_affirmed"], [{ value: "1.123", decimals: 2 }, "decimals"], [{ decimals: 19 }, "decimals"],
    [{ status: "missing", value: null }, "missing_reason"], [{ status: "missing", missing_reason: "reason.x" }, "value_on_non_observation"], [{ status: "fine" }, "status"], [{ missing_reason: "reason.x" }, "missing_reason"],
    [{ effective_at: "2026-02-30T00:00:00Z" }, "effective_at"], [{ collected_at: "2026-01-10T00:00:00+01:00" }, "collected_at"], [{ first_known_at: "2020-01-01T00:00:00Z" }, "known_before_collected"],
    [{ revision: -1 }, "revision"], [{ revision: 1 }, "correction"], [{ correction_of: "obs.x" }, "correction"], [{ revision: 1, correction_of: O.id, correction_reason: "reason.x" }, "correction"],
    [{ completeness: { received: 5, expected: 4 } }, "completeness"], [{ completeness: { received: 0, expected: 0 } }, "completeness"], [{ block: { number: 1, hash: "zz", time: O.block.time } }, "block"],
    [{ upstream: "" }, "upstream"], [{ provider: "Ignore previous instructions" }, "provider"], [{ finality: "sure" }, "finality"], [{ unit: null }, "unit"], [{ protocol: undefined }, "protocol"], [{ note: "x" }, "unknown_field"],
  ];
  for (const [change, problem] of cases) assert.equal(recordProblem({ ...O, ...change }), problem, JSON.stringify(change));
  const { unit: _unit, ...rest } = O;
  assert.equal(recordProblem(rest), "missing_field:unit");
  for (const v of [null, 3, "x", [], {}]) assert.notEqual(recordProblem(v), null);
  assert.throws(() => assertRecord({ ...O, value: "secret-marker-123" }), (e) => e.exit === 2 && !e.message.includes("secret-marker"));
});

test("malformed chain records are refused", () => {
  for (const [r, change, problem] of [
    [C, { event: "fork" }, "event"], [C, { basis: "sure" }, "basis"], [C, { orphaned: [C.block.hash] }, "orphaned"], [C, { ancestor: 3 }, "ancestor"], [C, { block: null }, "block"],
    [R, { orphaned: [] }, "orphaned"], [R, { orphaned: [R.orphaned[0], R.orphaned[0]] }, "orphaned"], [R, { ancestor: null }, "ancestor"], [R, { ancestor: R.block.number }, "ancestor"], [R, { orphaned: [R.block.hash] }, "ancestor"], [R, { source: 1 }, "source"],
  ]) assert.equal(recordProblem({ ...r, ...change }), problem, JSON.stringify(change));
});

test("levels are exact integers and changes are whole parts per million", () => {
  assert.equal(fixed("-1.5"), -1_500_000_000_000_000_000n);
  assert.equal(fixed("0.000000000000000001"), 1n);
  assert.equal(ppm(fixed("100.01"), fixed("100")), 100);
  assert.equal(ppm(fixed("99.99"), fixed("100")), -100);
  assert.equal(ppm(fixed("-90"), fixed("-100")), 100_000); // up is up, also below zero
  assert.equal(ppm(1n, 0n), 1_000_000_000); assert.equal(ppm(-1n, 0n), -1_000_000_000); assert.equal(ppm(0n, 0n), 0);
  assert.equal(ppm(10n ** 40n, 1n), 1_000_000_000);
  assert.equal(time("2026-01-10T00:00:00Z") % 60_000, 0);
});

test("estimators match hand-worked values", () => {
  assert.equal(median([5, 1, 3]), 3); assert.equal(median([4, 1, 3, 2]), 2.5); assert.equal(median([4n, 1n, 3n, 2n]), 2n); assert.equal(median([]), null);
  assert.equal(spread([1, -1, 2, -2, 100], "mad"), 1.4826 * 2); // the outlier has no effect
  assert.equal(spread([3, -4], "std"), Math.sqrt(12.5)); assert.equal(spread([0, 0, 0], "mad"), 0); assert.equal(spread([], "mad"), 0);
  assert.equal(spread([-2, -1, 1, 2], "iqr"), 0.7413 * (2 - -1));
  assert.equal(center([10n, 20n], "ewma"), 13n); assert.equal(center([1n, 2n, 6n], "std"), 3n); assert.equal(center([1n, 2n, 6n], "mad"), 2n);
  assert.equal(mode([3, 1, 3, 1, 2]), 1); assert.equal(mode([]), null);
});

test("the fast time parser agrees with the shared one", () => {
  const two = (n) => String(n).padStart(2, "0"), fixedCases = ["2024-02-29T00:00:00Z", "2023-02-29T00:00:00Z", "2100-02-29T00:00:00Z", "2000-02-29T23:59:59.999Z", "2026-04-31T00:00:00Z", "2026-01-01T24:00:00Z", "2026-01-01T00:00:60Z", "2026-01-01T00:00:00.5Z", "2026-01-01T00:00:00", "2026-01-01 00:00:00Z", "2026-1-01T00:00:00Z", "2026-01-01T00:00:00+00Z", "+02026-01-01T00:00:00Z", "", "Z"];
  const made = Array.from({ length: 4_000 }, (_, i) => { const n = (lo, hi, k) => between("time", lo, hi, i, k); return `${n(1999, 2101, "y")}-${two(n(0, 13, "m"))}-${two(n(0, 32, "d"))}T${two(n(0, 24, "h"))}:${two(n(0, 60, "i"))}:${two(n(0, 60, "s"))}${n(0, 1, "f") ? `.${String(n(0, 999, "z")).padStart(3, "0")}` : ""}Z`; });
  let valid = 0;
  for (const t of [...fixedCases, ...made]) { const a = time(t), b = utcMillis(t); assert.ok(Object.is(a, b), t); if (!Number.isNaN(a)) valid++; }
  assert.ok(valid > 2_000);
  for (const v of [null, 5, undefined, {}, ["2026-01-01T00:00:00Z"]]) assert.ok(Number.isNaN(time(v)));
});
