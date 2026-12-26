// Changes of the rules: when a scheduled one can take effect and whether a user
// can leave before it. See METHODS["upgrade-window"].
import { FixedError } from "../../lending/fixed.mjs";
import { compare } from "../../replay/lib/canonical.mjs";

const need = (ok, code) => { if (!ok) throw new FixedError(code); }, time = (x) => Number.isSafeInteger(x) && x >= 0;
/** operation: { scheduled_at, delay, executed_at, cancelled_at }, null where it did not happen. State at time `at`, from what was known then. */
export function operationState(op, { at, min_delay }) {
  need(time(at) && time(min_delay), "time_required"); if (op.scheduled_at === null || op.scheduled_at > at) return { state: "unset" };
  need(time(op.scheduled_at) && time(op.delay), "bad_operation"); need(op.delay >= min_delay, "delay_below_minimum"); const ready_at = op.scheduled_at + op.delay;
  need(op.executed_at === null || (op.executed_at >= ready_at && op.cancelled_at === null), "executed_early_or_cancelled"); need(op.cancelled_at === null || op.cancelled_at >= op.scheduled_at, "bad_operation");
  if (op.executed_at !== null && op.executed_at <= at) return { state: "done", ready_at }; if (op.cancelled_at !== null && op.cancelled_at <= at) return { state: "unset", ready_at };
  return { state: ready_at > at ? "waiting" : "ready", ready_at };
}
/**
 * paths: every way to change the rules, [{ id, delay }] with delay in seconds or null when unknown.
 * The shortest known path decides. One unknown path makes a good answer impossible.
 */
export function exitWindow(paths, { exit_seconds, notice_seconds }) {
  need(time(exit_seconds) && time(notice_seconds) && paths.length > 0, "time_required"); for (const p of paths) need(p.delay === null || time(p.delay), "bad_path");
  const known = paths.filter((p) => p.delay !== null).sort((a, b) => a.delay - b.delay || compare(a.id, b.id)), unknown = paths.filter((p) => p.delay === null).map((p) => p.id).sort(compare), least = known[0] ?? null, needed = exit_seconds + notice_seconds;
  const tooShort = least !== null && least.delay < needed;
  return { state: tooShort ? "cannot_leave_in_time" : unknown.length ? "unknown" : "can_leave_in_time", needed, shortest: least && { id: least.id, delay: least.delay }, spare: least && least.delay - needed, unknown, without_delay: known.filter((p) => p.delay === 0).map((p) => p.id) };
}
