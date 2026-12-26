// A lock-and-mint bridge as a ledger of messages. See METHODS["bridge-ledger"].
//   lock on the source, mint on the destination: one message
//   burn on the destination, release on the source: one message
// Tokens on the destination are worth what is locked behind them, and a lock
// that is not final yet can still disappear.
import { FixedError } from "../../lending/fixed.mjs";
import { compare } from "../../replay/lib/canonical.mjs";

const PAIR = { mint: "lock", release: "burn" }, FIRST = new Set(["lock", "burn"]);
/** events: [{ kind, message_id, amount: bigint, final: boolean }] in any order. The same event twice counts once. */
export function reconcile(events) {
  const by = new Map(), faults = [], sum = { lock: 0n, mint: 0n, burn: 0n, release: 0n };
  for (const e of events) {
    if ((!FIRST.has(e.kind) && !Object.hasOwn(PAIR, e.kind)) || typeof e.message_id !== "string" || !e.message_id || typeof e.amount !== "bigint" || e.amount <= 0n || typeof e.final !== "boolean") throw new FixedError("bad_bridge_event");
    const k = JSON.stringify([e.kind, e.message_id]), old = by.get(k);
    if (old && old.amount !== e.amount) { faults.push({ fault: "message_with_two_amounts", kind: e.kind, message_id: e.message_id }); continue; }
    if (old) { old.final ||= e.final; continue; }
    by.set(k, { ...e }); sum[e.kind] += e.amount;
  }
  let in_flight = 0n, owed = 0n, at_risk = 0n, unbacked = 0n;
  for (const e of by.values()) {
    if (FIRST.has(e.kind)) { const second = by.get(JSON.stringify([e.kind === "lock" ? "mint" : "release", e.message_id])); if (!second) { if (e.kind === "lock") in_flight += e.amount; else owed += e.amount; } else if (!e.final) at_risk += second.amount; continue; }
    const first = by.get(JSON.stringify([PAIR[e.kind], e.message_id]));
    if (!first) { faults.push({ fault: `${e.kind}_without_${PAIR[e.kind]}`, message_id: e.message_id }); unbacked += e.amount; } else if (first.amount !== e.amount) { faults.push({ fault: "amounts_differ", message_id: e.message_id }); if (e.amount > first.amount) unbacked += e.amount - first.amount; }
  }
  const locked = sum.lock - sum.release, claims = sum.mint - sum.burn;
  faults.sort((a, b) => compare(a.fault, b.fault) || compare(a.message_id, b.message_id));
  // Without faults: locked = claims + in flight + owed.
  return { state: faults.length ? "faulty" : "consistent", locked, claims, in_flight, owed, unbacked, paid_out_before_final: at_risk, covered: locked >= claims + in_flight + owed, faults };
}
