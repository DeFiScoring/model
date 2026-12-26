// What a range of history contains, and whether an indexer's rows match it.
// Silence is never read as "nothing happened".
import { canonical, compare } from "../replay/lib/canonical.mjs";
import { network } from "./profiles.mjs";
import { classifySlots } from "./replay.mjs";

/** One name for one event. The network is part of it, so equal hashes on two networks stay apart. */
export function eventKey(id, event) {
  const n = network(id); if (n.replay === "unsupported") throw new RangeError("unsupported_network");
  return JSON.stringify([id, ...n.event_identity.map((k) => { const v = event[k]; if (k === "inner_index" ? v !== null && !Number.isSafeInteger(v) : k === "block_hash" ? typeof v !== "string" || !v : !Number.isSafeInteger(v) || v < 0) throw new TypeError(`event_identity:${k}`); return v; })]);
}
const FIELDS = ["tx_index", "log_index", "instruction_index", "inner_index", "output_index"];
/** Order inside one network: position, then place in the block. There is no order between networks. */
export function compareEvents(a, b) {
  if (a.network !== b.network) throw new RangeError("no_order_between_networks");
  if (a.position !== b.position) return a.position - b.position;
  if (a.block_hash !== b.block_hash) throw new RangeError("two_blocks_at_one_position");
  for (const f of FIELDS) { const x = a[f] ?? -1, y = b[f] ?? -1; if (x !== y) return x - y; } // an outer instruction comes before its inner ones
  return 0;
}

/**
 * headers: [{ position, hash, parent, parent_position? }] of one branch, bodies: hashes with a complete event set,
 * retained_from: the lowest position that the source says it still has.
 * Each position is complete, header_only, skipped, missing, or pruned.
 */
export function completeness({ network: id, from, to, headers, bodies, retained_from = 0 }) {
  const n = network(id); if (n.replay === "unsupported") throw new RangeError("unsupported_network");
  if (![from, to, retained_from].every((x) => Number.isSafeInteger(x) && x >= 0) || to < from) throw new TypeError("bad_range");
  const by = new Map(), have = new Set(bodies), broken = [];
  for (const h of headers) { if (by.has(h.position) && by.get(h.position).hash !== h.hash) throw new RangeError("two_branches"); by.set(h.position, h); }
  const sorted = [...by.values()].sort((a, b) => a.position - b.position), slots = n.position === "slot" ? classifySlots(sorted.map((h) => ({ slot: h.position, parent_slot: h.parent_position })), from, to) : null;
  for (const h of sorted) { const p = by.get(h.parent_position ?? h.position - 1); if (p && p.hash !== h.parent) broken.push({ position: h.position, expected_parent: h.parent, held: p.hash }); }
  const kind = (p) => (by.has(p) ? (have.has(by.get(p).hash) ? "complete" : "header_only") : slots?.[p] === "skipped" ? "skipped" : p < retained_from ? "pruned" : "missing");
  const ranges = [], counts = { complete: 0, header_only: 0, skipped: 0, missing: 0, pruned: 0 };
  for (let p = from; p <= to; p++) { const k = kind(p); counts[k]++; if (ranges.at(-1)?.kind === k) ranges.at(-1).to = p; else ranges.push({ kind: k, from: p, to: p }); }
  return { network: id, state: broken.length ? "broken_link" : counts.missing + counts.header_only ? "gap" : counts.pruned ? "pruned" : "complete", counts, ranges, broken };
}

/**
 * blocks: [{ position, hash, events: [{ ...identity, ...content }] }], our canonical blocks with complete events.
 * rows: the indexer's rows, each { position, block_hash, ...identity, ...content }. indexed_to: how far it says it is.
 * `fields` names the content that must match. Rows above our tip cannot be judged.
 */
export function compareIndexer({ network: id, blocks, rows, indexed_to, fields }) {
  if (!blocks.length) throw new RangeError("no_canonical_blocks"); if (!Array.isArray(fields) || !fields.length) throw new TypeError("fields_required"); if (!Number.isSafeInteger(indexed_to)) throw new TypeError("indexed_to_required");
  const content = (e) => canonical(fields.map((f) => { if (e[f] === undefined) throw new TypeError(`field_missing:${f}`); return e[f]; }));
  const first = Math.min(...blocks.map((b) => b.position)), last = Math.max(...blocks.map((b) => b.position)), at = new Map(blocks.map((b) => [b.position, b.hash])), want = new Map();
  if (at.size !== blocks.length) throw new RangeError("two_branches");
  for (const b of blocks) for (const e of b.events) { const k = eventKey(id, { ...e, block_hash: b.hash }); if (want.has(k)) throw new RangeError("canonical_event_repeated"); want.set(k, { position: b.position, content: content(e) }); }
  const out = { missing: [], orphaned: [], invented: [], altered: [], repeated: [], unjudged: 0, above_watermark: 0 }, got = new Set();
  for (const r of rows) {
    if (r.network !== undefined && r.network !== id) throw new RangeError("wrong_chain");
    const k = eventKey(id, r); if (r.position > indexed_to) out.above_watermark++;
    if (r.position < first || r.position > last || !at.has(r.position)) { out.unjudged++; continue; }
    if (got.has(k)) out.repeated.push(k); got.add(k);
    if (at.get(r.position) !== r.block_hash) out.orphaned.push(k); else if (!want.has(k)) out.invented.push(k); else if (want.get(k).content !== content(r) || want.get(k).position !== r.position) out.altered.push(k);
  }
  for (const [k, e] of want) if (e.position <= indexed_to && !got.has(k)) out.missing.push(k);
  for (const k of ["missing", "orphaned", "invented", "altered", "repeated"]) out[k].sort(compare);
  const wrong = out.missing.length + out.orphaned.length + out.invented.length + out.altered.length + out.repeated.length;
  return { network: id, state: wrong ? "inconsistent" : indexed_to < last ? "behind" : "consistent", judged: { from: first, to: Math.min(last, indexed_to) }, ...out };
}
