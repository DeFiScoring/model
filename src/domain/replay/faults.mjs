// Deterministic fault rehearsal. `crawl` drives a paged source into a ledger
// through a seeded plan of faults, committing each page together with its
// checkpoint. `smallestFailure` reduces a failing plan to a minimal one.
import { shrinkList } from "./lib/prng.mjs";

export const FAULTS = Object.freeze(["timeout", "duplicate_page", "crash_before_commit", "lost_ack", "reordered_items"]);

/**
 * pages: item arrays. plan: [{ page, fault }]; each entry fires once, in order.
 * clock() returns the next known_at. Stops with a reason once retries run out.
 */
export function crawl(ledger, pages, { stream, plan = [], clock, maxRetries = 5, rng, crashAfter = 1 }) {
  const queue = new Map();
  for (const f of plan) (queue.get(f.page) ?? queue.set(f.page, []).get(f.page)).push(f.fault);
  const log = []; let rejected = 0;
  for (;;) {
    const n = ledger.checkpoint(stream) ?? 0;
    if (n >= pages.length) return { status: rejected ? "complete_with_rejects" : "complete", rejected, log };
    let tries = 0, done = false;
    while (!done) {
      if (tries++ > maxRetries) return { status: "stopped", reason: "retries_exhausted", at: n, log };
      const fault = queue.get(n)?.shift();
      log.push({ page: n, fault: fault ?? null });
      if (fault === "timeout") continue; // nothing arrived, so nothing is written
      const items = fault === "reordered_items" ? rng.shuffle(pages[n]) : pages[n];
      const msg = () => ({ attempt_id: `${stream}:${n}`, known_at: clock(), items, checkpoint: { stream, cursor: n + 1 } });
      if (fault === "crash_before_commit") { try { ledger.deliver({ ...msg(), interruptAfter: crashAfter }); } catch (e) { if (e.message !== "injected_interruption") throw e; } continue; }
      const r = ledger.deliver(msg());
      if (r.result === "refused") return { status: "stopped", reason: r.reason, at: n, log };
      rejected += r.counts.dead;
      if (fault === "duplicate_page" || fault === "lost_ack") ledger.deliver(msg());
      done = true;
    }
  }
}

/** Smallest plan (by removal) for which `fails(plan)` still holds. */
export const smallestFailure = (plan, fails) => (fails(plan) ? shrinkList(plan, fails) : null);
