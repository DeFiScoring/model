// Exact limits. Each of these was a change that no test noticed in a mutation run.
import test from "node:test";
import assert from "node:assert/strict";
import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { iso, recordProblem, time } from "../../../src/domain/anomalies/observation.mjs";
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
