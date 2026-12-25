// One test per rule that a mutation run or the review found untested.
import test from "node:test";
import assert from "node:assert/strict";
import { alertReadings } from "../../../src/domain/anomalies/adapters.mjs";
import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { iso, time } from "../../../src/domain/anomalies/observation.mjs";
import { center, median, mode, spread } from "../../../src/domain/anomalies/robust.mjs";
import { LIMITS } from "../../../src/domain/anomalies/state.mjs";
import { PROVIDERS, TICK } from "../../../src/domain/anomalies/synthetic.mjs";
import { atTick, custom, dev, kinds, live, of, run, SUBJECT } from "./support.mjs";

const P = (...n) => Object.fromEntries(n.map((x) => [x, PROVIDERS[x]])), scale = (v, f) => (Number(v) * f).toFixed(8), plus = (t, ms) => iso(time(t) + ms), on = (x) => x.si === 0;
const has = (r, k) => assert.ok(kinds(r).includes(k), `${k} not in ${[...new Set(kinds(r))]}`), never = (r, k) => assert.ok(!kinds(r).some((y) => y.startsWith(k)), `${k} in ${[...new Set(kinds(r))]}`);
const without = (x, f) => ({ ...x, records: x.records.filter((r) => !f(r)) }), map = (x, f) => ({ ...x, records: x.records.map(f) });
const wrong = (names, f, extra = {}) => custom({ ...extra, reading: (o, x) => (names.includes(x.provider) && on(x) && x.i >= 20 && x.i < 35 ? { ...o, value: scale(o.value, f) } : o) });

test("a halt and a finality stall each need two independent node sources", () => {
  for (const family of ["chain_halt", "finality_stall"]) {
    never(run(without(dev(family), (r) => r.source === "node.y")), "chain_incident");
    never(run(map(dev(family), (r) => (r.source === "node.y" ? { ...r, upstream: "up.nodes-x" } : r))), "chain_incident");
  }
});
test("one node that still advances disproves a halt", () => {
  const quiet = dev("quiet"), moving = new Map(quiet.records.filter((r) => r.source === "node.y").map((r) => [r.id, r]));
  const x = dev("chain_halt"), extra = { ...moving.values().next().value };
  const r = run({ ...x, records: [...x.records, ...x.records.filter((q) => q.event === "head" && q.source === "node.y").map((q) => { const m = moving.get(q.id); return { ...m, id: `${m.id}.z`, source: "node.z", upstream: "up.nodes-z" }; })] });
  assert.ok(extra); never(r, "chain_incident/chain_halt");
});

test("a majority of groups is needed, and a tie is a conflict", () => {
  const four = { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.e": "up.four" };
  const tie = run(wrong(["feed.c", "feed.e"], 1.03, { providers: four })); has(tie, "unknown/conflicting_sources"); never(tie, "provider");
  has(run(wrong(["feed.e"], 1.03, { providers: four })), "provider_incident/diverging");
});
test("mirrors that differ from each other are not a conflict between sources", () => never(run(wrong(["feed.d"], 1.03, { providers: P("feed.a", "feed.d") })), "unknown/conflicting"));
test("several faults with an unknown lineage name no culprit", () => {
  const x = custom({ reading: (o, x) => { const y = x.provider === "feed.c" ? { ...o, upstream: null } : o; return ["feed.b", "feed.c"].includes(x.provider) && on(x) && x.i >= 20 ? { ...y, unit: "unit.other" } : y; } });
  has(run(x), "unknown/lineage_unknown"); never(run(x), "provider");
});

test("two answers for one revision are a fault, and the first one stays in use", () => {
  const x = custom({ reading: (o, x) => (x.provider === "feed.c" && on(x) && x.i === 20 ? [o, { ...o, id: `${o.id}.b`, value: scale(o.value, 1.5), collected_at: plus(o.collected_at, 1000), first_known_at: plus(o.first_known_at, 1000) }] : o) }), r = run(x);
  assert.equal(of(r, 21).cause, "conflicting_revision"); assert.deepEqual(of(r, 21).evidence.slice(0, 2).map((e) => e.role), ["first_answer", "second_answer"]);
  assert.equal(of(r, 30).cause, "conflicting_revision"); assert.equal(of(r, 32).cause, null);
});
test("a reading whose time disagrees with its own block is a clock error", () => {
  has(run(custom({ reading: (o, x) => (x.provider === "feed.c" && x.i >= 20 && x.i < 30 ? { ...o, block: x.blockAt(x.t - 120_000) } : o) })), "provider_incident/timestamp_error");
});
test("a correction of a reading older than the stored history is reported", () => {
  const x = custom({}, { calibration: 200 }), o = x.records.find((r) => r.provider === "feed.a" && r.subject === "market.one"), t = atTick(20);
  const r = run({ ...x, records: [...x.records, { ...o, id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: "reason.x", collected_at: t, first_known_at: plus(t, 1) }] });
  assert.equal(of(r, 21).cause, "historical_correction"); assert.ok(of(r, 21).evidence.some((e) => e.role === "correction_older_than_history")); assert.equal(of(r, 32).cause, null);
});
test("the highest revision counts, also when a lower one arrives after it", () => {
  const rev = (o, n, f, late) => ({ ...o, id: `${o.id}.r${n}`, revision: n, correction_of: o.id, correction_reason: "reason.x", value: scale(o.value, f), collected_at: plus(o.collected_at, late), first_known_at: plus(o.first_known_at, late) });
  const r = run(custom({ providers: P("feed.a"), reading: (o, x) => (on(x) && x.i === 20 ? [o, rev(o, 2, 1.0003, 10_000), rev(o, 1, 1.0001, 20_000)] : o) }));
  assert.ok(of(r, 21).last_valid.id.endsWith(".r2"));
});
test("a restatement does not use repeats that came after the decision", () => {
  const x = custom({ reading: (o, x) => (x.provider === "feed.b" && on(x) && x.i === 20 ? [o, ...[1, 2, 3, 4].map((k) => ({ ...o, id: `${o.id}.again${k}`, collected_at: plus(o.collected_at, k * 70_000), first_known_at: plus(o.first_known_at, k * 70_000) }))] : o) });
  const o = x.records.find((r) => r.provider === "feed.a" && r.subject === "market.one" && r.effective_at === atTick(19)), t = atTick(30);
  const r = run({ ...x, records: [...x.records, { ...o, id: "obs.fix", revision: 1, correction_of: o.id, correction_reason: "reason.x", value: scale(o.value, 1.0000001), collected_at: t, first_known_at: plus(t, 1) }] });
  assert.ok(kinds(r).includes("provider_incident/duplicate_delivery")); assert.ok(r.restatements.length); assert.deepEqual(r.restatements.filter((e) => e.outcome === "changed"), []);
});

test("providers and chain sources are capped, and the cap is reported", () => {
  const x = dev("quiet"), rows = live(x), o = rows.find((r) => r.type === "observation"), many = Array.from({ length: 40 }, (_, i) => ({ ...o, id: `flood.${i}`, provider: `feed.f${i}` }));
  assert.equal(run({ ...x, records: [...x.records, ...many] }).engine.stats().refused.too_many_providers, 40 - (LIMITS.providers - 4));
  const h = x.records.find((r) => r.event === "head"), nodes = Array.from({ length: 20 }, (_, i) => ({ ...h, id: `node.${i}`, source: `node.f${i}` })), l = rows.find((r) => r.event === "head");
  assert.equal(run({ ...x, records: [...x.records, ...nodes, ...nodes.map((n) => ({ ...l, id: `${n.id}.b`, source: n.source }))] }).engine.stats().refused.too_many_sources > 0, true);
});

test("calibration: conflicting lineage is unknown, impossible times are left out, the newest revision counts", () => {
  const x = custom({}), at = { ...x.calibration, config: configure() }, base = calibrate(x.records, at), first = x.records.findIndex((r) => r.provider === "feed.b"), key = "net.synthetic|provider:feed.b";
  assert.equal(base.upstreams[key], PROVIDERS["feed.b"]); assert.equal(calibrate(x.records.map((r, i) => (i === first ? { ...r, upstream: "up.nine" } : r)), at).upstreams[key], null);
  const o = x.records.find((r) => r.provider === "feed.b" && r.subject === "market.one" && r.effective_at === atTick(-30)), n = (c) => c.subjects[SUBJECT].providers["feed.b"].readings;
  assert.equal(n(calibrate([...x.records, { ...o, id: "obs.future", effective_at: atTick(500) }], at)), n(base));
  const fix = { ...o, id: "obs.fix", revision: 1, correction_of: o.id, correction_reason: "reason.x", unit: "unit.other" }; assert.equal(calibrate([...x.records, fix], at).subjects[SUBJECT].unit, null);
});
test("an abstention is a gap for alerts, never a zero", () => {
  const rows = alertReadings(run(dev("dark")).events, { subject: SUBJECT, category: "provider_incident" }), gaps = rows.filter((r) => r.status === "unavailable");
  assert.ok(gaps.length > 5); assert.ok(gaps.every((r) => r.value === null)); assert.ok(rows.some((r) => r.value === "0"));
  assert.throws(() => alertReadings([], { subject: SUBJECT, category: "unknown" }), (e) => e.code === "category_cannot_alert");
});
test("estimators on small inputs", () => {
  assert.equal(median([]), null); assert.equal(median([3, 1, 2]), 2); assert.equal(median([4n, 1n, 2n, 3n]), 2n); assert.equal(median([1, 2, 3, 6]), 2.5);
  assert.equal(center([1n, 2n, 9n], "mad"), 2n); assert.equal(center([1n, 2n, 9n], "std"), 4n); assert.equal(center([10n, 20n], "ewma"), 13n);
  assert.equal(spread([], "mad"), 0); assert.equal(spread([-1, 1, 100], "mad"), 1.4826); assert.equal(spread([3, 4], "std"), Math.sqrt(12.5)); assert.ok(Math.abs(spread([1, 2, 3, 4], "iqr") - 0.7413 * 2) < 1e-12);
  assert.equal(mode([3, 1, 3, 1]), 1); assert.equal(mode([2, 5, 5]), 5); assert.equal(mode([]), null); assert.equal(TICK, 60_000);
});
