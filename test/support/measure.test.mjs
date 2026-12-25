import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { measure, summary, withFixtures } from "./measure.mjs";

test("the summary takes the middle of odd and even counts", () => {
  assert.deepEqual(summary([9, 1, 2]), { median: 2, min: 1, max: 9 });
  assert.deepEqual(summary([4, 1, 2, 9]), { median: 3, min: 1, max: 9 });
});

test("both sizes take turns, the first run is not counted, and a wrong result stops the measurement", async () => {
  const sizes = [];
  const r = await measure({ name: "n", unit: "u", size: 5, runs: 2, sample: async (n) => { sizes.push(n); return { a: sizes.length === 1 ? 1000 : n }; } });
  assert.deepEqual(sizes, [5, 5, 10, 5, 10]);
  assert.deepEqual(r.milliseconds.a, { 5: { median: 5, min: 5, max: 5 }, 10: { median: 10, min: 10, max: 10 }, growth: 2 });
  await assert.rejects(measure({ size: 1, runs: 1, sample: async () => assert.fail("wrong result") }), /wrong result/);
  for (const size of [0, 1.5, NaN]) await assert.rejects(measure({ size, runs: 1, sample: async () => ({}) }), TypeError);
});

test("fixtures are removed when the work fails", async () => {
  const order = [];
  await assert.rejects(withFixtures((t) => { t.after(() => order.push(1)); t.after(() => order.push(2)); throw new Error("stop"); }), /stop/);
  assert.deepEqual(order, [2, 1]);
});

for (const [area, size] of [["compat", 4], ["index", 3], ["connectors/github", 3], ["orchestration", 2], ["engineering", 1]]) {
  test(`${area}: the measurement checks its result and reports both sizes`, async () => {
    const script = fileURLToPath(new URL(`../${area}/measure.mjs`, import.meta.url));
    const { stdout } = await promisify(execFile)(process.execPath, ["--no-warnings", script, String(size), "1"]);
    const r = JSON.parse(stdout);
    assert.deepEqual(r.sizes, [size, size * 2]);
    for (const m of Object.values(r.milliseconds)) assert.ok(m[size].median > 0 && m[size * 2].median > 0);
  });
}
