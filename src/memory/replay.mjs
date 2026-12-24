// Replays past tasks with and without memory, as of their original date, and compares the diagnoses.
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

/** The simplest use of memory: name a cause only when exactly one current cause fits. A model can take this place. */
export const singleCause = async (_task, found) => (found && !found.ambiguous && found.hits.length ? found.hits[0].body.cause.id : null);

/**
 * tasks: [{ id, task_id, fingerprint, as_of, repo, base_sha, true_cause, answer: { patch_digest, post_fix_sha } }].
 * diagnose(task, found) returns a cause ID or null. It never receives true_cause or answer.
 */
export async function replayTasks({ memory, tasks, diagnose = singleCause }) {
  const rows = [];
  // Without these fields the answer cannot be left out or recognised, and the run would only look valid.
  for (const t of tasks) if (![t.id, t.task_id, t.repo, t.as_of, t.true_cause].every((x) => typeof x === "string" && x) || !/^[0-9a-f]{40}$/.test(t.base_sha) || !/^[0-9a-f]{64}$/.test(t.answer?.patch_digest) || !/^[0-9a-f]{40}$/.test(t.answer?.post_fix_sha)) fail("usage", "replay_task_malformed");
  for (const { true_cause, answer, ...task } of tasks) {
    const found = memory.lookup({ fingerprint: task.fingerprint, as_of: task.as_of, repo: task.repo, replay: { task_id: task.task_id, base_sha: task.base_sha } });
    const shown = JSON.stringify(found), leaked = [answer.patch_digest, answer.post_fix_sha].some((x) => shown.includes(x));
    const before = await diagnose(task, null), after = await diagnose(task, found);
    rows.push({ id: task.id, leaked, hits: found.hits.length, before: before === null ? "none" : before === true_cause ? "right" : "wrong", after: after === null ? "none" : after === true_cause ? "right" : "wrong" });
  }
  const count = (k, v) => rows.filter((r) => r[k] === v).length, sides = (k) => ({ right: count(k, "right"), wrong: count(k, "wrong"), none: count(k, "none") });
  const leaks = rows.filter((r) => r.leaked).length;
  return {
    schema: "dsi.memory-replay.v1", tasks: rows.length, task_digest: digest(tasks.map((t) => t.id)), without_memory: sides("before"), with_memory: sides("after"), leaks,
    better: rows.filter((r) => r.after === "right" && r.before !== "right").length, worse: rows.filter((r) => (r.before === "right" && r.after !== "right") || (r.before === "none" && r.after === "wrong")).length,
    // A run in which one answer was visible measures nothing.
    valid: leaks === 0 && rows.length > 0, rows,
  };
}
