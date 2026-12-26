import test from "node:test";
import assert from "node:assert/strict";
import { measure } from "./measure.mjs";

test("the measurement does its work at both sizes: a revoked record is gone and a replay leaves the answer out", () => {
  const m = measure({ size: 0.02, runs: 1 }), same = measure({ size: 0.02, runs: 1 });
  for (const part of ["intake", "release", "graph", "memory", "research"]) { assert.equal(m[part].length, 2, part); const [a, b] = m[part].map((x) => x.files ?? x.records ?? x.relations ?? x.entries ?? x.sources); assert.ok(b > a, part); for (const k of ["input", "output"]) assert.deepEqual(m[part].map((x) => x[k]), same[part].map((x) => x[k]), `${part} ${k}`); }
  assert.deepEqual(m.release.map((x) => x.still_served), [0, 0]); assert.deepEqual(m.memory.map((x) => x.left_out), [1, 1]); assert.ok(m.intake.every((x) => x.expanded_mb > x.stored_mb || x.expanded_mb_per_s > 0));
});
