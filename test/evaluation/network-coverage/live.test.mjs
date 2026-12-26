import test from "node:test";
import assert from "node:assert/strict";
import { CASES, compare } from "../../../evaluation/network-coverage/live/compare.mjs";

test("each recorded gap differs from what its inputs support", () => {
  assert.equal(new Set(CASES.map((c) => c.id)).size, CASES.length);
  for (const c of CASES) assert.ok(c.site === undefined || JSON.stringify(c.site) !== JSON.stringify(c.want), c.id);
});
test("the lending readers that the product serves, against invented answers", { skip: !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website clone that has the locked commit" }, () => {
  const r = compare(process.env.DSI_WEBSITE_REPO, { runs: 300 }); assert.deepEqual(r.changed, []); assert.equal(r.morpho_boundary.unexplained, 0);
  assert.equal(r.cases.compound_complete.website.hf, 1.8); assert.equal(r.cases.compound_balance_unread.website.hf, 0.9);
  assert.ok(r.morpho_boundary.website_safe_contract_liquidatable > 0); assert.equal(compare(process.env.DSI_WEBSITE_REPO, { runs: 300 }).digest, r.digest);
});
