// Bounded state of what is known, and the read at a past time.
//
// A slot is one effective time of one provider. It keeps every revision with
// the time that revision became known, so `contentAt(slot, K)` answers as of K.
// Everything held is plain JSON plus one cached integer, so a snapshot is exact.
import { factDigest, fixed, recordDigest, subjectKey, time } from "./observation.mjs";

export const LIMITS = Object.freeze({ slots: 128, scan: 64, revisions: 16, side: 128, sources: 16, providers: 32, networks: 32, heads: 512, reorgs: 32 });
const cap = (list, n) => { if (list.length > n) list.splice(0, list.length - n); };
/** The same, and remembers how far back something was dropped. A recomputed verdict that needs it says so. */
const drop = (owner, name, n, by) => { for (const list = owner[name]; list.length > n;) owner.lost[name] = Math.max(owner.lost[name] ?? -Infinity, list.shift()[by]); };
const ref = (r, digest) => ({ id: r.id, digest });

export const newState = () => ({ subjects: new Map(), networks: new Map() });

/** Last delivery per tick. Decisions fall on tick boundaries, so one time per tick answers every question asked. */
function deliver(list, known, tick_ms) {
  if (list.length && Math.ceil(list.at(-1) / tick_ms) === Math.ceil(known / tick_ms)) list[list.length - 1] = known;
  else { list.push(known); cap(list, LIMITS.slots); }
}
function content(r, digest) {
  const c = {
    ...ref(r, digest), fact: factDigest(r), known: time(r.first_known_at), collected: time(r.collected_at), rev: r.revision, status: r.status, value: r.value,
    unit: r.unit, upstream: r.upstream, decimals: r.decimals, complete_ppm: r.completeness ? Math.floor((r.completeness.received * 1e6) / r.completeness.expected) : null,
    schema: r.schema_revision, model: r.model_revision, protocol: r.protocol, reason: r.correction_reason,
    block: r.block && { number: r.block.number, hash: r.block.hash, time: time(r.block.time) }, finality: [[time(r.first_known_at), r.finality]],
  };
  return hydrate(c);
}
function hydrate(c) { Object.defineProperty(c, "n", { value: c.value === null ? null : fixed(c.value), enumerable: false }); return c; }

/** Index of the last slot with effective time <= t, or -1. */
export function lastSlot(slots, t) {
  let i = slots.length - 1;
  while (i >= 0 && slots[i].eff > t) i--;
  return i;
}
/** The newest revision that was known at K, or null. */
export function contentAt(slot, K) {
  let best = null;
  for (const c of slot.revs) if (c.known <= K && (best === null || c.rev > best.rev)) best = c;
  return best;
}
export const finalityAt = (c, K) => c.finality.findLast(([known]) => known <= K)?.[1] ?? "unknown";

/**
 * Adds one record. Records must come in order of first_known_at. Returns
 * { result, subject?, network?, eff?, id } so the engine can find explanations
 * that rest on it. `skew_ms`: a reading dated later than its own collection by
 * more than this is a clock error; it is kept as evidence and never as a value.
 */
export function applyRecord(state, r, { skew_ms, max_subjects, tick_ms }, digest = recordDigest(r)) {
  const known = time(r.first_known_at), eff = time(r.effective_at), net = state.networks.get(r.network) ?? { sources: {}, reorgs: [], deliveries: {} };
  if (!state.networks.has(r.network) && state.networks.size >= LIMITS.networks) return { result: "refused", reason: "too_many_networks" };
  if (r.type === "chain") { const out = applyChain(net, r, { digest, known, eff, tick_ms }); if (out.result !== "refused") state.networks.set(r.network, net); return out; }
  const key = subjectKey(r);
  let S = state.subjects.get(key);
  if (!S) {
    if (state.subjects.size >= max_subjects) return { result: "refused", reason: "too_many_subjects" };
    state.subjects.set(key, S = { key, network: r.network, subject: r.subject, metric: r.metric, providers: {}, last_valid: null, recent: [], dropped: false });
  }
  let P = S.providers[r.provider];
  if (!P) {
    if (Object.keys(S.providers).length >= LIMITS.providers) return { result: "refused", reason: "too_many_providers" };
    P = S.providers[r.provider] = { slots: [], suspects: [], repeats: [], conflicts: [], outside: [], lost: {} };
  }
  state.networks.set(r.network, net);
  const out = { result: "applied", subject: key, eff, id: r.id };
  if (r.status !== "missing" && r.status !== "unavailable") deliver(net.deliveries[r.provider] ??= [], known, tick_ms);
  if (eff > time(r.collected_at) + skew_ms) { P.suspects.push({ ...ref(r, digest), known, eff }); drop(P, "suspects", LIMITS.side, "known"); return { ...out, result: "suspect_time" }; }
  const i = lastSlot(P.slots, eff), at = P.slots[i];
  if (at?.eff !== eff) {
    if (i < 0 && P.slots.length >= LIMITS.slots) { P.outside.push({ ...ref(r, digest), known, eff, rev: r.revision }); drop(P, "outside", LIMITS.side, "known"); return { ...out, result: "outside_history" }; }
    P.slots.splice(i + 1, 0, { eff, revs: [content(r, digest)] });
    drop(P, "slots", LIMITS.slots, "eff");
    return r.revision > 0 ? { ...out, result: "correction" } : out;
  }
  const c = content(r, digest), same = at.revs.find((x) => x.rev === c.rev);
  if (same) {
    if (same.fact !== c.fact) { P.conflicts.push({ known, eff, rev: c.rev, a: ref(same, same.digest), b: ref(r, digest) }); drop(P, "conflicts", LIMITS.side, "known"); return { ...out, result: "conflict" }; }
    const f = c.finality[0];
    if (finalityAt(same, Infinity) !== f[1]) { same.finality.push(f); cap(same.finality, 4); return { ...out, result: "finality" }; }
    P.repeats.push({ ...ref(r, digest), known, eff, first: same.known, height: r.block?.number ?? null }); drop(P, "repeats", LIMITS.side, "known");
    return { ...out, result: "repeat" };
  }
  if (at.revs.length >= LIMITS.revisions) return { ...out, result: "refused", reason: "too_many_revisions" };
  at.revs.push(c);
  return { ...out, result: "correction" };
}

function applyChain(net, r, { digest, known, eff, tick_ms }) {
  const block = { number: r.block.number, hash: r.block.hash, time: time(r.block.time) }, out = { result: "applied", network: r.network, id: r.id, eff };
  if (r.event === "reorg") {
    if (net.reorgs.some((x) => x.digest === digest)) return { ...out, result: "repeat" };
    net.reorgs.push({ ...ref(r, digest), known, eff, source: r.source, upstream: r.upstream, basis: r.basis, ancestor: r.ancestor, block, orphaned: r.orphaned });
    // Limited per source and basis, so one noisy source cannot push out what another one proved.
    const mine = net.reorgs.filter((x) => x.source === r.source && x.basis === r.basis);
    if (mine.length > LIMITS.reorgs) net.reorgs.splice(net.reorgs.indexOf(mine[0]), 1);
    return { ...out, result: "reorg", orphaned: r.orphaned };
  }
  let s = net.sources[r.source];
  if (!s) {
    if (Object.keys(net.sources).length >= LIMITS.sources) return { result: "refused", reason: "too_many_sources" };
    s = net.sources[r.source] = { head: [], finalized: [], claims: [], lost: {} };
  }
  // Which upstream the source names, kept when it changes.
  if (!s.claims.length || s.claims.at(-1).upstream !== r.upstream) { s.claims.push({ known, upstream: r.upstream }); drop(s, "claims", LIMITS.heads, "known"); }
  const list = s[r.event], last = list.at(-1);
  // Polls that repeat the same block only move `seen`: that is how a stalled head differs from a silent source.
  if (last && last.block.hash === block.hash) { deliver(last.seen, known, tick_ms); return { ...out, result: "poll" }; }
  // `top` and `rise`: the greatest height so far and when it was reached. A chain advances only when that grows.
  const higher = !last || block.number > last.top;
  list.push({ ...ref(r, digest), known, eff, block, seen: [known], top: higher ? block.number : last.top, rise: higher ? known : last.rise }); drop(s, r.event, LIMITS.heads, "known");
  return out;
}

export function dehydrate(state) {
  return { subjects: [...state.subjects.values()], networks: [...state.networks].map(([id, n]) => ({ id, ...n })) };
}
export function rehydrate(data) {
  const s = newState();
  for (const x of data.subjects) { for (const p of Object.values(x.providers)) for (const slot of p.slots) slot.revs.forEach(hydrate); s.subjects.set(x.key, x); }
  for (const { id, ...n } of data.networks) s.networks.set(id, n);
  return s;
}
