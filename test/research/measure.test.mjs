import test from "node:test";
import assert from "node:assert/strict";
import { measure } from "./measure.mjs";

test("the measurement does its work at both sizes: a revoked record is gone and a replay leaves the answer out", () => {
  const m = measure({ size: 0.02, runs: 1 });
  for (const part of ["intake", "release", "graph", "memory", "research"]) { assert.equal(m[part].length, 2, part); const [a, b] = m[part].map((x) => x.files ?? x.records ?? x.relations ?? x.entries ?? x.sources); assert.ok(b > a, part); }
  assert.deepEqual(m.release.map((x) => x.still_served), [0, 0]); assert.deepEqual(m.memory.map((x) => x.left_out), [1, 1]); assert.ok(m.intake.every((x) => x.mb_per_s > 0));
});
