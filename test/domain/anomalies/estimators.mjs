// Which spread estimator? Real moves of several sizes, in heavy noise, after a
// calibration window that already contained market spikes.
//   node test/domain/anomalies/estimators.mjs [--seeds 6]
import { parseArgs } from "node:util";
import { runScenario } from "../../../src/domain/anomalies/evaluate.mjs";
import { ESTIMATORS } from "../../../src/domain/anomalies/robust.mjs";
import { time } from "../../../src/domain/anomalies/observation.mjs";
import { between, PROVIDERS, world } from "../../../src/domain/anomalies/synthetic.mjs";

const seeds = Number(parseArgs({ options: { seeds: { type: "string", default: "6" } } }).values.seeds), SIZES = [0, 3_000, 6_000, 12_000, 25_000], S = 40, TICKS = 60, START = "2026-01-20T00:00:00Z";
const { "feed.d": _mirror, ...providers } = PROVIDERS;
const rows = [];
for (const spikes of [0, 5, 20]) for (const estimator of ESTIMATORS) {
  const row = { spikes_percent: spikes, estimator };
  for (const size of SIZES) {
    let hits = 0, alarmed = 0, ticks = 0;
    for (let n = 0; n < seeds; n++) {
      const seed = `est-${n}`, level = ({ i, si }) => between(seed, -500, 500, "rough", si, i) + (i < 0 && between(seed, 0, 99, "spike?", si, i) < spikes ? between(seed, 15_000, 40_000, "spike", si, i) : 0) + (i >= S ? size : 0);
      const x = world({ seed, start: START, ticks: TICKS, subjects: ["market.one", "market.two"], plan: { level, providers } }), { events } = runScenario(x, { estimator }), at = (e) => (time(e.at) - time(x.start)) / 60_000, changed = events.filter((e) => e.kind === "verdict" && e.category === "legitimate_change");
      // The first readings still have the spikes of the calibration window in front of them.
      alarmed += changed.filter((e) => at(e) > 13 && at(e) <= S).length; ticks += 2 * (S - 13);
      for (const s of ["one", "two"]) if (changed.some((e) => e.subject.includes(s) && at(e) > S && at(e) <= S + 3)) hits++;
    }
    if (size === 0) row.false_alarm_ticks = `${alarmed}/${ticks}`; else row[`found_${size}_ppm`] = `${hits}/${2 * seeds}`;
  }
  rows.push(row);
}
process.stdout.write(`${JSON.stringify({ schema: "dsi.anomaly-estimators/1", seeds, rows }, null, 1)}\n`);
