// Independent references for chain replacement and for revised observations.
import { compare } from "../../../src/lib/canonical.mjs";

/**
 * Compares the headers we hold with the chain a source serves now, height by
 * height, up to and including the incoming header. A height that the source no
 * longer has also counts: the source head moved down.
 */
export function forkState({ stored, source, head, finalized }) {
  let first = null, ancestor = null;
  for (const h of stored) {
    const now = h.number > head ? null : source(h.number);
    if (h.number <= head && !now) return { kind: "unknown", reason: "source_has_no_header", at: h.number };
    if (now && now.hash === h.hash) { if (first !== null) return { kind: "unknown", reason: "source_contradicts_itself", at: h.number }; ancestor = h.number; } else first ??= h.number;
  }
  if (first === null) return { kind: "same", ancestor };
  if (ancestor === null) return { kind: "unknown", reason: "older_than_held", at: stored[0].number };
  return { kind: first <= finalized ? "finalized_replaced" : "replaced", ancestor, first_replaced: first };
}

/**
 * The value in force at a time, from deliveries { value, known, revision }.
 * With a source revision the answer does not depend on delivery order.
 * Without one, some histories have two readings and the answer is ambiguous:
 * a value that returns after a change (a real reversal, or an old page that
 * arrived late), and two values that became known at the same time.
 */
export function current(deliveries, by) {
  const seen = deliveries.filter((d) => d.known <= by), numbered = seen.filter((d) => d.revision !== undefined);
  if (!seen.length) return { status: "missing" };
  const distinct = [...new Set(seen.map((d) => d.value))].sort(compare);
  if (numbered.length === seen.length) {
    const top = numbered.reduce((a, d) => Math.max(a, d.revision), 0), values = new Set(numbered.filter((d) => d.revision === top).map((d) => d.value));
    return values.size > 1 ? { status: "conflict" } : { status: "known", value: [...values][0] };
  }
  if (distinct.length === 1) return { status: "known", value: distinct[0] };
  const at = new Map();
  for (const d of seen) at.set(d.known, (at.get(d.known) ?? new Set()).add(d.value));
  const steps = [...at].sort((a, b) => a[0] - b[0]).map(([, v]) => v), order = steps.map((v) => [...v][0]).filter((v, i, a) => i === 0 || v !== a[i - 1]);
  // Numbered and unnumbered deliveries cannot be put in one order.
  if (numbered.length || steps.some((v) => v.size > 1) || new Set(order).size !== order.length) return { status: "ambiguous", readings: distinct };
  return { status: "known", value: order.at(-1) };
}
