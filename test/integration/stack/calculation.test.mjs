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

test("a score, a grade or a rating is refused as a metric, and a result has no room for another field", () => {
  for (const k of ["score", "credit_grade", "rating", "pd", "creditScore", "PDEstimate", "riskScore2", "probabilityOfDefault"]) assert.deepEqual(manifestProblems(manifest({ metrics: { [k]: { unit: "x" } } })), [`verdict_not_allowed:${k}`]);
  assert.deepEqual(manifestProblems(manifest({ metrics: { upgrade_cost: { unit: "USD" }, underscored: { unit: "ratio" } } })), []);
  for (const extra of [{ detail: { grade: "A" } }, { riskScore: "900" }, { note: "grade A" }]) assert.deepEqual(go({ run: (i) => ({ ...run(i), ...extra }) }).blocked, ["result_invalid:a:result_shape", "result_invalid:b:result_shape"]);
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

test("a calculation that throws is recorded by its case and without its message", () => {
  const boom = (i) => { if (i.y === "0") throw new Error("canary-7f3a"); return run(i); };
  const r = go({ run: boom });
  assert.deepEqual([r.status, r.blocked], ["blocked", ["run_failed:b"]]);
  assert.ok(!JSON.stringify(r).includes("canary"));
  assert.deepEqual(go({ reference: boom }).blocked, ["reference_failed:b"]);
});

test("a manifest without unit, evidence or evidence class is refused", () => {
  assert.deepEqual(manifestProblems(manifest({ metrics: { ratio: {} }, evidence: [], evidence_class: "proven" })), ["evidence_class", "evidence_not_pinned", "unit_undeclared:ratio"]);
  assert.deepEqual(manifestProblems(manifest({ evidence: [["1".repeat(64)]], inputs_digest: ["1".repeat(64)] })), ["evidence_not_pinned", "inputs_not_pinned"]);
  for (const c of ["statistical_estimate", "simulation"]) assert.deepEqual(manifestProblems(manifest({ evidence_class: c })), ["evidence_class"]);
  assert.deepEqual(manifestProblems({ ...manifest(), score: 1 }), ["manifest_shape"]);
});
