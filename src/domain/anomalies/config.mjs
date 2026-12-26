// Research defaults. They are not product thresholds and nothing reads them
// outside this directory. Every calibration and every verdict carries the
// digest of the configuration that produced it.
import { DsiError } from "../../lib/errors.mjs";
import { ESTIMATORS } from "./robust.mjs";
import { LIMITS } from "./state.mjs";

export const DEFAULTS = Object.freeze({
  tick_ms: 60_000,                 // one decision per subject per tick
  lateness_ms: 120_000,            // how long the replay waits for records delivered out of order
  max_buffer: 20_000, max_subjects: 512, max_gap_ticks: 10_080,
  window: 12,                      // earlier readings that define the usual level
  min_history: 30,                 // fewer calibration samples than this give no threshold
  estimator: "mad", k: 6, fixed_ppm: 20_000,
  move_floor_ppm: 1_500, divergence_floor_ppm: 1_500, // the smallest change that can matter, also when the spread is zero
  skew_ms: 5_000, delay_floor_ms: 60_000, lag_floor_blocks: 10, lag_floor_ms: 120_000, stall_floor_ms: 180_000,
  finality_missed: 2,              // a finality stall is claimed only when more than this many usual updates are missing
  finality_min_updates: 8,         // fewer updates than this in the calibration window support an abstention, not a claim; fewer than 3, nothing
  silence_cadences: 3, complete_slack_ppm: 10_000,
  repeat_limit: 3,                 // repeats of one reading inside `hold_ticks` before it counts as a fault
  frozen: 4,                       // equal values in a row that make a diverging feed a stale one
  hold_ticks: 10,                  // how long a dated event (reorg, correction, bad clock) stays the explanation
  jump_ticks: 10,                  // a record further ahead than this moves the clock only when a second source confirms it
  replay_source: "replay.local",   // our own header replay: the one source of linked reorganizations that needs no calibration
  retain_verdicts: 40,             // verdicts per subject that a correction can still recompute
});
export function configure(over = {}) {
  const c = { ...DEFAULTS, ...over };
  for (const [k, v] of Object.entries(c)) {
    if (!Object.hasOwn(DEFAULTS, k)) throw new DsiError("usage", "unknown_setting", k);
    if (k === "estimator" ? !ESTIMATORS.includes(v) : k === "replay_source" ? typeof v !== "string" || !/^[a-z][a-z0-9.-]{2,63}$/.test(v) : !Number.isSafeInteger(v) || v < (["lateness_ms", "skew_ms", "complete_slack_ppm"].includes(k) ? 0 : 1)) throw new DsiError("usage", "bad_setting", k);
  }
  // What one read may scan plus the retained verdicts must fit in the stored history,
  // or a recomputed verdict could rest on less than the first one.
  if (c.window >= LIMITS.scan || LIMITS.scan + c.retain_verdicts > LIMITS.slots) throw new DsiError("usage", "history_too_short");
  return Object.freeze(c);
}
