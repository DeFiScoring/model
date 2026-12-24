import test from "node:test";
import assert from "node:assert/strict";
import { CALCULATION_SCHEMA, inputsDigest, manifestProblems, replayCalculation } from "./calculation.mjs";

const INPUTS = { a: { x: "1", y: "3" }, b: { x: "1", y: "0" } };
const manifest = (over = {}, inputs = INPUTS) => ({ schema: CALCULATION_SCHEMA, id: "ratio", method: "division/1", evidence_class: "deterministic_calculation", as_of: "2026-01-01T00:00:00Z", evidence: ["1".repeat(64)], inputs_digest: inputsDigest(inputs), metrics: { ratio: { unit: "ratio" } }, assumptions: ["Synthetic input."], ...over });
const run = ({ x, y }) => (y === "0" ? { state: "abstained", reason: "zero_denominator" } : { state: "calculated", values: { ratio: `${x}/${y}` } });
const reference = ({ x, y }) => (Number(y) === 0 ? { state: "abstained", reason: "zero_denominator" } : { state: "calculated", values: { ratio: `${2n * BigInt(x)}/${2n * BigInt(y)}` } });
const go = (over = {}, m = {}) => replayCalculation(manifest(m), INPUTS, { run, reference, ...over });

test("a calculation without a score is reproduced, and an abstention counts as a result", () => {
  const r = go();
  assert.deepEqual([r.status, r.cases, r.abstained, r.claims], ["reproduced", 2, 1, { score: "none", qualification: "none" }]);
  assert.equal(go().digest, r.digest);
});

test("a score, a grade or a rating is refused in the manifest and at any depth of a result", () => {
  for (const k of ["score", "credit_grade", "rating", "pd"]) assert.deepEqual(manifestProblems(manifest({ metrics: { [k]: { unit: "x" } } })), [`verdict_not_allowed:${k}`]);
  const sneaky = (i) => ({ ...run(i), detail: { nested: [{ grade: "A" }] } });
  assert.ok(go({ run: sneaky }).blocked.includes("result_invalid:a:verdict_not_allowed:grade"));
});

test("wrong values, invented values and changed input block the report", () => {
  const values = (v) => () => ({ state: "calculated", values: { ratio: v } });
  assert.deepEqual(go({ run: values("0.3333333333333333") }).blocked, ["mismatch:a:ratio", "mismatch:b:state"]);
  assert.ok(go({ run: values(1 / 3) }).blocked.includes("result_invalid:a:value_not_exact"));
  assert.ok(go({ run: () => ({ state: "calculated", values: {} }) }).blocked.includes("result_invalid:a:metrics_differ_from_manifest"));
  assert.ok(go({ run: () => ({ state: "abstained" }) }).blocked.includes("result_invalid:a:abstention_without_reason"));
  let n = 0;
  assert.ok(go({ run: values(null) && (() => ({ state: "calculated", values: { ratio: String(++n) } })) }).blocked.includes("not_deterministic:a"));
  assert.deepEqual(go({ reference: run }).blocked, ["reference_not_separate"]);
  assert.deepEqual(replayCalculation(manifest(), { a: INPUTS.a }, { run, reference }).blocked, ["inputs_changed"]);
});

test("a manifest without unit, evidence or evidence class is refused", () => {
  assert.deepEqual(manifestProblems(manifest({ metrics: { ratio: {} }, evidence: [], evidence_class: "proven" })), ["evidence_class", "evidence_not_pinned", "unit_undeclared:ratio"]);
  assert.deepEqual(manifestProblems({ ...manifest(), score: 1 }), ["manifest_shape"]);
});
