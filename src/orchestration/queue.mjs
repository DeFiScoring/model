// Waits in order for a worktree. The queue decides who asks first. Only lease() grants, in one transaction.
import { performance } from "node:perf_hooks";
import { setTimeout as sleep } from "node:timers/promises";
import { DsiError, fail } from "../lib/errors.mjs";

/** Refusals that end by themselves when another task finishes. Everything else is an answer. */
const WAIT_FOR = new Set(["worktree_is_leased", "worktree_is_awaited", "scope_has_a_writer", "no_free_slot", "token_reserve_exhausted"]);
export const PAUSE = Object.freeze({ first: 2, last: 100, hold: 3000 });
/** Milliseconds until the next look: longer for each task ahead and after each look without a change. */
export const pause = (ahead, looks) => Math.min(PAUSE.last, PAUSE.first * (1 + 2 * ahead) * 1.4 ** Math.min(looks, 20));

/**
 * @param clock () → UTC time for the store. The limit of the wait uses real time.
 * @param waitMs longest wait. After that: unavailable, wait_timed_out.
 * @param signal AbortSignal of the caller. A task that is canceled in the store ends the wait too.
 * @param stopped () → null, or a code such as "halted". Asked before every look and directly before the grant.
 * @param holdMs a waiter that crashed keeps its place this long at most.
 */
export async function leaseWhenFree(store, id, { worktree, actor, ttlMs, waitMs, clock, signal, stopped = () => null, holdMs = PAUSE.hold }) {
  if (!Number.isSafeInteger(waitMs) || waitMs < 0 || !Number.isSafeInteger(holdMs) || holdMs < 100) fail("usage", "bad_wait");
  const end = performance.now() + waitMs;
  const go = () => { const why = stopped(); if (why) fail("refused", why); if (signal?.aborted) fail("refused", "wait_canceled"); };
  const nap = async (time) => { try { await sleep(Math.max(0, Math.min(time, end - performance.now())), undefined, { signal }); } catch (e) { if (e.name !== "AbortError") throw e; } };
  const join = async () => {
    for (;;) {
      go();
      try { return store.enqueue(id, { worktree, actor, holdMs }, clock()); } catch (e) { if (e.code !== "store_is_busy") throw e; }
      if (performance.now() >= end) fail("unavailable", "wait_timed_out");
      await nap(1);
    }
  };
  let ticket = null, looks = 0, before = null;
  try {
    ticket = await join();
    let kept = performance.now();
    for (;;) {
      go();
      const seen = store.turn(id, { worktree, actor, ticket }, clock());
      if (!seen.refusal) {
        // Another process can still be faster. Then this one keeps its place.
        try { const lease = store.lease(id, { worktree, actor, ttlMs, ticket }, clock()); ticket = null; return lease; } catch (e) { if (!(e instanceof DsiError) || !WAIT_FOR.has(e.code)) throw e; }
      } else if (!WAIT_FOR.has(seen.refusal.code)) throw seen.refusal;
      if (performance.now() >= end) fail("unavailable", "wait_timed_out");
      if (performance.now() - kept > holdMs / 3) {
        // A place that ran out is lost. The task queues again at the end.
        if (!store.stay(ticket, holdMs, clock())) { ticket = null; ticket = await join(); }
        kept = performance.now();
      }
      looks = seen.ahead === before ? looks + 1 : 0; before = seen.ahead;
      await nap(pause(seen.ahead, looks));
    }
  } finally { if (ticket !== null) store.leave(ticket); }
}
