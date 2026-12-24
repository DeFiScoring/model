import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { RECORD, checkEvidence, render } from "../../../evaluation/network-coverage/evidence.mjs";

test("the evidence record is complete for the five core networks and matches its document", () => {
  checkEvidence(RECORD); assert.deepEqual(RECORD.core, ["ethereum", "base", "arbitrum-one", "solana", "bitcoin"]); assert.equal(RECORD.dimensions.length, 12);
  assert.equal(readFileSync(new URL("../../../docs/network-coverage/network-evidence.md", import.meta.url), "utf8"), render(RECORD));
});
test("a record that scores, activates, overstates or hides a gap is refused", () => {
  const E = (r) => r.networks.base.finality;
  for (const [code, change] of [
    ["record_cannot_activate", (r) => { r.activates_source = true; }], ["no_combined_score", (r) => { r.combined_score = 7; }], ["bad_record", (r) => { r.score = 7; }], ["bad_evidence", (r) => { E(r).score = 7; }],
    ["claim_needs_source", (r) => { E(r).sources = []; }], ["claim_needs_source", (r) => { E(r).finding = null; }], ["bad_evidence", (r) => { E(r).sources = ["invented"]; }], ["core_network_incomplete", (r) => { delete r.networks.bitcoin.lending_relevance; }],
    ["restricted_figure", (r) => { r.networks.base.defi_activity.finding = "About $1 billion."; }], ["bad_source", (r) => { r.sources["cf-net"].read = "2027-01-01"; }], ["bad_source", (r) => { r.sources["cf-net"].rights = "free"; }], ["unused_source", (r) => { r.sources.extra = r.sources["cf-net"]; }],
    ["recommendation_overstated", (r) => { r.research_order[0].confidence = "high"; }], ["recommendation_without_evidence", (r) => { r.research_order[0].order.push("bitcoin"); }], ["bad_recommendation", (r) => { r.research_order[0].rights = ""; }], ["bad_recommendation", (r) => { delete r.research_order[0].as_of; }]]) {
    const r = structuredClone(RECORD); change(r); assert.throws(() => checkEvidence(r), (e) => e.code === code, code);
  }
});
