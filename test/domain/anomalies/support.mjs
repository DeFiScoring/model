import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { createEngine } from "../../../src/domain/anomalies/engine.mjs";
import { time, iso } from "../../../src/domain/anomalies/observation.mjs";
import { scenario, world, TICK } from "../../../src/domain/anomalies/synthetic.mjs";

export const START = "2026-01-10T00:00:00Z";
export const dev = (family, seed = "test-1") => scenario({ family, seed, start: START });
export const custom = (plan, more = {}) => world({ seed: "test-1", start: START, plan, ...more });
export const atTick = (i) => iso(time(START) + i * TICK);
export const live = (x) => x.records.filter((r) => time(r.first_known_at) > time(x.start)).sort((a, b) => time(a.first_known_at) - time(b.first_known_at));

/** Starts an engine on a scenario. `calibrated` can come from another tape. */
export function started(x, { over = {}, calibrated, records = x.records } = {}) {
  const events = [], calibration = calibrated ?? calibrate(records, { ...x.calibration, config: configure(over) });
  const engine = createEngine({ calibration, config: over, start: x.start, onEvent: (e) => events.push(e) });
  engine.prime(records);
  return { engine, events, calibration };
}
export function run(x, options = {}) {
  const s = started(x, options);
  for (const r of options.order ?? live({ ...x, records: options.records ?? x.records })) s.engine.push(r);
  s.engine.advance(options.until ?? x.end);
  return { ...s, verdicts: s.events.filter((e) => e.kind === "verdict"), restatements: s.events.filter((e) => e.kind === "restatement") };
}
export const SUBJECT = "net.synthetic|market.one|metric.level";
export const of = (r, i, subject = SUBJECT) => r.verdicts.find((v) => v.subject === subject && v.at === atTick(i));
export const kinds = (r, subject = SUBJECT) => r.verdicts.filter((v) => v.subject === subject).map((v) => `${v.category}/${v.cause}`);
