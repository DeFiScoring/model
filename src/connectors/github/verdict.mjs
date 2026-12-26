// Joins workflow jobs to one exact commit. Only an explicit success on that commit is a pass.
import { compare } from "../../lib/canonical.mjs";
import { cleanPath, line } from "./sanitize.mjs";

const STATE = { success: "passed", failure: "failed", timed_out: "failed", startup_failure: "failed", action_required: "failed", stale: "stale", cancelled: "cancelled", skipped: "skipped", neutral: "skipped" };
const stateOf = (o) => (o.status !== "completed" ? "pending" : STATE[o.conclusion] ?? "unknown");

/**
 * @param required [{ name, workflow }] with the workflow path. A name alone can be claimed by any workflow or app.
 * @param runs [{ run, jobs: { items, complete } }] with raw API objects.
 * @param event the event whose runs count, such as pull_request or merge_group. Another event is another verdict.
 */
export function verdict({ sha, event, required, runs, complete = true }) {
  const gaps = new Set();
  const attempts = [];
  const mine = [];
  const workflows = [];
  for (const { run, jobs } of runs) {
    if (run.head_sha !== sha) { gaps.add("run_for_another_commit"); continue; }
    const [file, ref = null] = (run.path ?? "").split("@"), workflow = cleanPath(file).path;
    // GitHub names the commit of a called workflow, but only the ref of the workflow itself.
    workflows.push({ run_id: run.id, workflow, ref: ref === null ? null : line(ref), commit: run.head_sha, called: (run.referenced_workflows ?? []).map((w) => ({ path: line(w.path, 300), sha: /^[0-9a-f]{40}$/.test(w.sha ?? "") ? w.sha : null })).sort((a, b) => compare(a.path, b.path)) });
    // The run was read before its jobs. A newer attempt in the job list means that the run object is out of date.
    if (jobs.items.some((j) => j.run_id === run.id && j.run_attempt > run.run_attempt)) gaps.add("newer_attempt_started");
    for (const j of jobs.items) {
      if (j.run_id !== run.id || j.head_sha !== sha) { gaps.add("job_for_another_commit"); continue; }
      attempts.push({ workflow, event: run.event, run_id: run.id, run_number: run.run_number, attempt: j.run_attempt, check: line(j.name), state: stateOf(j) });
    }
    if (!jobs.complete) gaps.add("jobs_incomplete");
    if (run.event === event) mine.push({ run, jobs });
  }
  if (!complete) gaps.add("runs_incomplete");
  if (!required.length) gaps.add("required_checks_unknown");
  // The caller names the required checks and can forget one. A failure anywhere else is said, but it decides nothing here.
  const newest = new Map(); for (const { run } of mine) if (!(newest.get(run.path)?.run_number > run.run_number)) newest.set(run.path, run);
  for (const run of newest.values()) if (["failure", "timed_out", "startup_failure"].includes(run.conclusion) && mine.find((m) => m.run === run).jobs.items.some((j) => j.run_attempt === run.run_attempt && ["failure", "timed_out"].includes(j.conclusion) && !required.some((r) => r.name === j.name && r.workflow === (run.path ?? "").split("@")[0]))) gaps.add("check_failed_that_is_not_listed_as_required");

  const checks = required.map(({ name, workflow }) => {
    const base = { name: line(name), workflow };
    const candidates = mine.filter(({ run }) => (run.path ?? "").split("@")[0] === workflow).sort((a, b) => b.run.run_number - a.run.run_number || b.run.id - a.run.id);
    if (!candidates.length) return { ...base, state: "missing", run_id: null, attempt: null, reason: runs.some(({ run }) => (run.path ?? "").split("@")[0] === workflow) ? "only_other_events_or_commits" : "no_run", rerun: false };
    const { run, jobs } = candidates[0];
    const all = jobs.items.filter((j) => j.run_id === run.id && j.head_sha === sha && j.name === name);
    const rerun = run.run_attempt > 1;
    const at = { ...base, run_id: run.id, rerun };
    if (jobs.items.some((j) => j.run_id === run.id && j.run_attempt > run.run_attempt)) return { ...at, state: "unknown", attempt: run.run_attempt, reason: "newer_attempt_started" };
    const latest = all.filter((j) => j.run_attempt === run.run_attempt);
    if (latest.length > 1) return { ...at, state: "unknown", attempt: run.run_attempt, reason: "ambiguous_name" };
    if (latest.length === 1) return { ...at, state: stateOf(latest[0]), attempt: run.run_attempt, reason: latest[0].conclusion ?? latest[0].status };
    if (run.status !== "completed") return { ...at, state: "pending", attempt: run.run_attempt, reason: "run_in_progress" };
    // "Re-run failed jobs" does not repeat a job that passed. That carries over only when the whole run succeeded.
    const before = Math.max(0, ...all.map((j) => j.run_attempt)), [earlier, twin] = all.filter((j) => j.run_attempt === before);
    if (twin) return { ...at, state: "unknown", attempt: before, reason: "ambiguous_name" };
    if (earlier && run.conclusion === "success" && stateOf(earlier) === "passed") return { ...at, state: "passed", attempt: earlier.run_attempt, reason: "carried_from_earlier_attempt" };
    return { ...at, state: run.conclusion === "cancelled" ? "cancelled" : "missing", attempt: run.run_attempt, reason: "job_absent_from_latest_attempt" };
  });
  const states = checks.map((c) => c.state);
  const result = states.includes("failed") ? "failed" : !gaps.size && states.length && states.every((s) => s === "passed") ? "passed" : "incomplete";
  // The same commit gave two answers. That is evidence of a flaky or environmental failure, not of a fix.
  const mixed = [...new Set(attempts.filter((a) => a.state === "failed" && attempts.some((b) => b.check === a.check && b.workflow === a.workflow && b.event === a.event && b.state === "passed")).map((a) => a.check))].sort(compare);
  attempts.sort((a, b) => a.run_id - b.run_id || a.attempt - b.attempt || compare(a.check, b.check));
  workflows.sort((a, b) => a.run_id - b.run_id);
  return { sha, event, result, checks, attempts, workflows, mixed_outcomes: mixed, gaps: [...gaps].sort(compare) };
}
