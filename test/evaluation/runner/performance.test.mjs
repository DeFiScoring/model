import test from "node:test";
import assert from "node:assert/strict";
import { budgetSensitivity, performanceReport } from "../../../evaluation/runner/performance.mjs";

test("every issue that asks for a figure has one at a fixed and a doubled size, with the result of the work", async () => {
  const r = await performanceReport({ repeats: 1, scale: 0.1 }); assert.deepEqual([...new Set(r.rows.map((x) => x.issue))], [4, 25, 26, 28, 33]);
  for (const x of r.rows) { for (const y of [x.fixed, x.doubled]) assert.ok(Number.isFinite(y.median) && y.median >= 0 && Object.values(y.result).every((v) => v !== undefined), x.measure); assert.ok(x.doubled.size >= x.fixed.size); }
  await assert.rejects(performanceReport({ repeats: 0 }));
});
test("too small a budget gives no verdict instead of a wrong one", () => {
  const [gain, none] = budgetSensitivity(); assert.equal(gain.verdicts[20], "uncertain"); assert.equal(gain.verdicts[160], "effective"); assert.equal(none.verdicts[20], "uncertain"); assert.equal(none.verdicts[160], "ineffective");
});
