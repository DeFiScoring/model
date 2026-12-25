import test from "node:test";
import assert from "node:assert/strict";
import { between } from "../../../src/domain/anomalies/synthetic.mjs";
import { time } from "../../../src/domain/anomalies/observation.mjs";
import { dev, live, run } from "./support.mjs";

const HARD = ["corrected_jump", "late_correction", "reorganization", "recovery", "model_revision", "delayed_indexing", "timestamp_error"];
test("delivery order inside the waiting time does not matter, and neither do repeated deliveries", () => {
  for (const family of HARD) {
    const x = dev(family), want = run(x).engine.digest(), rows = live(x);
    for (const seed of ["o1", "o2", "o3"]) {
      const order = rows.map((r, i) => [time(r.first_known_at) + between(seed, 0, 110_000, i), r]).sort((a, b) => a[0] - b[0]).flatMap(([, r], i) => (i % 5 ? [r] : [r, r]));
      const got = run(x, { order });
      assert.deepEqual([got.engine.digest(), got.engine.stats().refused], [want, {}], `${family} ${seed}`);
    }
  }
});
