import test from "node:test";
import assert from "node:assert/strict";
import { CASES, compare } from "../../../evaluation/network-coverage/live/compare.mjs";

test("each recorded gap differs from what its inputs support", () => {
  assert.equal(new Set(CASES.map((c) => c.id)).size, CASES.length);
  for (const c of CASES) assert.ok(c.site === undefined || JSON.stringify(c.site) !== JSON.stringify(c.want), c.id);
});
const without = !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website clone that has the locked commits", at = (revision, runs = 300) => compare(process.env.DSI_WEBSITE_REPO, { runs, revision });
test("the lending readers that the product serves, before and after the website's fix", { skip: without }, () => {
  const old = at("before"), now = at("current"); for (const r of [old, now]) { assert.deepEqual(r.changed, []); assert.equal(r.morpho_boundary.unexplained, 0); assert.equal(r.cases.compound_complete.website.hf, 1.8); assert.ok(r.morpho_boundary.website_safe_contract_liquidatable > 0); }
  assert.equal(old.cases.compound_balance_unread.website.hf, 0.9); assert.equal(now.cases.compound_balance_unread.website.hf, null); assert.equal(now.cases.compound_partial_list_is_kept.website.after_recovery, 1.8);
  assert.equal(at("current").digest, now.digest);
});
test("the alert check uses the saved value or says partial when a read fails, and keeps no list from it", { skip: without }, () => {
  const { cases: c } = at("current", 1); assert.equal(c.alert_state_nothing_answers.website.source, "snapshot"); assert.deepEqual(c.alert_state_collateral_unread.website, { hf: 1.02, source: "snapshot" });
  assert.equal(c.alert_state_healthy_chain_hides_the_unread_one.website.partial, true); assert.equal(c.alert_state_healthy_chain_hides_the_unread_one.website.fires, false, "quiet, although the saved value is below the limit"); assert.equal(c.alert_compound_unread.website.stored, null); assert.equal(c.alert_one_chain_unread.website.after_recovery, 1.008);
});
