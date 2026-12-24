import test from "node:test";
import assert from "node:assert/strict";
import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { createEngine } from "../../../src/domain/anomalies/engine.mjs";
import { applyRecord, contentAt, lastSlot, newState, LIMITS } from "../../../src/domain/anomalies/state.mjs";
import { TICK } from "../../../src/domain/anomalies/synthetic.mjs";
import { time } from "../../../src/domain/anomalies/observation.mjs";
import { longReplay } from "../../../src/domain/anomalies/bench.mjs";
import { atTick, dev, kinds, live, of, run, START, started, SUBJECT } from "./support.mjs";

const HARD = ["corrected_jump", "late_correction", "reorganization", "recovery", "model_revision", "delayed_indexing", "timestamp_error"];
const throws = (fn, code) => assert.throws(fn, (e) => e.code === code);

test("the read at a past time matches a brute-force scan of the tape", () => {
  for (const family of HARD) {
    const x = dev(family), s = newState();
    for (const r of x.records) applyRecord(s, r, { skew_ms: 5_000, max_subjects: 10, tick_ms: TICK });
    for (const provider of ["feed.a", "feed.b", "feed.c"]) for (let i = 0; i < 80; i += 7) for (const later of [0, 3, 20]) {
      const T = time(atTick(i)), K = T + later * TICK, slots = s.subjects.get(SUBJECT).providers[provider].slots;
      const rows = x.records.filter((r) => r.subject === "market.one" && r.provider === provider && time(r.effective_at) <= T && time(r.effective_at) <= time(r.collected_at) + 5_000);
      const first = rows.filter((r) => time(r.first_known_at) <= T), newest = Math.max(...first.map((r) => time(r.effective_at)));
      const want = rows.filter((r) => time(r.effective_at) === newest && time(r.first_known_at) <= K).sort((a, b) => b.revision - a.revision || time(a.first_known_at) - time(b.first_known_at))[0];
      let j = lastSlot(slots, T); while (j >= 0 && !contentAt(slots[j], T)) j--;
      assert.equal(contentAt(slots[j], K).id, want.id, `${family} ${provider} ${i}+${later}`);
    }
  }
});

test("a record for a time that is already decided is refused, and changes nothing", () => {
  const x = dev("provider_outage"), rows = live(x), late = rows.find((r) => r.provider === "feed.a" && r.effective_at === atTick(10)), want = run({ ...x, records: x.records.filter((r) => r !== late) });
  const got = run(x, { records: x.records.filter((r) => r !== late), order: [...rows.filter((r) => r !== late).slice(0, 700), late, ...rows.filter((r) => r !== late).slice(700)] });
  assert.deepEqual(got.engine.stats().refused, { time_already_decided: 1 });
  assert.equal(got.engine.digest(), want.engine.digest());
});

test("an interrupted replay continues to the same result from any point", () => {
  const x = dev("corrected_jump"), rows = live(x), config = {}, whole = run(x);
  for (const at of [0, 1, 211, 400, 555, rows.length]) {
    const a = started(x);
    for (const r of rows.slice(0, at)) a.engine.push(r);
    const saved = a.engine.snapshot(), events = [...a.events];
    const b = createEngine({ calibration: a.calibration, config, snapshot: saved, onEvent: (e) => events.push(e) });
    // After a crash the source sends again from an earlier point. Decided records are refused, waiting ones are repeats.
    for (const r of rows.slice(Math.max(0, at - 60))) b.push(r);
    b.advance(x.end);
    assert.equal(b.digest(), whole.engine.digest(), `restart at ${at}`);
    assert.deepEqual(events, whole.events, `restart at ${at}`);
  }
});
test("a damaged snapshot, or one from another calibration, is refused", () => {
  const x = dev("quiet"), s = started(x), text = s.engine.snapshot(), other = started(dev("quiet", "test-9")).calibration;
  for (const bad of ["", "{}", text.slice(0, -5), text.replace("market.one", "market.two")]) throws(() => createEngine({ calibration: s.calibration, snapshot: bad }), "snapshot_damaged");
  throws(() => createEngine({ calibration: other, snapshot: text }), "snapshot_of_other_calibration");
});
test("calibration is frozen: overlap, edits and other settings are refused", () => {
  const x = dev("quiet"), cal = calibrate(x.records, { ...x.calibration, config: configure() });
  throws(() => createEngine({ calibration: cal, start: atTick(-1) }), "replay_overlaps_calibration");
  throws(() => createEngine({ calibration: { ...cal, upstreams: {} }, start: START }), "calibration_altered");
  throws(() => createEngine({ calibration: cal, config: { k: 5 }, start: START }), "calibration_used_other_settings");
  throws(() => createEngine({ calibration: cal, start: "2026-01-10T00:00:30Z" }), "bad_start");
  throws(() => calibrate(x.records, { from: START, to: START, config: configure() }), "bad_calibration_window");
  const later = calibrate(x.records.filter((r) => time(r.first_known_at) <= time(START)), { ...x.calibration, config: configure() });
  assert.equal(later.digest, cal.digest, "records after the window must not matter");
  for (const [over, code] of [[{ nope: 1 }, "unknown_setting"], [{ k: 0 }, "bad_setting"], [{ estimator: "best" }, "bad_setting"], [{ window: 64 }, "history_too_short"], [{ retain_verdicts: 65 }, "history_too_short"]]) throws(() => configure(over), code);
});

test("a correction keeps the first verdict and adds the recomputed one", () => {
  const x = dev("corrected_jump"), r = run(x), l = x.labels[0], mine = r.restatements.filter((e) => e.subject === SUBJECT);
  const jump = r.verdicts.filter((v) => v.subject === SUBJECT && v.category === "legitimate_change");
  assert.ok(jump.length >= 3);
  for (const v of jump) {
    const again = mine.filter((e) => e.at === v.at);
    assert.equal(again[0].before.digest, v.digest); assert.equal(again.at(-1).after.category, "none");
    assert.ok(again.every((e) => time(e.known_by) > time(l.from) + l.corrected_at * 0 && e.caused_by.length));
  }
  assert.ok(mine.every((e) => e.caused_by.every((id) => id.endsWith(".r1"))));
});
test("a later backfill does not undo an outage", () => {
  const x = dev("recovery"), r = run(x), out = r.verdicts.filter((v) => v.cause === "outage").map((v) => v.at);
  assert.ok(out.length > 5);
  assert.deepEqual(r.restatements.filter((e) => out.includes(e.at) && e.outcome === "changed"), []);
});
test("a correction beyond the retained verdicts is reported and not guessed", () => {
  const x = dev("quiet"), row = x.records.find((r) => r.provider === "feed.a" && r.subject === "market.one" && r.effective_at === atTick(2));
  const fix = { ...row, id: `${row.id}.r1`, revision: 1, correction_of: row.id, correction_reason: "reason.x", value: "1.00000000", collected_at: atTick(70), first_known_at: atTick(70) };
  const r = run({ ...x, records: [...x.records, fix] }), said = r.restatements.filter((e) => e.outcome === "not_recomputed");
  assert.equal(said.length, 1); assert.equal(said[0].reason, "older_than_retained_verdicts"); assert.equal(said[0].after, null);
});

test("hostile input: bounded buffer, time jumps, reused IDs and subject floods", () => {
  const x = dev("quiet"), rows = live(x), s = started(x, { over: { max_buffer: 50, max_subjects: 3 } }), o = rows.find((r) => r.type === "observation");
  assert.deepEqual(s.engine.push({ ...o, first_known_at: "2027-01-01T00:00:00Z" }), { ok: false, reason: "time_too_far_ahead" });
  assert.equal(s.engine.push(null).reason, "malformed:malformed");
  assert.equal(s.engine.push(o).ok, true); assert.equal(s.engine.push(o).repeat, true); assert.equal(s.engine.push({ ...o, value: "7.00000000" }).ok, true, "which of the two counts is decided at the tick, not by arrival");
  for (let i = 0; i < 100; i++) s.engine.push({ ...o, id: `flood.${i}`, subject: `market.f${i}` });
  assert.equal(s.engine.size().buffer, 50); assert.equal(s.engine.stats().refused.buffer_full, 52);
  s.engine.advance(atTick(2));
  assert.equal(s.engine.size().subjects, 3); assert.equal(s.engine.stats().refused.id_reused, 1); assert.equal(s.engine.stats().refused.too_many_subjects, 47);
  throws(() => s.engine.prime([]), "already_started");
});
test("revisions of one reading are capped, and the cap is reported", () => {
  const x = dev("quiet"), o = live(x).find((r) => r.type === "observation"), many = Array.from({ length: 30 }, (_, i) => ({ ...o, id: `${o.id}.r${i + 1}`, revision: i + 1, correction_of: o.id, correction_reason: "reason.x" }));
  assert.equal(run({ ...x, records: [...x.records, ...many] }).engine.stats().refused.too_many_revisions, 30 - (LIMITS.revisions - 1));
});

test("memory stays bounded over a long replay, and the result repeats", () => {
  const a = longReplay({ events: 6_000, subjects: 3 }), b = longReplay({ events: 12_000, subjects: 3 }), again = longReplay({ events: 6_000, subjects: 3, restarts: 4 });
  assert.equal(again.restarts, 4); assert.equal(a.digest, again.digest, "four crashes change nothing"); assert.deepEqual(a.refused, {});
  assert.equal(b.peak_slots, 3 * 4 * LIMITS.slots); assert.equal(a.peak_slots, b.peak_slots);
  assert.ok(b.engine.snapshot().length < a.engine.snapshot().length * 1.1, "state must not grow with the tape");
  assert.ok(b.counts.legitimate_change > 0 && b.restatements > 0);
});
test("a quiet feed that affirms no activity is healthy, a silent one is not", () => {
  assert.ok(kinds(run(dev("low_activity"))).every((k) => k === "none/null"));
  const x = dev("low_activity"), r = run({ ...x, records: x.records.filter((o) => o.status !== "no_activity") });
  assert.ok(kinds(r).some((k) => k === "unknown/all_sources_failed")); assert.ok(of(r, 10));
});
