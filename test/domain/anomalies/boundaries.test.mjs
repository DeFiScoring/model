// Exact limits. Each of these was a change that no test noticed in a mutation run.
import test from "node:test";
import assert from "node:assert/strict";
import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { iso, recordProblem, time } from "../../../src/domain/anomalies/observation.mjs";
import { contentAt, lastSlot } from "../../../src/domain/anomalies/state.mjs";
import { TICK } from "../../../src/domain/anomalies/synthetic.mjs";
import { atTick, custom, dev, kinds, live, of, run, started, SUBJECT } from "./support.mjs";

const plus = (t, ms) => iso(time(t) + ms), base = custom({}), o = live(base).find((r) => r.type === "observation"), config = configure();
const cal = (records, more = {}) => calibrate(records, { ...base.calibration, config, ...more });

test("records: malformed input, precision and completeness at their limits", () => {
  for (const r of [null, undefined, 7, "x", []]) assert.equal(recordProblem(r), "malformed");
  assert.equal(recordProblem({ ...o, decimals: 18 }), null); assert.equal(recordProblem({ ...o, decimals: 19 }), "decimals");
  const full = (received, expected) => recordProblem({ ...o, completeness: { received, expected } });
  assert.equal(full(1, 1), null); assert.equal(full(0, 1), null); assert.equal(full(0, 0), "completeness"); assert.equal(full(2, 1), "completeness");
});

test("the clock: a jump of exactly the limit is taken from one source, a longer one needs a second", () => {
  const fresh = () => started(base, { records: base.records.filter((r) => time(r.first_known_at) <= time(base.start)) }).engine, at = (ms, provider, id) => { const t = plus(base.start, ms); return { ...o, id, provider, upstream: base.records.find((r) => r.provider === provider).upstream, effective_at: t, collected_at: t, first_known_at: t }; };
  const J = config.jump_ticks * TICK, L = config.lateness_ms, late = (e, ms) => e.push(at(ms, "feed.a", `late.${ms}`)).reason ?? null;
  const one = fresh(); one.push(at(J, "feed.b", "x.1")); assert.equal(late(one, J - L), "time_already_decided"); assert.equal(late(one, J - L + 1), null);
  const far = fresh(); far.push(at(J + 1, "feed.b", "x.1")); assert.equal(late(far, 1), null, "one source alone does not move the clock");
  far.push(at(3 * J, "feed.b", "x.2")); far.push(at(2 * J, "feed.c", "x.3"));
  // The second source confirms the nearer of the two times, so the clock is at J + 1.
  assert.equal(late(far, J - L), "time_already_decided"); assert.equal(late(far, J + 1), null);
});
test("priming takes records known exactly at the start, once, and only before the first record", () => {
  const x = { ...o, id: "obs.edge", effective_at: plus(base.start, -1000), collected_at: base.start, first_known_at: base.start }, { engine } = started(base, { records: base.records.filter((r) => time(r.first_known_at) < time(base.start)) });
  assert.equal(engine.prime([x]), 1); engine.push(o); assert.throws(() => engine.prime([x]), (e) => e.code === "already_started");
  const idle = started(base).engine; idle.advance(atTick(2)); assert.throws(() => idle.prime([]), (e) => e.code === "already_started");
});

test("calibration: the window includes both ends, and thirty samples are enough", () => {
  const { from, to } = base.calibration, edge = (id, known, eff = known) => ({ ...o, id, effective_at: eff, collected_at: known, first_known_at: known });
  const n = cal([]).records; assert.equal(n, 0);
  assert.equal(cal([edge("a", from), edge("b", to), edge("c", plus(to, 1)), edge("d", plus(from, -1)), edge("e", from, plus(from, -1))]).records, 2);
  const heads = (k) => cal(Array.from({ length: k }, (_, i) => ({ ...base.records.find((r) => r.event === "head"), id: `h.${i}`, block: { number: 100 + i, hash: `0x${String(i).padStart(64, "0")}`, time: plus(from, i * 1000) }, effective_at: plus(from, i * 1000), collected_at: plus(from, i * 1000), first_known_at: plus(from, i * 1000) })));
  assert.equal(heads(31).networks[o.network].head_interval_ms, 1000); assert.equal(heads(30).networks[o.network].head_interval_ms, null);
});
test("calibration: usual index delay, constant offset and usual repeats", () => {
  const c = cal(base.records).subjects[SUBJECT].providers["feed.b"]; assert.ok(c.index_delay_ms >= config.delay_floor_ms && c.index_delay_ms < config.delay_floor_ms + 5_000, "the usual delay plus the allowance"); assert.equal(c.repeats, 0); assert.equal(c.offset_ppm, 0);
  const slow = custom({ reading: (r, x) => (x.provider === "feed.b" ? { ...r, first_known_at: plus(r.collected_at, 90_000) } : r) }), d = calibrate(slow.records, { ...slow.calibration, config }).subjects[SUBJECT].providers["feed.b"].index_delay_ms;
  assert.ok(d >= 90_000 && d < 180_000, String(d));
  const off = custom({ reading: (r, x) => (x.provider === "feed.b" ? { ...r, value: (Number(r.value) * 1.01).toFixed(8) } : r) }), p = calibrate(off.records, { ...off.calibration, config }).subjects[SUBJECT].providers["feed.b"].offset_ppm;
  assert.ok(Math.abs(p - 10_000) < 200, String(p));
  const twice = custom({ reading: (r, x) => (x.provider === "feed.b" && x.i % 5 === 0 ? [r, { ...r, id: `${r.id}.again`, collected_at: plus(r.collected_at, 1000), first_known_at: plus(r.first_known_at, 1000) }] : r) });
  assert.equal(calibrate(twice.records, { ...twice.calibration, config }).subjects[SUBJECT].providers["feed.b"].repeats, 3, "in ten minutes, ends included");
});
test("more repeats than usual are a fault, the usual number is not", () => {
  const extra = (n) => (r, x) => (x.provider === "feed.b" && x.si === 0 ? [r, ...Array.from({ length: x.i >= 20 && x.i < 32 ? n : x.i % 5 === 0 ? 1 : 0 }, (_, k) => ({ ...r, id: `${r.id}.again${k}`, collected_at: plus(r.collected_at, 1000 * (k + 1)), first_known_at: plus(r.first_known_at, 1000 * (k + 1)) }))] : r);
  assert.ok(kinds(run(custom({ reading: extra(2) }))).includes("provider_incident/duplicate_delivery")); assert.deepEqual([...new Set(kinds(run(custom({ reading: (r, x) => extra(x.i % 5 === 0 ? 1 : 0)(r, x) }))))], ["none/null"]);
});

test("a feed that stands still while the market moves is named stale, and one that is wrong is not", () => {
  const cause = (x) => new Set(run(x).verdicts.filter((v) => v.subject === SUBJECT && v.category === "provider_incident").map((v) => v.cause));
  assert.ok(cause(dev("stale_feed")).has("stale_feed")); assert.ok(!cause(dev("outlier_feed")).has("stale_feed"));
});
test("a tie between two answers for one time does not depend on the order of delivery", () => {
  const x = custom({ reading: (r, y) => (y.provider === "feed.c" && y.si === 0 && y.i === 20 ? [r, { ...r, value: (Number(r.value) * 1.5).toFixed(8), id: `${r.id}.b` }] : r) }), order = live(x);
  assert.equal(of(run(x), 21).cause, "conflicting_revision"); assert.equal(run(x, { order: [...order].reverse().sort((a, b) => time(a.first_known_at) - time(b.first_known_at)) }).engine.digest(), run(x).engine.digest());
});
test("completeness of another type is malformed", () => { for (const completeness of ["x", 7, [], { received: 1 }, { received: 1, expected: 2, more: 3 }]) assert.equal(recordProblem({ ...o, completeness }), "completeness"); });
test("a constant offset does not widen the usual distance between sources", () => {
  const far = (f) => { const x = custom({ reading: (r, y) => (y.provider === "feed.b" ? { ...r, value: (Number(r.value) * f).toFixed(8) } : r) }); return calibrate(x.records, { ...x.calibration, config: configure({ divergence_floor_ppm: 1 }) }).subjects[SUBJECT].divergence_ppm; };
  assert.ok(far(1.03) < 1.2 * far(1) && far(1.03) > 0.8 * far(1), `${far(1.03)} and ${far(1)}`);
});
test("a correction known exactly at a tick counts at that tick", () => {
  const x = custom({ reading: (r, y) => { if (y.provider !== "feed.c" || y.si !== 0 || y.i !== 20) return r; const t = atTick(23); return [r, { ...r, id: "obs.exact", revision: 1, correction_of: r.id, correction_reason: "reason.x", value: (Number(r.value) * 1.05).toFixed(8), collected_at: t, first_known_at: t }]; } }), v = of(run(x), 23);
  assert.equal(v.cause, "historical_correction"); assert.ok(v.evidence.some((e) => e.id === "obs.exact"));
});
test("a good reading after one with a wrong clock ends that fault", () => {
  const r = run(custom({ reading: (q, y) => (y.provider === "feed.b" && y.si === 0 && y.i === 20 ? { ...q, effective_at: plus(q.effective_at, 3_600_000) } : q) }));
  assert.equal(of(r, 21).cause, "timestamp_error"); for (const i of [22, 23, 25]) assert.equal(of(r, i).cause, null, String(i));
});
test("two sources in an unknown format confirm nothing, not even each other", () => {
  const r = run(custom({ reading: (q, y) => (["feed.b", "feed.c"].includes(y.provider) && y.si === 0 && y.i >= 20 ? { ...q, schema_revision: "schema.v9", value: (Number(q.value) * 1.03).toFixed(8) } : q) }));
  assert.ok(!kinds(r).some((k) => k.startsWith("legitimate_change"))); assert.ok(!r.verdicts.some((v) => v.providers.includes("feed.a"))); assert.ok(kinds(r).includes("provider_incident/schema_change") || kinds(r).some((k) => k.startsWith("unknown")));
});
test("a conflict keeps the last value that sources agreed on, and says that it is not current", () => {
  const x = dev("conflicting_sources"), r = run(x), v = r.verdicts.filter((y) => y.subject === SUBJECT && y.cause === "conflicting_sources").at(-1), before = of(r, 15);
  assert.equal(v.last_valid.current, false); assert.equal(before.last_valid.current, true); assert.ok(v.last_valid.effective_at < v.at && time(v.last_valid.confirmed_at) < time(v.at) - 5 * TICK);
});
test("a reorganization restates earlier verdicts on its own network, and none on a network with the same hashes", () => {
  const x = dev("reorganization"), twin = (r) => ({ ...r, network: "net.second", id: `${r.id}.second` }), quiet = x.records.filter((r) => r.event !== "reorg" && !(r.revision > 0)), both = { ...x, records: [...x.records, ...quiet.map(twin)] }, r = run(both);
  assert.ok(r.restatements.some((e) => e.subject === SUBJECT)); assert.ok(r.verdicts.some((v) => v.subject === SUBJECT && v.category === "chain_incident"));
  assert.deepEqual(r.events.filter((e) => e.subject.startsWith("net.second") && (e.kind === "restatement" || e.category !== "none")), []);
  const late = run({ ...both, records: both.records.filter((q) => !(q.revision > 0)).map((q) => (q.event === "reorg" ? { ...q, collected_at: plus(q.collected_at, 3 * TICK), first_known_at: plus(q.first_known_at, 3 * TICK) } : q)) });
  assert.ok(late.restatements.length && late.restatements.every((e) => !e.subject.startsWith("net.second") && e.after.category === "chain_incident"), "a late report restates the verdicts since the reorganization");
});
test("stored history: both ends count, and the highest revision known by then is used", () => {
  const slot = { revs: [{ rev: 0, known: 10 }, { rev: 2, known: 20 }, { rev: 1, known: 30 }] }, rev = (t) => contentAt(slot, t)?.rev ?? null;
  assert.deepEqual([9, 10, 19, 20, 30].map(rev), [null, 0, 0, 2, 2]);
  assert.deepEqual([4, 5, 9, 10].map((t) => lastSlot([{ eff: 5 }, { eff: 10 }], t)), [-1, 0, 0, 1]);
});
