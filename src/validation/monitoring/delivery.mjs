// Notices about ledger entries, sent only to inert in-memory sinks. There is no
// code here that can reach a person, a queue or a network address.
//
// A lost acknowledgement leaves the notice `unresolved`. It is never counted as
// delivered or as failed, and a retry reuses the same key.
import { digest } from "../kernel/canonical.mjs";

const INERT = new WeakSet();
/** script: one result per attempt: "ack", "reject", "lost_ack" (received, no answer) or "drop" (not received). The last one repeats. */
export function inertSink(script = ["ack"]) {
  const received = new Map(); let attempts = 0;
  const sink = Object.freeze({
    receive(key, notice) {
      const r = script[Math.min(attempts++, script.length - 1)];
      if (r === "reject") return "reject";
      if (r === "drop") return null;
      received.set(key, notice); // same key, same notice: received once
      return r === "ack" ? "ack" : null;
    },
    received: () => [...received.values()], attempts: () => attempts,
  });
  INERT.add(sink); return sink;
}
/** One key per ledger entry: an alert that is raised again after a correction is a new notice. */
export const noticeKey = (rule, entry) => digest([rule.tenant, rule.subject, rule.id, entry.entry, entry.event, entry.known_at, entry.of ?? digest(entry.detail)]);

/** Sends each entry once. Returns the outbox: key -> { notice, state, attempts }. */
export function deliver(rule, entries, sink, { outbox = new Map(), max_attempts = 3 } = {}) {
  if (!INERT.has(sink)) throw new TypeError("only an inert sink is allowed");
  entries.forEach((e, n) => {
    const key = noticeKey(rule, e), row = outbox.get(key) ?? { notice: { key, kind: { recorded: "alert", amended: "update", retracted: "correction" }[e.entry], event: e.event, rule: rule.id, tenant: rule.tenant }, state: "pending", attempts: 0 };
    outbox.set(key, row);
    // Once something newer about this event was sent, an old notice would arrive out of order. It stays as it is.
    const overtaken = entries.slice(n + 1).some((x) => x.event === e.event && x.known_at !== e.known_at && (outbox.get(noticeKey(rule, x))?.attempts ?? 0) > 0);
    while (!overtaken && ["pending", "unresolved"].includes(row.state) && row.attempts < max_attempts) { row.attempts++; const a = sink.receive(key, row.notice); if (a === "ack") row.state = "delivered"; else if (a === "reject" && row.state === "pending") row.state = "rejected"; else row.state = "unresolved"; } // a later refusal does not undo an unanswered attempt
  });
  return outbox;
}
export function deliverySummary(outbox) {
  const n = { delivered: 0, rejected: 0, unresolved: 0, pending: 0 };
  for (const r of outbox.values()) n[r.state]++;
  return { ...n, total: outbox.size, complete: n.delivered === outbox.size };
}
