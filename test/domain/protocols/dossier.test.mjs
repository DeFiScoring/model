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
  const r = createRegistry([d()]); const now = { block: 300, known_at: day(20) }; assert.deepEqual(r.findByLabel("pool", now).map((x) => x.entity_id), ["pool", "pool-etherfi"]);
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

// Cases from the independent review of this module.
const at300 = { block: 300, known_at: day(20) }, claim = (c, base, o) => ({ ...structuredClone(c[base]), ...o });
test("a hypothesis is never an implementation or an edge, and real evidence is not blocked by one", () => {
  const idea = { id: "claim.guess", evidence_class: "hypothesis", source_ids: [], derived_from: [] };
  const only = edit((o, c) => { o.claims = o.claims.filter((x) => !["claim.impl-2"].includes(x.id)); o.claims.push(claim(c, "impl-2", idea)); }), v = asOf(only, at300);
  assert.equal(createRegistry([only]).deployment(KEY, "pool", at300).code, "implementation_without_evidence"); assert.ok(!v.edges.some((e) => e.claim_id === "claim.guess")); assert.deepEqual(v.hypothetical_edges.map((e) => e.claim_id), ["claim.guess"]);
  const both = edit((o, c) => o.claims.push(claim(c, "impl-2", { ...idea, object: { entity: "pool-impl-1" } }))), r = createRegistry([both]).deployment(KEY, "pool", at300); assert.equal(r.implementation.id, "pool-impl-2"); assert.deepEqual(r.hypotheses, ["claim.guess"]);
  const judged = edit((_o, c) => { c["impl-2"].evidence_class = "expert_judgment"; }); assert.equal(createRegistry([judged]).deployment(KEY, "pool", at300).code, "implementation_not_observed");
});
test("an address is unknown before its source was captured and after that source was withdrawn", () => {
  const x = d(); x.entities.find((e) => e.id === "pool").address = { value: `0x${"1".repeat(40)}`, source_id: "src-chain-b" }; x.synthetic = false;
  const citation = { schema: "dsi.citation.v1", kind: "document", source_id: `src_${"1".repeat(32)}`, revision: "rev_1", object_digest: "1".repeat(64), text_digest: "2".repeat(64), locator: { start_char: 0, end_char: 9 } }; for (const s of x.sources) s.citation = citation; for (const e of x.entities) if ("synthetic" in e.address) e.address = { unknown: "not looked up" };
  const r = createRegistry([x]), addr = (block, n, o) => r.deployment(KEY, "pool", { block, known_at: day(n) }, o).address; assert.equal(addr(300, 20), `0x${"1".repeat(40)}`); assert.ok("unknown" in addr(150, 8)); assert.ok("unknown" in addr(150, 20, { withdrawn: ["src-chain-b"] })); assert.ok("unknown" in r.findByLabel("pool", { block: 150, known_at: day(8) })[0].address);
});
test("a conclusion ends with its premise, at an upgrade and at a review date", () => {
  const x = edit((o, c) => o.claims.push(claim(c, "impl-2", { id: "claim.audited", predicate: "parameter", object: { name: "audited", value: true }, evidence_class: "expert_judgment", source_ids: [], derived_from: ["claim.impl-2"], effective: { from_block: 100, to_block: null } }))); x.claims.find((c) => c.id === "claim.impl-2").effective.to_block = 400;
  assert.ok(ids(asOf(x, at300)).includes("claim.audited")); const after = asOf(x, { ...at300, block: 400 }); assert.ok(!ids(after).includes("claim.audited")); assert.equal(after.excluded.find((e) => e.claim_id === "claim.audited").reason, "premise_lost");
  const y = edit((_o, c) => { c["feed-eth-provider"].review_expires_at = day(19); }); assert.ok(!ids(asOf(y, at300)).includes("claim.shared-feed-risk"));
});
test("a conclusion is as independent as its weakest premise, and long chains stay fast", () => {
  const x = edit((o, c) => o.claims.push(claim(c, "threshold", { id: "claim.both", object: { name: "both", value: 1 }, evidence_class: "expert_judgment", source_ids: [], known_at: day(16), derived_from: ["claim.threshold", "claim.impl-2"] }))); assert.equal(asOf(x, at300).claims.find((c) => c.id === "claim.both").independent_groups.length, 1);
  const big = edit((o, c) => { let prev = ["claim.threshold", "claim.impl-2"]; for (let i = 0; i < 60; i++) { const two = ["a", "b"].map((s) => `claim.n${i}${s}`); for (const id of two) o.claims.push(claim(c, "threshold", { id, object: { name: id, value: 1 }, evidence_class: "expert_judgment", source_ids: [], known_at: day(16), derived_from: prev })); prev = two; } }), t = performance.now(); assert.ok(ids(asOf(big, at300)).includes("claim.n59b")); assert.ok(performance.now() - t < 2000);
});
test("two governors or token supplies conflict, equal findings do not, and another network abstains", () => {
  const x = edit((o, c) => { o.claims.push(claim(c, "impl-2", { id: "claim.impl-2-again" })); for (const v of [1, 2]) o.claims.push(claim(c, "threshold", { id: `claim.supply-${v}`, predicate: "tokenomics", domain: "tokenomics", object: { name: "max_supply", value: v } })); const g = o.claims.find((y) => y.predicate === "governed_by" && y.subject === "pool"); o.claims.push({ ...structuredClone(g), id: "claim.gov-other", object: { entity: "emergency" } }); });
  const v = asOf(x, at300); assert.deepEqual(v.conflicts.map((c) => c.slot).sort(), ["pool governed_by", "wsteth tokenomics max_supply"]); assert.deepEqual(createRegistry([x]).deployment(KEY, "pool", at300).implementation.claim_ids, ["claim.impl-2", "claim.impl-2-again"]);
  const other = edit((o) => { o.entities.find((e) => e.id === "pool").network = "eip155:8453"; }); assert.equal(createRegistry([other]).deployment(KEY, "pool", at300).code, "entity_on_other_network");
});
// Cases from the second independent review.
test("a calculation on a guess or an opinion is not evidence for an implementation", () => {
  for (const [weak, want] of [["hypothesis", "implementation_without_evidence"], ["expert_judgment", "implementation_not_observed"]]) {
    const x = edit((o, c) => { const base = c["impl-2"]; o.claims = o.claims.filter((y) => y.id !== "claim.impl-2" && !y.derived_from.includes("claim.impl-2")); o.claims.push({ ...structuredClone(base), id: "claim.weak", evidence_class: weak }, { ...structuredClone(base), id: "claim.calc", evidence_class: "deterministic_calculation", source_ids: [], derived_from: ["claim.weak"] }); });
    assert.equal(createRegistry([x]).deployment(KEY, "pool", at300).code, want); if (weak === "hypothesis") assert.ok(!asOf(x, at300).edges.some((e) => e.claim_id === "claim.calc"));
  }
});
test("a circle proves nothing, in any order, also when one of its claims has a source", () => {
  const go = (specs) => asOf(edit((o, c) => { o.claims = o.claims.filter((x) => x.id !== "claim.impl-2" && !x.derived_from.includes("claim.impl-2")); for (const [id, evidence_class, derived_from, source_ids] of specs) o.claims.push(claim(c, "threshold", { id: `claim.${id}`, object: { name: id, value: 1 }, evidence_class, known_at: day(16), derived_from: derived_from.map((x) => `claim.${x}`), source_ids })); }), at300);
  const calc = ["calc", "deterministic_calculation", ["hyp"], ["src-docs"]], hyp = ["hyp", "hypothesis", ["calc"], []], p = ["p", "expert_judgment", ["q"], []], q = ["q", "expert_judgment", ["p"], []];
  for (const set of [[calc, hyp], [hyp, calc], [["calc", "deterministic_calculation", ["p"], ["src-docs"]], p, q]]) { const v = go(set); assert.ok(!ids(v).some((x) => /calc|hyp|claim\.[pq]$/.test(x))); assert.equal(v.excluded.filter((e) => /calc|hyp|claim\.[pq]$/.test(e.claim_id)).length, set.length); }
});
test("the lookup abstains when a dropped circular claim names an implementation", () => {
  const x = edit((o, c) => { o.claims.push(claim(c, "impl-2", { id: "claim.other", object: { entity: "pool-impl-1" } }), claim(c, "threshold", { id: "claim.note", evidence_class: "expert_judgment", source_ids: [], known_at: c["impl-2"].known_at, derived_from: ["claim.impl-2"] })); c["impl-2"].derived_from = ["claim.note"]; });
  const r = createRegistry([x]).deployment(KEY, "pool", at300); assert.equal(r.code, "implementation_in_circle"); assert.deepEqual(r.claim_ids, ["claim.impl-2"]);
});
test("two sources with the same bytes are one origin, also after one was withdrawn", () => {
  const d = structuredClone(syntheticAaveV3Core()), at = { block: 300, known_at: "2026-01-20T00:00:00Z" }, c = asOf(d, at).claims.find((x) => x.source_ids.length === 1 && !x.derived_from.length), s = d.sources.find((x) => x.id === c.source_ids[0]);
  const add = (id, bytes) => { d.sources.push({ ...s, id, upstream_group: `mirror-${id}`, digest: bytes, record_id: `doc.${id}` }); d.claims.find((x) => x.id === c.id).source_ids.push(id); }, groups = (o) => asOf(d, at, o).claims.find((x) => x.id === c.id).independent_groups;
  add("copy-a", s.digest); assert.equal(groups().length, 1); assert.equal(groups({ withdrawn: [s.id] }).length, 1); add("copy-b", "e".repeat(64)); assert.equal(groups().length, 2, "other bytes from another group");
});
