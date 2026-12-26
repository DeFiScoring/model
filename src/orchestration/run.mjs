// Runs one scoped task through deterministic tools, one writer and two separate reviewers.
// The steps are functions that the caller supplies. This file decides order, identity and what each step may see.
import { canonical } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { leaseWhenFree } from "./queue.mjs";

const freeze = (v) => { if (v && typeof v === "object") { Object.values(v).forEach(freeze); Object.freeze(v); } return v; };
const copy = (v) => freeze(JSON.parse(canonical(v)));

/**
 * @param steps {
 *   tools:   [{ id, run(context) → { resolved, facts } }]  deterministic, tried first
 *   write:   async (context) → candidate                    called only when the tools did not resolve the task
 *   verify:  async (context) → { decision, receipt }
 *   security: async (context) → { decision }
 * }
 * @param waitMs wait this long for a busy worktree, in order. 0 refuses at once.
 * @param stopped () → null or a code, for example from the authority: () => (meta().halted ? "halted" : null)
 * @returns { task, specialist_called, facts }
 */
export async function runTask({ store, id, writer, worktree, ttlMs = 60000, waitMs = 0, signal, stopped = () => null, steps, clock }) {
  for (const s of ["verify", "security"]) if (typeof steps[s] !== "function") fail("unavailable", "reviewer_missing", s);
  if (steps.verify === steps.write || steps.security === steps.write || steps.verify === steps.security) fail("refused", "reviewers_must_be_separate");
  // After a crash the task still belongs to the worker that died. When its lease is over it goes back to the queue here.
  store.sweep(clock());
  const task = store.get(id);
  if (task.mode !== "write") fail("usage", "write_task_required");
  if (task.state === "scoped") {
    const want = { worktree, actor: writer, ttlMs }, halt = stopped();
    if (halt) fail("refused", halt);
    const { fencing_token: token } = waitMs ? await leaseWhenFree(store, id, { ...want, waitMs, clock, signal, stopped }) : store.lease(id, want, clock());
    store.start(id, writer, clock(), token);
    try {
      const facts = [];
      let candidate = null;
      for (const tool of steps.tools ?? []) {
        const r = await tool.run(freeze({ task: copy(task), facts: copy(facts) }));
        facts.push({ tool: tool.id, ...copy(r.facts ?? {}) });
        if (r.resolved) { candidate = r.resolved; break; }
      }
      const called = candidate === null;
      if (called) {
        if (typeof steps.write !== "function") fail("abstained", "no_specialist");
        candidate = await steps.write(freeze({
          task: copy(task), facts: copy(facts),
          checkpoint: (step, digest) => store.checkpoint(id, writer, token, { step, state_digest: digest }, clock()),
          /** Runs a write at most once, also across restarts. */
          effect: async (key, input, act) => {
            const e = store.beginEffect(id, writer, token, key, input, clock());
            return e.run ? store.completeEffect(id, writer, token, key, (await act()) ?? null, clock()) : e.result;
          },
        }));
        if (candidate === null || candidate === undefined) fail("abstained", "no_candidate");
      }
      const late = stopped(); if (late) fail("refused", late);
      store.submit(id, writer, token, candidate, clock(), { facts, specialist_called: called });
    } catch (e) {
      // A failed attempt gives the lease back. When the lease is already lost there is nothing to give back.
      try { store.release(id, writer, token, clock()); } catch (inner) { if (!(inner instanceof DsiError)) throw inner; }
      throw e;
    }
  }
  if (!store.candidate(id)) fail("refused", "wrong_state", store.get(id).state);
  const done = new Set(store.reviews(id).map((r) => r.kind));
  for (const [kind, step] of [["verification", steps.verify], ["security", steps.security]]) {
    if (done.has(kind) || store.get(id).state !== "running") continue;
    const halt = stopped(); if (halt) fail("refused", halt);
    // Each reviewer gets its own frozen copy and no result of the other reviewer.
    const sealed = store.candidate(id);
    store.review(id, kind, await step(freeze({ task: copy(store.get(id)), candidate: copy(sealed.body), digest: sealed.digest, facts: copy(sealed.context.facts) })), clock());
  }
  return { task: store.get(id), ...store.candidate(id).context };
}
