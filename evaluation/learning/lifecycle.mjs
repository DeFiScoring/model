// Dry-run of promotion and rollback for a DSI assistant configuration, with
// synthetic metrics. It moves entries in an in-memory log. It has no registry,
// file, model or deployment access, and it refuses any risk-model subject.
import { digest, isDigest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { isIdentity } from "../protocol/holdout.mjs";

export const REQUIRED_CHECKS = Object.freeze(["mandatory_cases", "no_numerical_regression", "no_security_regression", "clean_contamination", "rights_current", "reproduced", "rollback_rehearsed"]);

export function newLog(incumbent) {
  if (!isDigest(incumbent)) throw new TypeError("incumbent");
  return Object.freeze([seal({ seq: 0, event: "incumbent", active: incumbent, previous: null, prev: null, simulated: true })]);
}
export function logProblems(log) {
  if (!Array.isArray(log) || !log.length) return ["log_empty"];
  const p = [];
  log.forEach((e, i) => { if (!sealed(e) || e.seq !== i || e.prev !== (i ? log[i - 1].digest : null) || e.simulated !== true) p.push(`entry:${i}`); });
  return p;
}
const append = (log, body) => Object.freeze([...log, seal({ ...body, seq: log.length, prev: log.at(-1).digest, simulated: true })]);

/** Simulated promotion. Any missing or failed check refuses it; the refusal is logged and the incumbent stays. */
export function simulatePromotion(log, { subject_kind, candidate, checks, author, approver, rollback_owner, at }) {
  if (logProblems(log).length) throw new TypeError("log");
  const why = [];
  if (subject_kind !== "dsi-assistant-configuration") why.push("subject_out_of_scope"); // never a production risk model
  if (!isDigest(candidate) || candidate === log.at(-1).active) why.push("candidate_invalid");
  if (log.some((e) => e.withdrawn === candidate)) why.push("candidate_was_withdrawn"); // a repaired one has a new digest
  for (const c of REQUIRED_CHECKS) if (checks?.[c] !== true) why.push(`check_not_passed:${c}`);
  if (![author, approver, rollback_owner].every(isIdentity)) why.push("identity_invalid"); else if (approver === author) why.push("approver_is_author");
  if (utcMs(at) === null) why.push("time_invalid");
  const active = log.at(-1).active;
  return append(log, why.length ? { event: "promotion_refused", active, previous: log.at(-1).previous, candidate: isDigest(candidate) ? candidate : null, reasons: why, at: at ?? null } : { event: "promotion_simulated", active: candidate, previous: active, rollback_owner, checks_digest: digest(checks), at });
}
/** Conditions that call for a rollback. Unknown monitoring data is a trigger, not a pass. */
export function rollbackTriggers(m) {
  const t = [];
  if (!m || typeof m !== "object") return ["monitoring_missing"];
  for (const k of ["mandatory_failures", "security_failures", "unauthorized_actions", "rights_revocations"]) if (!Number.isSafeInteger(m[k])) t.push(`unknown:${k}`); else if (m[k] > 0) t.push(k);
  if (!["no_change_shown", "improved"].includes(m.drift)) t.push(`drift:${m.drift ?? "unknown"}`);
  return t;
}
export function simulateRollback(log, { metrics, by, at }) {
  if (logProblems(log).length) throw new TypeError("log");
  const last = log.at(-1), triggers = rollbackTriggers(metrics);
  if (!triggers.length) return append(log, { event: "kept", active: last.active, previous: last.previous, at });
  if (last.previous === null) return append(log, { event: "rollback_impossible", active: null, previous: null, withdrawn: last.active, triggers, at }); // stop rather than run a known-bad version
  return append(log, { event: "rollback_simulated", active: last.previous, previous: null, withdrawn: last.active, triggers, by: isIdentity(by) ? by : null, at });
}
