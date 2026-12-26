// Limits for sources and chains that do not keep a steady pace.
import test from "node:test";
import assert from "node:assert/strict";
import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { runScenario, score } from "../../../src/domain/anomalies/evaluate.mjs";
import { scenario, world } from "../../../src/domain/anomalies/synthetic.mjs";

const start = "2026-01-10T00:00:00Z", MIN = 60_000, config = configure();
/** feed.b with the given silent stretches [from, to) in a calibration of 240 ticks. */
const silence = (...holes) => { const x = world({ seed: "w", start, calibration: 240, plan: { reading: (o, t) => (t.provider === "feed.b" && holes.some(([a, b]) => t.i >= a && t.i < b) ? null : o) } }), c = calibrate(x.records, { ...x.calibration, config }); return Object.values(c.subjects)[0].providers["feed.b"].silence_ms; };
test("one or two outages in the calibration window do not teach the classifier to accept outages", () => {
  const steady = silence(); assert.ok(steady < 4.1 * MIN); for (const holes of [[[-200, -170]], [[-200, -170], [-100, -80]]]) assert.ok(Math.abs(silence(...holes) - steady) < MIN);
  const often = silence([-200, -190], [-160, -152], [-100, -80]); assert.ok(often > 30 * MIN && often < 33 * MIN, "three long waits are a pattern: half as much again as the longest");
});
test("how far behind is too far depends on the pace of the chain", () => {
  const lag = (family) => { const x = scenario({ family, seed: "w", start }), c = calibrate(x.records, { ...x.calibration, config }); return Object.values(c.subjects)[0].providers["feed.b"].block_lag; };
  assert.ok(lag("slow_blocks_old_answer") <= 2); assert.ok(lag("quiet") >= 10);
});
test("random waits raise few false alarms, and a real outage is still found", () => {
  let alarmed = 0, ticks = 0, found = 0, n = 0;
  for (const seed of ["w1", "w2", "w3", "w4"]) for (const family of ["irregular_blocks", "irregular_source", "irregular_source_stops"]) { const x = scenario({ family, seed, start }), r = score(x, runScenario(x)); alarmed += r.quiet.alarmed; ticks += r.quiet.ticks; n += r.labels.length; found += r.labels.filter((l) => l.detected).length; }
  assert.equal(found, n); assert.ok(alarmed / ticks < 0.06, `${alarmed}/${ticks}`); // most are left with seed w4: fewer than three long waits in its calibration look like faults
});
