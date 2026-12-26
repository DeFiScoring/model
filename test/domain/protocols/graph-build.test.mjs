import test from "node:test";
import assert from "node:assert/strict";
import { buildGraph, mustBuildGraph } from "../../../src/domain/protocols/graph-build.mjs";
import { checkGraph } from "../../../src/domain/protocols/graph.mjs";
import { syntheticGraph } from "../../../src/domain/protocols/graph-synthetic.mjs";
import { asOfGraph, dependenciesOf, invalidated, sharedDependencies, supportFor, timelineOf } from "../../../src/domain/protocols/graph-view.mjs";
import { documentOf } from "../../../src/retrieval/bench/corpus.mjs";

const D = (d) => `2026-01-${String(d).padStart(2, "0")}T00:00:00Z`, view = (graph, d, o) => asOfGraph(graph, { at: D(d), known_at: D(d) }, o), CLAIM = { subject: "swap-v1", predicate: "version_of", object: "swap" };
const edit = (fn) => { const x = syntheticGraph(); fn(x, (id) => x.sources.find((s) => s.id === id), (id) => x.relations.find((r) => r.id === `r-${id}`)); return checkGraph(x); };

test("copies with the same bytes are one origin, whatever group was written down for them", () => {
  const second = (bytes) => edit((x, s, r) => { r("swap-v").sources.push({ source_id: "s-method", locator: "line 1" }); r("swap-v").known_at = D(6); if (bytes) s("s-method").digest = s("s-swap").digest; });
  assert.equal(supportFor(view(second(false), 25), CLAIM).support, "corroborated"); const s = supportFor(view(second(true), 25), CLAIM); assert.deepEqual([s.support, s.sources, s.origins.length], ["single_origin", 2, 1]);
  // Two groups that share one copy anywhere are connected everywhere.
  const chained = edit((x, s, r) => { r("swap-v").sources.push({ source_id: "s-method", locator: "line 1" }); r("swap-v").known_at = D(6); x.sources.push({ ...s("s-method"), id: "s-copy", digest: s("s-swap").digest, record_id: "doc.s-copy" }); }); assert.equal(supportFor(view(chained, 25), CLAIM).support, "single_origin");
  assert.deepEqual(supportFor(view(syntheticGraph(), 25), { ...CLAIM, object: "lend" }), { status: "abstained", code: "not_stated" });
});
test("separate relations that repeat one statement do not add an origin", () => {
  const x = edit((g, _s, r) => g.relations.push({ ...r("swap-v"), id: "r-again" })), s = supportFor(view(x, 25), CLAIM); assert.deepEqual([s.relation_ids.length, s.support], [2, "single_origin"]);
});
test("a withdrawn source takes its copies along, and a record that a reader cannot see does not", () => {
  const x = edit((_g, s, r) => { s("s-mirror").digest = s("s-swap").digest; r("swap-v").sources.push({ source_id: "s-mirror", locator: "line 1" }); });
  assert.deepEqual(supportFor(view(x, 25, { withdrawn: ["s-swap"] }), CLAIM), { status: "abstained", code: "not_stated" }); assert.equal(supportFor(view(x, 25, { hidden: ["doc.s-swap"] }), CLAIM).sources, 1);
  assert.ok(invalidated(x, { withdrawn: ["doc.s-swap"], cause: "notice.1", at: D(25) }).some((r) => r.relation_id === "r-swap-v"));
});
test("contract versions and governance decisions have a history that knows nothing from later", () => {
  const steps = (d, o) => timelineOf(syntheticGraph(), { subject: "pool-one", predicate: "implemented_by", known_at: D(d) }, o); assert.deepEqual(steps(11).steps.map((s) => [s.object, s.state]), [["impl-one-1", "current"]]);
  assert.deepEqual(steps(13).steps.map((s) => [s.object, s.state]), [["impl-one-1", "current"], ["impl-one-2", "scheduled"]]); assert.deepEqual(steps(18).steps.map((s) => [s.object, s.state]), [["impl-one-1", "ended"], ["impl-one-2", "current"]]);
  assert.equal(steps(18, { withdrawn: ["s-chain", "s-chain-2"] }).status, "abstained"); assert.equal(steps(1).status, "abstained"); assert.throws(() => timelineOf(syntheticGraph(), { subject: "a", predicate: "x", known_at: D(1) }), { code: "unknown_predicate" });
  const v = view(syntheticGraph(), 18); assert.deepEqual(v.from.get("gov-upgrade").map((r) => r.object).sort(), ["dao", "pool-one"]); assert.ok(view(syntheticGraph(), 13).scheduled.some((r) => r.relation_id === "r-gov-what"));
});
test("shared infrastructure is what can reach every one of the entities", () => {
  const v = view(syntheticGraph(), 20), r = sharedDependencies(v, ["market-one", "market-l2"]), names = r.shared.map((x) => x.entity); assert.ok(names.includes("dao")); for (const s of r.shared) for (const x of s.reaches) assert.ok(dependenciesOf(v, x.of).dependencies.some((d) => d.entity === s.entity));
  assert.equal(sharedDependencies(v, ["market-one"]).code, "two_entities_needed"); assert.equal(sharedDependencies(v, ["market-one", "none"]).code, "unknown_entity");
});

const p = (id, text, o = {}) => ({ ...documentOf({ id, title: id, topic: "protocol-architecture", text, valid_from: D(2) }), source_state: "verified", ...o }), root = `src_${"1".repeat(32)}`;
const entity = (id, kind, label, o = {}) => ({ id, kind, label, aliases: [], network: null, version: null, address: null, ...o }), entities = [entity("alpha", "protocol", "Alpha"), entity("alpha-v1", "protocol_version", "Alpha V1", { version: "1" })];
const passages = [p("doc.one", "Alpha V1 is the first version of Alpha."), p("doc.two", "The registry lists Alpha V1 as a version of Alpha.")];
const says = (o = {}) => ({ id: "r-one", subject: "alpha-v1", predicate: "version_of", object: "alpha", evidence_status: "documented", support: [{ record_id: "doc.one", quote: "first version of Alpha" }], effective: { from: D(1), to: null }, known_at: D(3), review_expires_at: "2026-09-01T00:00:00Z", ...o });
const build = (o = {}) => buildGraph({ graph_id: "graph.alpha", passages, entities, assertions: [says()], ...o }), why = (o) => { const r = build(o); assert.equal(r.graph, null); return r.problems.map((x) => x.reason); };

test("a graph from released records takes source, citation and place from the record", () => {
  const { graph, problems } = build(); assert.deepEqual(problems, []); assert.deepEqual(graph.relations[0].sources, [{ source_id: "doc.one", locator: "characters 16 to 38" }]); assert.deepEqual([graph.sources.length, graph.sources[0].citation, graph.sources[0].record_id], [1, passages[0].citation, "doc.one"]);
  const two = [{ record_id: "doc.one", quote: "first version of Alpha" }, { record_id: "doc.two", quote: "lists Alpha V1 as a version" }], support = (ps) => supportFor(view(build({ passages: ps, assertions: [says({ support: two })] }).graph, 5), { subject: "alpha-v1", predicate: "version_of", object: "alpha" }).support;
  assert.equal(support(passages), "corroborated"); assert.equal(support(passages.map((x) => ({ ...x, lineage: [x.citation.source_id, root] }))), "single_origin");
});
test("a relation without its words, with a dead source or with a false observation makes no graph", () => {
  const with_ = (record_id, quote) => ({ assertions: [says({ support: [{ record_id, quote }] })] }); assert.deepEqual(why(with_("doc.none", "first version of Alpha")), ["record_not_released"]); assert.deepEqual(why(with_("doc.one", "second version of Alpha")), ["quote_not_in_record"]); assert.deepEqual(why(with_("doc.one", "Alpha")), ["quote_too_short"]);
  assert.deepEqual(why({ passages: [{ ...passages[0], source_state: "superseded" }] }), ["source_state_not_usable"]); assert.deepEqual(why({ passages: [{ ...passages[0], source_state: "proposed" }], assertions: [says({ evidence_status: "observed" })] }), ["observation_not_verified"]);
  assert.deepEqual(why({ assertions: [{ ...says(), note: "x" }] }), ["assertion_malformed"]); assert.match(why({ assertions: [says({ support: [] })] })[0], /graph_malformed/); assert.throws(() => mustBuildGraph({ graph_id: "graph.a", passages: [], entities, assertions: [says()] }), { code: "graph_not_supported" });
});
test("an address has to be in its record, and an earlier relation cannot be changed or dropped", () => {
  const real = `0x${"ab".repeat(20)}`, at = (text) => ({ passages: [p("doc.one", `${text} first version of Alpha`)], entities: [...entities, entity("c", "contract", "C", { network: "eip155:1", address: { value: real, source_id: "doc.one" } })] }); assert.ok(build(at(real.toUpperCase().replace("0X", "0x"))).graph); assert.deepEqual(why(at("No address.")), ["address_not_in_record"]);
  const previous = build().graph; assert.ok(build({ previous }).graph); assert.deepEqual(why({ previous, assertions: [says({ review_expires_at: "2026-10-01T00:00:00Z" })] }), ["history_rewritten"]); assert.deepEqual(build({ previous, assertions: [], entities: [] }).graph.relations, previous.relations, "what was said stays");
  assert.ok(build({ previous, assertions: [says(), says({ id: "r-two", replaces: "r-one", known_at: D(4) })] }).graph);
});
test("a withdrawn copy still connects its groups", () => {
  const x = edit((g_, s, r) => { r("swap-v").sources.push({ source_id: "s-method", locator: "line 1" }); r("swap-v").known_at = D(6); for (const [id, group] of [["s-link-a", s("s-swap").upstream_group], ["s-link-b", s("s-method").upstream_group]]) g_.sources.push({ ...s("s-method"), id, upstream_group: group, digest: "e".repeat(64), record_id: `doc.${id}` }); });
  for (const o of [{}, { withdrawn: ["s-link-a"] }, { hidden: ["doc.s-link-a"] }]) assert.equal(supportFor(view(x, 25, o), CLAIM).support, "single_origin", JSON.stringify(o));
  assert.equal(sharedDependencies(view(syntheticGraph(), 20), ["market-one", "market-one"]).code, "two_entities_needed");
});
test("a replaced record, one whose review ends earlier and a longer number are no evidence", () => {
  assert.deepEqual(why({ passages: [passages[0], { ...passages[1], supersedes: ["doc.one"] }] }), ["source_state_not_usable"]); assert.deepEqual(why({ passages: [{ ...passages[0], review_expires_at: D(10) }] }), ["review_outlasts_its_sources"]);
  const real = `0x${"ab".repeat(20)}`, c = (text, o = {}) => ({ passages: [p("doc.one", `${text} first version of Alpha`, o)], entities: [...entities, entity("c", "contract", "C", { network: "eip155:1", address: { value: real, source_id: "doc.one" } })] });
  assert.deepEqual(why(c(`Transaction ${real}${"cd".repeat(12)}.`)), ["address_not_in_record"]); assert.deepEqual(why({ ...c(`At ${real}.`, { source_state: "rejected" }), assertions: [] }), ["source_state_not_usable"]);
});
test("a graph goes on after a source was withdrawn, and its origin is not forgotten", () => {
  const shared = passages.map((x) => ({ ...x, lineage: [x.citation.source_id, root] })), previous = build({ passages: shared }).graph, next = build({ previous, passages: [{ ...passages[1] }, p("doc.three", "Another text says that Alpha V1 is a version of Alpha.", { lineage: [passages[0].citation.source_id] })], entities: [], assertions: [says({ id: "r-two", support: [{ record_id: "doc.two", quote: "lists Alpha V1 as a version" }], known_at: D(4) })] });
  assert.deepEqual(next.problems, []); assert.deepEqual(next.weakened, [{ relation_id: "r-one", source_id: "doc.one", reason: "not_released" }]); assert.deepEqual(next.graph.relations.map((r) => r.id), ["r-one", "r-two"]);
  assert.deepEqual(view(next.graph, 5, { withdrawn: ["doc.one"] }).relations.map((r) => r.id), ["r-two"]); assert.deepEqual(why({ previous, passages: [{ ...passages[0], digest: "f".repeat(64) }], assertions: [], entities: [] }), ["record_text_changed"]); assert.deepEqual(why({ assertions: [says(), says()] }), ["assertion_listed_twice"]);
});
