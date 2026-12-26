import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { regressions } from "../../../evaluation/runner/regression.mjs";
import { criteriaDigest } from "../../../evaluation/protocol/stages.mjs";
import { mutants, TARGETS } from "../../../evaluation/runner/mutate.mjs";

const base = JSON.parse(readFileSync(new URL("../../../evaluation/runner/regression-baseline.v1.json", import.meta.url), "utf8")), after = (f) => { const x = structuredClone(base); f(x); return regressions(base, x); };
test("the baseline holds the current criteria", () => { assert.equal(base.criteria.stages, criteriaDigest()); assert.deepEqual(base.unrun, ["local-model", "retrieval", "specialists"]); });
test("a lost pass, a new exposure and a wrong citation are regressions; a changed criterion is named", () => {
  assert.equal(regressions(base, structuredClone(base)).status, "no_regression");
  assert.deepEqual(after((x) => { x.tool_arm.passed -= 1; }).regressions, ["tool_arm:passed:76->75"]); assert.deepEqual(after((x) => { x.problems.push("exposure:evaluation_text_in_corpus"); }).regressions, ["exposure:evaluation_text_in_corpus"]); assert.equal(after((x) => { x.tool_arm.wrong_citations = 1; }).status, "regressed");
  const c = after((x) => { x.criteria.stages = "0".repeat(64); }); assert.deepEqual([c.status, c.criteria_changed], ["criteria_changed", ["stages"]]); assert.deepEqual(after((x) => { x.problems = []; }).resolved, base.problems); assert.equal(after((x) => { x.criteria.stages = "0"; x.tool_arm.passed = 0; }).status, "regressed");
  assert.equal(regressions({}, base).status, "not_comparable"); assert.equal(regressions(base, null).status, "not_comparable"); assert.deepEqual(after((x) => { x.unrun = []; }).differs, ["unrun"]);
});
test("seeded faults change code, never comments or strings, and every target has tests", () => {
  assert.deepEqual(mutants('// a < b\nif (a < b && c === "x < y") return true;').map((m) => [m.line, m.from.trim(), m.to.trim()]), [[2, "<", "<="], [2, "===", "!=="], [2, "&&", "||"], [2, "true", "false"]]);
  for (const [f, tests] of Object.entries(TARGETS)) for (const x of [f, ...tests]) assert.ok(readFileSync(new URL(`../../../${x}`, import.meta.url)).length);
});
