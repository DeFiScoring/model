// The rehearsal report. Its result is calculated from its content, here and again by every reader,
// so a stub, a subset or a skipped check cannot be written down as an integrated pass.
import { compare, digest } from "../../../src/lib/canonical.mjs";
import { manifestProblem } from "./graph.mjs";

export const REPORT_SCHEMA = "dsi.stack-rehearsal.v1";
/** A report without one of these cannot pass. `flows` runs the end-to-end scenarios on the combined tree. */
export const REQUIRED_CHECKS = Object.freeze(["install", "lint", "ownership", "commands", "tests", "flows", "isolation", "compat-verify", "lock-reproducible"]);
const TEST_CHECKS = ["tests", "flows", "isolation"];
export const OUTCOMES = Object.freeze(["passed", "failed", "skipped", "not_run"]);
export const CLAIMS = Object.freeze({
  qualification: "none",
  review: "A person must review each pull request and decide on retargeting and merging. This report approves nothing.",
  data: "All inputs of the scenarios are synthetic and the model is a script.",
});

/** Everything that keeps this report from being a pass. */
export function blockers(r) {
  const out = [];
  if (manifestProblem(r.manifest)) out.push("manifest_invalid");
  if (r.manifest?.scope !== "all_open") out.push("not_all_open_pull_requests");
  const merges = new Map((r.merges ?? []).map((m) => [m.number, m]));
  for (const { number, tip } of r.manifest?.pulls ?? []) {
    if (merges.get(number)?.outcome !== "merged") out.push(`not_merged:#${number}`);
    else if (merges.get(number).tip !== tip) out.push(`merged_another_commit:#${number}`);
  }
  if (merges.size !== (r.manifest?.pulls ?? []).length || merges.size !== (r.merges ?? []).length) out.push("merges_do_not_match_manifest");
  if (r.order_independent !== true) out.push("result_depends_on_merge_order");
  if (r.lock?.state !== "current") out.push(`compatibility_lock_${r.lock?.state ?? "unknown"}`);
  if (!r.runtime?.satisfies) out.push("runtime_does_not_satisfy_engines");
  const checks = new Map((r.checks ?? []).map((c) => [c.id, c]));
  if (checks.size !== (r.checks ?? []).length) out.push("duplicate_check");
  for (const id of REQUIRED_CHECKS) if (!checks.has(id)) out.push(`check_missing:${id}`);
  for (const [id, c] of checks) {
    if (!OUTCOMES.includes(c.outcome)) out.push(`check_unknown:${id}`);
    else if (c.outcome !== "passed") out.push(`check_${c.outcome}:${id}`);
    else if (TEST_CHECKS.includes(id) && !c.counts) out.push(`test_counts_missing:${id}`);
    // A run that skipped a test did not show what that test shows.
    if (c.counts && (c.counts.skipped || c.counts.todo)) out.push(`tests_skipped:${id}`);
    if (c.counts && !c.counts.passed) out.push(`no_test_ran:${id}`);
  }
  for (const p of r.audit?.problems ?? []) out.push(`audit:${p.code}`);
  return [...new Set(out)].sort(compare);
}

const FAILED = /^(?:check_failed|not_merged|audit):/;
export const resultOf = (list) => (!list.length ? "rehearsal_passed" : list.some((b) => FAILED.test(b)) ? "failed" : "incomplete");

/** measurements are kept outside the digest: they differ between two runs of the same input. */
export function seal(content, measurements = null) {
  const list = blockers(content);
  const body = { schema: REPORT_SCHEMA, ...content, result: resultOf(list), blockers: list, claims: CLAIMS };
  return { ...body, digest: digest(body), measurements };
}

export function reportProblem(r) {
  if (r?.schema !== REPORT_SCHEMA) return "report_schema";
  const { digest: sealed, measurements: _m, ...body } = r;
  if (digest(body) !== sealed) return "report_changed";
  const list = blockers(r);
  if (digest(list) !== digest(r.blockers) || r.result !== resultOf(list) || digest(r.claims) !== digest(CLAIMS)) return "result_does_not_follow";
  return null;
}
