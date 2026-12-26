// Getting back to a correct state: which chain an endpoint really serves, how
// to go on after an outage, what a set of partial backfills adds up to, what an
// indexer changed in its past, and which claims lose their evidence.
// Nothing here contacts a provider. Every input is a recorded answer.
import { canonical, compare } from "../replay/lib/canonical.mjs";
import { completeness, eventKey } from "./history.mjs";
import { network } from "./profiles.mjs";

const need = (ok, why) => { if (!ok) throw new TypeError(why); }, pos = (n) => Number.isSafeInteger(n) && n >= 0, word = (x) => typeof x === "string" && x.length > 0;
const known = (id) => { const n = network(id); if (n.replay === "unsupported") throw new RangeError("unsupported_network"); return n; };

/**
 * Is this endpoint the network that its label says? recorded and answered: { chain_id, blocks: [{ position, hash }] }.
 * A chain ID alone proves little: a fork or a test copy can keep it. Shared final blocks decide.
 *   same             the ID agrees, and so does the newest final block that we recorded
 *   other_history    the ID agrees and a final block does not
 *   other_network    another ID
 *   unproven         the newest recorded block was not answered. Older ones prove little: a fork shares them, and always the first one.
 */
export function confirmNetwork(id, recorded, answered) {
  known(id); need(word(recorded?.chain_id) && word(answered?.chain_id), "chain_id_required"); const want = new Map(recorded.blocks.map((b) => { need(pos(b.position) && word(b.hash), "bad_block"); return [b.position, b.hash]; })); need(want.size === recorded.blocks.length, "block_listed_twice");
  const agree = [], differ = []; for (const b of answered.blocks) { need(pos(b.position) && word(b.hash), "bad_block"); if (want.has(b.position)) (want.get(b.position) === b.hash ? agree : differ).push(b.position); }
  const by = (a, b) => a - b, state = recorded.chain_id !== answered.chain_id ? "other_network" : differ.length ? "other_history" : agree.length && agree.includes(Math.max(...want.keys())) ? "same" : "unproven";
  return { network: id, state, usable: state === "same", agree: agree.sort(by), differ: differ.sort(by) };
}

/**
 * How to go on after an outage. stored: { finalized: { position, hash }, head: { position, hash } }.
 * provider: { oldest, head, at_finalized, at_head }: the range it still has, and its hashes at our two positions (null when it has none).
 *   conflict          it contradicts our final block. Stop and ask a person.
 *   provider_behind   it has not reached our final block, so it cannot confirm anything
 *   needs_archive     it no longer has the blocks from our final block on
 *   unconfirmed       it has the block and gave no hash for it
 *   rewind            our head was replaced. Go back to the final block and read from there.
 *   continue          our head still stands
 */
export function resumePlan(id, stored, provider, { page }) {
  known(id); need([stored.finalized, stored.head].every((b) => pos(b?.position) && word(b.hash)) && stored.head.position >= stored.finalized.position, "bad_stored_state"); need(pos(provider.oldest) && pos(provider.head) && provider.oldest <= provider.head, "bad_provider_range"); need(Number.isSafeInteger(page) && page > 0, "page_required");
  const { finalized: f, head: h } = stored, stop = (state) => ({ network: id, state, from: null, to: null, pages: 0, orphan_after: null });
  if (provider.at_finalized !== null && provider.at_finalized !== f.hash) return stop("conflict"); if (provider.head < f.position) return stop("provider_behind"); if (provider.oldest > f.position) return stop("needs_archive"); if (provider.at_finalized === null) return stop("unconfirmed");
  // A provider that is behind our head has not replaced it. It cannot confirm it either, so nothing is kept above the final block.
  const stands = provider.head >= h.position && provider.at_head === h.hash, base = stands ? h.position : f.position, from = base + 1, count = Math.max(0, provider.head - base);
  return { network: id, state: stands ? "continue" : "rewind", from: count ? from : null, to: count ? provider.head : null, pages: Math.ceil(count / page), orphan_after: stands ? null : f.position };
}

/**
 * Partial backfills as one range. parts: [{ source, headers, bodies }] as in completeness().
 * `usable_to` is the end of the unbroken, complete part that starts at `from`. A later complete part
 * behind a gap is counted and is not usable: what is missing before it could change every total.
 */
export function joinBackfill({ network: id, from, to, parts, retained_from }) {
  const held = new Map(), conflicts = new Map(), bodies = new Set();
  for (const p of parts) { need(word(p.source), "source_required"); for (const h of p.headers) { need(pos(h.position) && word(h.hash) && word(h.parent), "bad_header"); const at = held.get(h.position) ?? held.set(h.position, new Map()).get(h.position), old = at.get(h.hash); if (old && (old.header.parent !== h.parent || (old.header.parent_position ?? null) !== (h.parent_position ?? null))) conflicts.set(h.position, true); if (old) old.sources.add(p.source); else at.set(h.hash, { header: h, sources: new Set([p.source]) }); if (at.size > 1) conflicts.set(h.position, true); } for (const b of p.bodies) bodies.add(b); }
  const disputed = [...conflicts.keys()].sort((a, b) => a - b).map((position) => ({ position, claims: [...held.get(position)].map(([hash, x]) => ({ hash, sources: [...x.sources].sort(compare) })).sort((a, b) => compare(a.hash, b.hash)) }));
  if (disputed.length) return { network: id, state: "disputed", usable_to: null, disputed, ranges: null };
  const c = completeness({ network: id, from, to, headers: [...held.values()].map((at) => [...at.values()][0].header), bodies: [...bodies], retained_from }), broken = Math.min(Infinity, ...c.broken.map((b) => b.position)); let end = null;
  for (const r of c.ranges) { if (!["complete", "skipped"].includes(r.kind)) break; end = Math.min(r.to, broken - 1); if (end < r.to) break; }
  return { network: id, state: c.state, usable_to: end !== null && end >= from ? end : null, disputed, ranges: c.ranges };
}

/**
 * What an indexer changed between two reads. before, after: { indexed_to, rows }. finalized: our final position then.
 * canonicalAt(position) gives our hash now, or null when it is not known.
 *   rewrote_final_history   a row of a final block changed, vanished or appeared. The first read was wrong, or this one is.
 *   corrected               only rows above our final position changed, or the block they name was orphaned
 *   went_back               it now covers less than before
 *   extended, unchanged
 */
export function indexerRevision({ network: id, before, after, finalized, fields, canonicalAt }) {
  known(id); need(pos(before.indexed_to) && pos(after.indexed_to) && pos(finalized), "positions_required"); need(Array.isArray(fields) && fields.length > 0, "fields_required");
  const index = (read) => { const m = new Map(); for (const r of read.rows) { if (r.network !== undefined && r.network !== id) throw new RangeError("wrong_chain"); need(pos(r.position), "bad_position"); const k = eventKey(id, r); if (m.has(k)) throw new RangeError("row_repeated"); m.set(k, { row: r, content: canonical([r.position, ...fields.map((f) => { if (r[f] === undefined) throw new TypeError(`field_missing:${f}`); return r[f]; })]) }); } return m; };
  const a = index(before), b = index(after), seen = Math.min(before.indexed_to, after.indexed_to), changes = [];
  const note = (kind, k, row) => { if (row.position > seen) return; const ours = canonicalAt(row.position), orphan = ours !== null && ours !== row.block_hash; changes.push({ kind, event: k, position: row.position, final: row.position <= finalized, block: ours === null ? "unknown" : orphan ? "orphaned" : "canonical" }); };
  for (const [k, x] of a) if (!b.has(k)) note("vanished", k, x.row); else if (b.get(k).content !== x.content) note("altered", k, x.row); for (const [k, x] of b) if (!a.has(k)) note("appeared", k, x.row);
  changes.sort((x, y) => x.position - y.position || compare(x.event, y.event));
  // Removing a row of an orphaned block is a repair at any height, and adding one is an error.
  const repair = (c) => c.kind === "vanished" && c.block === "orphaned", bad = changes.filter((c) => !repair(c) && (c.final || (c.kind === "appeared" && c.block === "orphaned")));
  return { network: id, state: bad.length ? "rewrote_final_history" : changes.length ? "corrected" : after.indexed_to < before.indexed_to ? "went_back" : after.indexed_to > before.indexed_to ? "extended" : "unchanged", compared_to: seen, needs_person: bad.length > 0, changes };
}

/**
 * Which claims still hold. claims: [{ id, evidence: [{ network, block_hash }] }].
 * supports(network, block_hash) is the answer of a fleet or a replay. A claim holds only while every
 * block behind it does, and it is only as final as the weakest of them.
 */
export function claimSupport(claims, supports) {
  need(new Set(claims.map((c) => c.id)).size === claims.length, "claim_listed_twice");
  return claims.map((c) => {
    need(Array.isArray(c.evidence), "evidence_required"); if (!c.evidence.length) return { id: c.id, state: "withdrawn", finality: null, reasons: ["no_evidence"] };
    const answers = c.evidence.map((e) => { need(word(e.network) && word(e.block_hash), "bad_evidence"); return supports(e.network, e.block_hash); }), lost = [...new Set(answers.filter((x) => x.supported !== true).map((x) => x.reason ?? "unsupported"))].sort(compare);
    return lost.length ? { id: c.id, state: "withdrawn", finality: null, reasons: lost } : { id: c.id, state: "current", finality: answers.every((x) => x.finality === "finalized") ? "finalized" : "observed", reasons: [] };
  });
}
