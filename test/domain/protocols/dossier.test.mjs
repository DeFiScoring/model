import test from "node:test";
import assert from "node:assert/strict";
import { asOf, compareViews, dependencies, incidents, sharedUpstreams } from "../../../src/domain/protocols/asof.mjs";
import { checkDossier, dossierDigest } from "../../../src/domain/protocols/dossier.mjs";
import { createRegistry } from "../../../src/domain/protocols/registry.mjs";
import { syntheticAaveV3Core } from "../../../src/domain/protocols/synthetic.mjs";
import { createImpactMap } from "../../../src/knowledge/release/impact.mjs";

const KEY = { protocol_id: "aave-v3", network: "eip155:1", market: "core" };
const day = (n) => `2026-01-${String(n).padStart(2, "0")}T00:00:00Z`;
const d = syntheticAaveV3Core, view = (block, n, o) => asOf(d(), { block, known_at: day(n) }, o);
const ids = (v) => v.claims.map((c) => c.id), implOf = (v) => v.edges.filter((e) => e.from === "pool" && e.predicate === "implemented_by").map((e) => e.to);
const edit = (fn) => { const x = d(); fn(x, Object.fromEntries(x.claims.map((c) => [c.id.slice(6), c]))); return x; };

test("every edge shows its evidence, source versions and dates", () => {
  const v = view(300, 20);
  assert.ok(v.edges.length > 15);
  for (const e of v.edges) { assert.ok(e.sources.length && e.independent_groups.length && e.evidence_class && e.confidence); for (const s of e.sources) assert.ok(s.revision && /^[0-9a-f]{64}$/.test(s.digest)); }
  assert.ok(v.claims.every((c) => c.review_expires_at && c.known_at && c.effective));
});
test("an as-of query never shows or mentions a later governance change", () => {
  const before = view(150, 8);
  assert.deepEqual(implOf(before), ["pool-impl-1"]); assert.ok(!/impl-2|upgrade|src-gov|src-chain-b|impl-1-ended/.test(JSON.stringify(before)));
  const announced = view(150, 13);
  assert.deepEqual(implOf(announced), ["pool-impl-1"]); assert.deepEqual(announced.scheduled, [{ claim_id: "claim.upgrade-proposal", from_block: 200 }]); assert.ok(!announced.edges.some((e) => e.to === "pool-impl-2"));
});
test("one upgraded proxy has the right implementation on both sides of the block", () => {
  assert.deepEqual(implOf(view(199, 20)), ["pool-impl-1"]); assert.deepEqual(implOf(view(200, 20)), ["pool-impl-2"]); assert.deepEqual(view(200, 20).conflicts, []);
  const r = createRegistry([d()]), at = (block) => r.deployment(KEY, "pool", { block, known_at: day(20) }).implementation;
  assert.equal(at(199).source_revision, "synthetic-3.0"); assert.equal(at(200).source_revision, "synthetic-3.1"); assert.deepEqual(at(199).effective, { from_block: 100, to_block: 200 });
  const { added, removed } = compareViews(view(199, 20), view(200, 20)); assert.ok(added.includes("claim.impl-2") && removed.includes("claim.impl-1-ended"));
});
test("two pools with one name stay two pools", () => {
  const r = createRegistry([d()]); assert.deepEqual(r.findByLabel("pool").map((x) => x.entity_id), ["pool", "pool-etherfi"]);
  const at = { block: 300, known_at: day(20) }; assert.equal(r.deployment(KEY, "pool", at).implementation.id, "pool-impl-2"); assert.equal(r.deployment(KEY, "pool-etherfi", at).implementation.id, "pool-impl-1");
});
test("a mirrored source adds no independence, and dependent price feeds are shown", () => {
  const v = view(300, 20), of = (id) => v.claims.find((c) => c.id === id);
  assert.equal(of("claim.threshold").sources.length, 2); assert.deepEqual(of("claim.threshold").independent_groups, ["protocol-docs"]);
  assert.deepEqual(sharedUpstreams(v, "oracle"), [{ upstream: "feed-provider", feeds: ["feed-eth", "feed-steth"] }]); assert.deepEqual(of("claim.shared-feed-risk").independent_groups, ["feed-docs"]);
});
test("a wrapped asset brings its bridge into the dependencies, with the path", () => {
  const deps = dependencies(view(300, 20), "pool"), bridge = deps.find((x) => x.entity === "bridge");
  assert.deepEqual(bridge.path, ["claim.collateral-bridged", "claim.bridged-via"]); assert.ok(deps.some((x) => x.entity === "steth") && deps.some((x) => x.entity === "feed-provider"));
  assert.ok(!deps.some((x) => ["incident", "atoken"].includes(x.entity) || x.kind === "incident"));
});
test("claims that only rest on each other are dropped as circular", () => {
  const x = edit((o, c) => { for (const [a, b] of [["a", "b"], ["b", "a"]]) o.claims.push({ ...structuredClone(c.threshold), id: `claim.${a}`, object: { name: `p-${a}`, value: 1 }, evidence_class: "expert_judgment", source_ids: [], derived_from: [`claim.${b}`] }); });
  const v = asOf(x, { block: 300, known_at: day(20) }); assert.deepEqual(v.excluded.filter((e) => e.reason === "circular").map((e) => e.claim_id), ["claim.a", "claim.b"]); assert.ok(!ids(v).includes("claim.a"));
});
test("contradictory findings are both kept and marked, and no implementation is chosen", () => {
  const x = edit((o, c) => o.claims.push({ ...structuredClone(c["impl-2"]), id: "claim.impl-2-other", object: { entity: "pool-impl-1" }, source_ids: ["src-docs"] })), at = { block: 300, known_at: day(20) }, v = asOf(x, at);
  assert.deepEqual(v.conflicts, [{ slot: "pool implemented_by", claim_ids: ["claim.impl-2", "claim.impl-2-other"] }]); assert.equal(v.edges.filter((e) => e.disputed).length, 2);
  assert.equal(createRegistry([x]).deployment(KEY, "pool", at).code, "conflicting_implementation");
});
test("unsupported deployments and missing facts abstain", () => {
  const r = createRegistry([d()]), at = { block: 300, known_at: day(20) };
  for (const k of [{ network: "eip155:8453" }, { market: "prime" }, { protocol_id: "aave-v2" }]) assert.deepEqual(r.view({ ...KEY, ...k }, at), { status: "abstained", code: "unsupported_deployment" });
  assert.equal(createRegistry([edit((o) => { o.support.status = "unsupported"; })]).view(KEY, at).code, "unsupported_deployment"); assert.equal(r.view(KEY, { block: 50, known_at: day(20) }).code, "no_evidence_at_this_time");
  assert.equal(r.deployment(KEY, "nothing", at).code, "unknown_entity"); assert.deepEqual(r.deployment(KEY, "pool", at).address, { unknown: "synthetic dossier" }); assert.deepEqual(r.deployment(KEY, "pool", at).implementation.compiler_settings_digest, { unknown: "no settings claim" });
  assert.deepEqual(new Set(r.deployment(KEY, "pool", at).dependencies.map((x) => x.kind)), new Set(["oracle", "governance", "access_control", "library"]));
});
test("a past incident does not claim a current exposure", () => {
  assert.deepEqual(incidents(view(300, 20)), [{ incident: "incident-1", subject: "oracle", claim_id: "claim.incident", current_exposure: "unknown" }]); assert.ok(!dependencies(view(300, 20), "pool").some((x) => x.entity === "incident-1"));
});
test("a withdrawn source removes its claims and what was derived from them, and nothing else", () => {
  const v = view(300, 20, { withdrawn: ["doc.src-feed"] }), all = view(300, 20);
  assert.deepEqual(ids(all).filter((x) => !ids(v).includes(x)), ["claim.feed-eth-provider", "claim.feed-steth-provider", "claim.shared-feed-risk"]);
  assert.ok(ids(view(300, 20, { withdrawn: ["src-mirror"] })).includes("claim.threshold"));
  const events = createRegistry([d()]).invalidate({ record_ids: ["doc.src-feed"], cause: "source_revoked", effective_at: day(20), known_at: day(21) });
  assert.deepEqual(events.map((e) => e.claim_id), ["claim.feed-eth-provider", "claim.feed-steth-provider", "claim.shared-feed-risk"]); assert.deepEqual(events[0].affected_dossier_ids, ["dossier.synthetic-aave-v3-core"]);
  const impact = createImpactMap(); createRegistry([d()]).register(impact); assert.deepEqual(impact.withdraw(["doc.src-feed"]).invalidate, ["dossier:dossier.synthetic-aave-v3-core"]);
});
test("claims past their review date are left out", () => {
  const v = asOf(d(), { block: 300, known_at: "2026-08-01T00:00:00Z" }); assert.equal(v.claims.length, 0); assert.ok(v.excluded.some((e) => e.reason === "review_expired"));
});
test("lending, borrowing, receipts and derivatives are separate typed claims", () => {
  const v = view(300, 20), domains = new Set(v.claims.map((c) => c.domain)); for (const x of ["lending", "borrowing", "liquid_staking"]) assert.ok(domains.has(x));
  assert.throws(() => checkDossier(edit((o, c) => { c["borrow-weth"].domain = "loans"; })), { code: "dossier_malformed" });
});
test("addresses need a source, and an unknown one needs a reason", () => {
  const set = (address, synthetic = true) => () => checkDossier(edit((o) => { o.synthetic = synthetic; o.entities[0].address = address; }));
  set({ unknown: "not looked up" })();
  for (const a of [null, {}, { unknown: "" }, "0x" + "1".repeat(40), { value: "0x" + "1".repeat(40) }, { value: "0x" + "1".repeat(40), source_id: "none" }]) assert.throws(set(a), { code: "dossier_malformed" });
  assert.throws(set({ value: "0x" + "1".repeat(40), source_id: "src-docs" }), /synthetic dossier has no real address/); assert.throws(() => checkDossier(edit((o) => { o.synthetic = false; })), /without a citation/);
});
test("provenance errors are refused", () => {
  const bad = (fn, re) => assert.throws(() => checkDossier(edit(fn)), re);
  bad((_o, c) => { c.priced.source_ids = []; }, /observation needs a source/); bad((_o, c) => { c["impl-2"].known_at = day(14); }, /known before its source/);
  bad((_o, c) => { c["shared-feed-risk"].derived_from = ["claim.impl-2"]; }, /missing or later/); bad((_o, c) => { c["impl-2"].effective.to_block = 200; }, /effective range/); bad((o) => { o.approved = true; }, /fields/); bad((o) => { o.support.status = "approved"; }, /support/);
});
test("a withdrawal claim removes the claim it replaces from the day it was known", () => {
  const x = edit((o, c) => o.claims.push({ ...structuredClone(c.emergency), id: "claim.emergency-withdrawn", known_at: day(18), replaces: "claim.emergency", withdraws: true }));
  const has = (n) => asOf(x, { block: 300, known_at: day(n) }).edges.some((e) => e.to === "emergency"); assert.equal(has(17), true); assert.equal(has(18), false);
});
test("equal dossiers have equal digests, and a view does not change its input", () => {
  const x = d(), before = dossierDigest(x); asOf(x, { block: 300, known_at: day(20) }); assert.equal(dossierDigest(x), before); assert.equal(dossierDigest(d()), before);
});
