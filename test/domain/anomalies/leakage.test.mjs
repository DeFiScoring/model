import test from "node:test";
import assert from "node:assert/strict";
import { FAMILIES } from "../../../src/domain/anomalies/synthetic.mjs";
import { iso, time } from "../../../src/domain/anomalies/observation.mjs";
import { atTick, dev, run } from "./support.mjs";

test("no future information: cutting the tape at T leaves every verdict up to T unchanged", () => {
  for (const family of Object.keys(FAMILIES)) {
    const x = dev(family), full = run(x).events;
    for (const cut of [25, 33, 41, 60]) {
      const T = time(atTick(cut)), known = x.records.filter((r) => time(r.first_known_at) <= T);
      const part = run({ ...x, records: known }, { until: iso(T) }).events;
      assert.deepEqual(part, full.filter((e) => time(e.known_by) <= T), `${family} at ${cut}`);
    }
  }
});
