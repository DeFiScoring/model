import test from "node:test";
import assert from "node:assert/strict";
import { checkGraph, graphDigest, KINDS, PREDICATES } from "../../../src/domain/protocols/graph.mjs";
import { scaledGraph, syntheticGraph } from "../../../src/domain/protocols/graph-synthetic.mjs";
import { asOfGraph, auditScope, dependenciesOf, dependentsOf, findEntities, graphEntities, incidentHistory, invalidated, partsOf } from "../../../src/domain/protocols/graph-view.mjs";

const D = (d) => `2026-01-${String(d).padStart(2, "0")}T00:00:00Z`, g = syntheticGraph, view = (d, o, known = d, graph = g()) => asOfGraph(graph, { at: D(d), known_at: D(known) }, o);
const edit = (fn) => { const x = g(); fn(x, (id) => x.relations.find((r) => r.id === `r-${id}`), (id) => x.entities.find((e) => e.id === id)); return x; }, refused = (fn) => assert.throws(() => checkGraph(edit(fn)), { code: "graph_malformed" });
const names = (r) => (r.dependencies ?? r.dependents).map((x) => x.entity).sort(), implOf = (v) => v.relations.filter((r) => r.subject === "pool-one" && r.predicate === "implemented_by").map((r) => r.object);

test("every kind of the graph is used, and every relation shows its source, locator and evidence status", () => {
  const v = view(25); assert.deepEqual([...new Set(g().entities.map((e) => e.kind))].sort(), Object.keys(KINDS).sort()); assert.deepEqual(Object.keys(PREDICATES).filter((p) => !g().relations.some((r) => r.predicate === p)), ["wraps"]);
  for (const r of v.relations) { assert.ok(r.evidence_status && r.independent_groups.length); for (const s of r.sources) assert.ok(s.locator && s.revision && /^[0-9a-f]{64}$/.test(s.digest)); }
  assert.deepEqual(v.hypotheses.map((r) => r.id), ["r-guess"]); assert.equal(graphDigest(g()), graphDigest(g()));
});
test("effective time and first-known time are separate, and nothing from the future shows", () => {
  assert.ok(!/impl-one-2|audit-2|impl-next/.test(JSON.stringify([...view(11).entities.values(), view(11).relations, view(11).scheduled, view(11).excluded])));
  assert.deepEqual(view(13).scheduled.map((x) => [x.relation_id, x.from]), [["r-gov-what", D(15)], ["r-impl-next", D(15)]]); assert.deepEqual(implOf(view(13)), ["impl-one-1"]); assert.deepEqual(implOf(view(17)), ["impl-one-2"]);
  assert.deepEqual(implOf(view(10, {}, 17)), ["impl-one-1"], "what held on day 10, as known on day 17"); assert.ok(!view(17, {}, 11).entities.has("impl-one-2"));
});
test("an overlap of announcement and observation is a conflict until it is corrected", () => {
  const v = view(15); assert.deepEqual(v.conflicts, [{ slot: "pool-one implemented_by", relation_ids: ["r-impl-next", "r-impl-one"] }]); assert.deepEqual(auditScope(v, "pool-one"), { status: "abstained", code: "conflicting_implementation" }); assert.ok(dependenciesOf(v, "market-one").dependencies.find((d) => d.entity === "impl-one-2").disputed);
  assert.deepEqual(view(17).conflicts, []);
});
test("one name can stand for several contracts, and none is chosen", () => {
  const hits = findEntities(view(20), "lend pool"); assert.deepEqual(hits.map((h) => [h.id, h.network]), [["pool-l2", "eip155:8453"], ["pool-one", "eip155:1"]]); assert.equal(findEntities(view(20), "Lend").length, 0);
});
test("two sources with one upstream count once", () => { const v = view(20), up = v.relations.find((r) => r.id === "r-up-a"); assert.equal(up.sources.length, 2); assert.deepEqual(up.independent_groups, ["lend-docs"]); });
test("dependencies include parts, the network and the governance of the whole, and not the sibling deployment", () => {
  const v = view(20), of = names(dependenciesOf(v, "vault")); for (const x of ["market-one", "pool-one", "impl-one-2", "feed-up", "net-one", "dao", "usd", "lp"]) assert.ok(of.includes(x), x); for (const x of ["dep-l2", "market-l2", "net-l2", "bridge"]) assert.ok(!of.includes(x), x);
  assert.ok(names(dependentsOf(v, "bridge")).includes("market-l2")); assert.ok(names(dependentsOf(v, "dao")).includes("vault")); assert.deepEqual(dependenciesOf(v, "nobody"), { status: "abstained", code: "unknown_entity" });
});
test("dependents are exactly the reverse of dependencies, for every pair", () => {
  const v = view(20), ids = [...v.entities.keys()], pairs = (fn, turn) => ids.flatMap((a) => names(fn(v, a)).map((b) => (turn ? `${b} ${a}` : `${a} ${b}`))).sort(); assert.deepEqual(pairs(dependenciesOf, false), pairs(dependentsOf, true)); assert.ok(pairs(dependenciesOf).length >= 150);
});
test("an audit of the earlier code does not cover the upgraded proxy", () => {
  assert.equal(auditScope(view(10), "pool-one").coverage, "covered"); const s = auditScope(view(17), "pool-one"); assert.equal(s.coverage, "outdated"); assert.equal(s.audits[0].scope, "earlier_code"); assert.equal(auditScope(view(25), "pool-one").coverage, "covered"); assert.equal(auditScope(view(25), "pool-l2").coverage, "unknown"); assert.equal(auditScope(view(25), "lend").code, "not_a_contract");
});
test("an incident keeps its corrections and never states a current exposure", () => {
  assert.deepEqual(incidentHistory(view(25), "oracle-one").incidents, [{ incident: "incident", relation_id: "r-incident", corrections: ["fix"], current_exposure: "unknown" }]); assert.deepEqual(incidentHistory(view(20), "oracle-one").incidents[0].corrections, []);
});
test("a withdrawn source or record removes the relations that rest on it alone", () => {
  for (const withdrawn of [["s-docs"], ["doc.s-docs"]]) { const v = view(20, { withdrawn }); assert.ok(v.relations.some((r) => r.id === "r-on-one")); assert.ok(!v.relations.some((r) => r.id === "r-gov")); assert.ok(v.excluded.some((x) => x.relation_id === "r-gov" && x.reason === "source_withdrawn")); }
  const lost = invalidated(g(), { withdrawn: ["doc.s-swap"], cause: "revoked", at: D(20) }); assert.ok(lost.some((x) => x.relation_id === "r-lp-holds")); assert.deepEqual(lost[0].source_ids, ["s-swap"]);
});
test("a review that expired ends the relation", () => { const v = asOfGraph(g(), { at: "2026-08-01T00:00:00Z", known_at: "2026-08-01T00:00:00Z" }); assert.equal(v.relations.length, 0); assert.equal(v.entities.size, 0); assert.ok(v.excluded.some((x) => x.reason === "review_expired")); });
test("malformed graphs are refused", () => {
  refused((x, r) => { r("gov").sources = []; }); refused((x, r) => { r("gov").sources[0].locator = " "; }); refused((x, r) => { r("gov").sources[0].source_id = "nobody"; }); refused((x, r) => { r("gov").known_at = D(1); }); refused((x, r) => { r("gov").object = "usd"; }); refused((x, r) => { r("gov").predicate = "constructor"; });
  refused((x, r) => { r("impl-l2").object = "impl-one-1"; }); refused((x, r) => { r("fix").replaces = "r-fix"; }); refused((x, r) => { r("gov").withdraws = true; }); refused((x, r) => { r("v3-new").object = "method-1"; }); refused((x, r) => { r("gov").evidence_status = "verified"; });
  refused((x, r, e) => { e("usd").address = { value: `0x${"1".repeat(40)}`, source_id: "s-docs" }; }); refused((x, r, e) => { e("pool-one").network = null; }); refused((x, r, e) => { e("lend").network = "eip155:1"; }); refused((x, r, e) => { e("lend-v3").version = null; }); refused((x, r, e) => { e("net-l2").network = "eip155:1"; }); refused((x) => { x.synthetic = false; });
});
test("the entity port finds the longest name, reports a shared one and follows a revocation", () => {
  const gone = [], p = graphEntities(g(), { withdrawn: () => gone }); assert.deepEqual(p.match("Who governs Example Lend V3?", D(20)).entities, ["lend-v3"]); assert.deepEqual(p.match("the Lend Pool", D(20)).ambiguous, ["lend pool"]); assert.deepEqual(p.match("nothing here", D(20)), { entities: [], ambiguous: [], records: [] });
  assert.ok(p.records("swap", D(20)).includes("doc.s-swap")); assert.equal(p.records("audit-2", D(10)), null); gone.push("doc.s-swap"); assert.equal(p.records("swap", D(20)), null); assert.deepEqual(partsOf(view(20), "swap").sort(), ["dep-swap", "lp", "swap", "swap-v1"]);
});
test("copies in one graph keep their own identity", () => { const x = scaledGraph(3); checkGraph(x); assert.equal(findEntities(view(20, {}, 20, x), "Lend Pool c1").length, 2); });
test("an audit of a proxy says nothing when the code behind it is unknown, and a chain of proxies is followed", () => {
  const audited = (fn = () => {}) => edit((x, r, e) => { x.relations.push({ ...r("audit-1"), id: "r-audit-proxy", object: "pool-one" }); fn(x, r, e); }), scope = (x, o) => auditScope(view(10, o, 10, x), "pool-one"); assert.equal(scope(audited()).coverage, "covered"); assert.equal(scope(audited()).audits.find((a) => a.relation_id === "r-audit-proxy").scope, "proxy_only");
  const unknown = { status: "abstained", code: "implementation_unknown" }; assert.deepEqual(scope(audited(), { withdrawn: ["s-chain"] }), unknown); assert.deepEqual(scope(audited((x, r) => { r("impl-one").evidence_status = "unverified"; })), unknown); assert.deepEqual(scope(audited((x, r) => { r("impl-one").review_expires_at = D(9); })), unknown);
  const nested = audited((x, r) => { x.relations.push({ ...r("impl-l2"), id: "r-nested", subject: "impl-one-1", object: "impl-one-2" }); }); assert.deepEqual([scope(nested).code, scope(nested).coverage], ["impl-one-2", "unknown"]);
  const loop = audited((x, r) => { x.relations.push({ ...r("impl-l2"), id: "r-loop", subject: "impl-one-1", object: "pool-one" }); }); assert.deepEqual(scope(loop), unknown);
});
test("the entity port names nothing that only an unavailable record mentions", () => {
  const p = graphEntities(g()); assert.deepEqual(p.match("Example Swap V1", D(20), new Set(["doc.s-docs"])).entities, []); assert.deepEqual(p.match("Example Swap V1", D(20), new Set(["doc.s-swap"])).entities, ["swap-v1"]); assert.equal(p.records("swap", D(20), new Set()), null);
});
