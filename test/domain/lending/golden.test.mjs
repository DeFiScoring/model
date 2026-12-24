import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { reconstruct } from "../../../src/domain/lending/position.mjs";

const golden = JSON.parse(readFileSync(new URL("./golden.v1.json", import.meta.url)));
const PROFILES = ["aave-v3.4", "aave-v3.5"];

for (const c of golden.cases) for (const p of PROFILES) {
  test(`${c.case_id} ${c.title} [${p}]`, () => {
    const out = reconstruct(c.snapshot, p);
    assert.equal(out.accounts.length, Object.keys(c.expect).length);
    for (const a of out.accounts) {
      const e = c.expect[a.account_id];
      assert.equal(a.health_state, e.health_state);
      assert.equal(a.debt_ratio_state, e.debt_ratio_state);
      for (const [k, v] of Object.entries(e.exact)) assert.equal(a.exact[k], v, k);
      if (e.fixed) assert.deepEqual(a.fixed, e.fixed[p]);
      if (e.fixed_state) assert.equal(a.fixed_state, e.fixed_state[p]);
      if (e.bounds) assert.deepEqual(a.bounds, e.bounds);
      if (e.unpriced) assert.deepEqual(a.unpriced.map((u) => u.leg_id), e.unpriced);
      if (e.unpriced_reasons) assert.deepEqual(a.unpriced.map((u) => u.reason), e.unpriced_reasons);
      const el = e.liquidation_eligible;
      assert.equal(a.liquidation_eligible, el !== null && typeof el === "object" ? el[p] : el);
    }
    if (c.portfolio) for (const [k, v] of Object.entries(c.portfolio)) assert.deepEqual(out.portfolio[k], v);
    assert.equal(out.portfolio.pooled_health_factor, null);
  });
}
