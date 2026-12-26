// One bounded maintenance run over inputs that were named beforehand. It finds stale and contradicting material and
// carries withdrawals and reverts further. It only writes private state. It fetches nothing, admits nothing and
// releases nothing: whatever needs a decision goes into the queue or into the receipt as a proposal.
//
// Every step is written to a journal when it is done. A run that was interrupted goes on after its last finished step
// when it is started again with the same scope, inputs and time. A step that was cut off runs again, which is safe
// because every step adds only what is new.
import path from "node:path";
import { digest } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { hasExactly, isObj, isUtc } from "../intake/kit.mjs";
import { withLock } from "../intake/lock.mjs";
import { invalidated } from "../domain/protocols/graph-view.mjs";
import { syncHistory } from "../memory/history.mjs";
import { openAccess } from "../memory/access.mjs";
import { findGaps } from "./gaps.mjs";
import { QUESTIONS } from "./questions.mjs";
import { reliabilityFindings } from "./reliability.mjs";
import { diffSnapshots } from "./snapshot.mjs";

export const INPUTS = Object.freeze(["before", "after", "reliability", "withdrawn", "exclusion", "release", "plans"]);
const text = (x) => typeof x === "string" && x.length > 0 && x.length <= 1000, whole = (n, max) => Number.isSafeInteger(n) && n > 0 && n <= max;

/** The scope names every file and repository that a run may read. Nothing is searched for, and nothing has a default. */
export function checkScope(s) {
  const bad = (what) => fail("usage", "scope_malformed", what);
  if (!hasExactly(s, ["schema", "id", "inputs", "history", "limits"]) || s.schema !== "dsi.maintenance-scope.v1" || !/^scope\.[a-z0-9][a-z0-9.-]{0,60}$/.test(s.id)) bad("fields");
  if (!isObj(s.inputs) || Object.entries(s.inputs).some(([k, v]) => !INPUTS.includes(k) || !text(v))) bad(`inputs: ${INPUTS.join(", ")}`);
  if (("before" in s.inputs) !== ("after" in s.inputs)) bad("before and after go together");
  if (s.history !== null && !(hasExactly(s.history, ["clone", "repo", "branch"]) && Object.values(s.history).every(text))) bad("history");
  if (!hasExactly(s.limits, ["max_gaps", "max_input_bytes"]) || !whole(s.limits.max_gaps, 10_000) || !whole(s.limits.max_input_bytes, 1 << 30)) bad("limits");
  if (!Object.keys(s.inputs).length && s.history === null) bad("nothing to do");
  return s;
}

const NOT_GIVEN = { status: "not_run", reason: "not_in_scope" };
/**
 * The steps in their order, as [name, fn({ dry_run, last })]. last is the result of this step in the last run of the
 * same scope. inputs: the parsed files by name. queue and memory: null when the store does not exist yet.
 * worklist: () => the result of prepareRelease(), or null.
 */
export function maintenanceSteps({ scope, inputs, queue, memory, worklist = null, at }) {
  const given = inputs.withdrawn ?? [], ids = Array.isArray(given) ? given : given.withdrawn;
  if (!Array.isArray(ids) || ids.some((x) => typeof x !== "string")) fail("usage", "invalid_arguments", "withdrawn");
  const gone = queue ? queue.withdrawn() : [...ids], count = (xs, key) => xs.reduce((n, x) => ({ ...n, [x[key]]: (n[x[key]] ?? 0) + 1 }), {});
  const submit = (gaps, dry_run) => {
    // More than the limit is a sign of a wrong scope. A cut list would hide the rest, so nothing is stored.
    if (gaps.length > scope.limits.max_gaps) fail("refused", "too_many_gaps", String(gaps.length));
    return { gaps: count(gaps, "type"), queue: queue ? queue.submit(gaps, { at, dry_run }) : { added: gaps.length, updated: 0, unchanged: 0, covered: 0, excluded: 0 } };
  }, answered = QUESTIONS.map((q) => q.id), graph = inputs.reliability?.graph ?? null;
  return [
    ["sources", ({ dry_run }) => {
      if (!inputs.after) return NOT_GIVEN;
      const diff = diffSnapshots(inputs.before, inputs.after, { withdrawn: gone });
      return { status: "done", from: diff.from, to: diff.to, ...submit(findGaps({ diff, snapshot: inputs.after, withdrawn: gone, at }), dry_run) };
    }],
    ["reliability", ({ dry_run }) => {
      if (!inputs.reliability) return NOT_GIVEN;
      const { findings, not_checked } = reliabilityFindings({ ...inputs.reliability, withdrawn: gone, at });
      return { status: "done", not_checked, ...submit(findGaps({ findings, answered, withdrawn: gone, at }), dry_run) };
    }],
    ["withdrawals", ({ dry_run }) => {
      if (!graph) return { status: "not_run", reason: "no_graph" };
      const lost = invalidated(graph, { withdrawn: gone, cause: "withdrawn", at });
      // The time of this run is no part of the evidence, or every run would open the same gap again.
      const events = lost.map((r) => ({ affected_dossier_ids: [graph.graph_id], claim_id: r.relation_id, cause: r.cause, effective_at: null, source_ids: r.source_ids }));
      return { status: "done", relations_without_source: lost.map((r) => r.relation_id), ...submit(findGaps({ invalidations: events, answered, withdrawn: gone, at }), dry_run) };
    }],
    ["history", ({ dry_run, last }) => {
      if (!scope.history) return NOT_GIVEN;
      if (!memory) return { status: "not_run", reason: "no_memory" };
      const known = digest([scope.history, memory.entries({ as_of: at }).map((e) => e.id)]);
      // Only new commits are read. Everything is read again when an entry was added, when the scope names something else,
      // or when the last run met a commit that it did not know. Otherwise a revert could be missed for ever.
      const since = last?.basis === known && !last.unresolved.length && !last.check.some((c) => c.reason === "source_commit_unknown") ? last.head : null, { head, reverted, dependents, check, unresolved } = syncHistory(memory, { ...scope.history, since, at, dry_run });
      return { status: "done", since, head, basis: known, reverted, dependents, check, unresolved, all_reverted: memory.entries({ as_of: at }).filter((e) => e.repo === scope.history.repo && e.status === "reverted").map((e) => e.id) };
    }],
    ["plans", () => {
      if (!inputs.plans) return NOT_GIVEN;
      if (!memory) return { status: "not_run", reason: "no_memory" };
      // Without the list nobody knows which entries may still be shown, and then every plan would look stale.
      if (!inputs.exclusion) return { status: "not_run", reason: "no_exclusion_list" };
      if (!Array.isArray(inputs.plans)) fail("usage", "plan_malformed");
      const access = openAccess(memory), plans = inputs.plans.map((p) => access.checkPlan({ plan_id: p?.plan_id, memory_ids: p?.memory_ids, as_of: at }));
      return { status: "done", checked: plans.length, stale: plans.filter((p) => p.status === "stale") };
    }],
    ["release", () => {
      if (!inputs.release) return NOT_GIVEN;
      if (!worklist) return { status: "not_run", reason: "no_research_store" };
      const w = worklist();
      return { status: "done", counts: w.counts, blockers: w.blockers, propose_withdrawal: w.propose_withdrawal };
    }],
  ];
}

/**
 * journal: openJournal() of the maintenance log, or null for a dry run. dir: where the lock file is. signal: stops between two steps.
 * input_digests: name -> SHA-256 of the file. Together with scope and time they name the run.
 */
export async function runMaintenance({ scope, input_digests, steps, at, journal = null, dir = null, dry_run = false, signal, past = [] }) {
  if (!isUtc(at)) fail("usage", "as_of_required");
  if (!dry_run && (!journal || !dir)) fail("usage", "journal_required");
  const run = `run_${digest({ scope, input_digests, at }).slice(0, 32)}`, base = { schema: "dsi.maintenance-receipt.v1", run, scope: scope.id, scope_digest: digest(scope), at, mode: dry_run ? "dry_run" : "apply", inputs: input_digests }, log = () => (journal ? journal.entries() : past);
  const receipt = (status, results) => { const body = { ...base, status, steps: results }; return { ...body, digest: digest(body) }; };
  const finished = dry_run ? null : log().find((e) => e.type === "finish" && e.receipt.run === run && e.receipt.status === "complete");
  if (finished) return { ...finished.receipt, repeated: true };
  if (!dry_run) journal.append({ type: "start", run, scope: scope.id, at }, (es) => !es.some((e) => e.type === "start" && e.run === run));
  const results = [];
  for (const [name, fn] of steps) {
    // Gives a stop signal the chance to arrive.
    await new Promise((r) => { setImmediate(r); });
    if (signal?.aborted) return { ...receipt("interrupted", results), repeated: false };
    const work = () => {
      const entries = log(), done = dry_run ? null : entries.find((e) => e.type === "step" && e.run === run && e.name === name && e.result.status !== "failed");
      if (done) return done.result;
      const last = entries.findLast((e) => e.type === "step" && e.scope === scope.id && e.name === name && e.result.status === "done")?.result ?? null;
      let result;
      // A step that cannot run does not stop the others. It is tried again the next time. A message could hold text of
      // an input, so only its kind is written down.
      try { result = fn({ dry_run, last }); } catch (e) { result = { status: "failed", ...(e instanceof DsiError ? { kind: e.kind, code: e.code } : { kind: "internal", code: "unexpected_error", error: e?.name ?? "unknown" }) }; }
      if (!dry_run) journal.append({ type: "step", run, scope: scope.id, name, result });
      return result;
    };
    results.push({ name, ...(dry_run ? work() : withLock(path.join(dir, "run.lockdb"), work)) });
  }
  const out = receipt(results.some((r) => r.status === "failed") ? "incomplete" : "complete", results);
  if (!dry_run) journal.append({ type: "finish", receipt: out }, (es) => !es.some((e) => e.type === "finish" && e.receipt.digest === out.digest));
  return { ...out, repeated: false };
}
