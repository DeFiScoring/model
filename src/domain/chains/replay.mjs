// Canonical history replay from an offline tape.
//
// The tape is a list of messages as a provider might deliver them: headers,
// log sets, head changes and finality marks, in any order, with repeats. The
// engine keeps every header it has seen, follows an explicit head (or most
// work), rewinds to a common ancestor and keeps orphans as history.
//
// A projection is served only when it rests on a contiguous hash-linked chain
// from the trusted start, and every block has a complete log set. Logs alone
// never prove canonical history. A conflict with finalized history halts the
// projection. There is no automatic way out of a halt.
import { canonical, digest } from "../replay/lib/canonical.mjs";
import { instant } from "../replay/lib/evidence.mjs";
import { network } from "./profiles.mjs";

export class ReplayError extends Error { constructor(code, detail) { super(code); this.code = code; this.detail = detail ?? null; } }

const CHECKPOINT = "dsi-replay-checkpoint/1";
const SEEN = ["observed_at", "source_generation"]; // when a source gave the message, and which version of that source
/** Every field of each message. An unknown one is refused: a value that is dropped in silence looks like one that was checked. */
const FIELDS = { header: ["position", "hash", "parent", "parent_position", "work", "effective_at", ...SEEN], logs: ["block_hash", "total", "items", ...SEEN], head: ["hash", "seq"], finalized: ["position", "hash"] };
const isTime = (x) => { try { return Number.isFinite(instant(x)); } catch { return false; } };
function checkFields(m, detail) {
  if (!Object.hasOwn(FIELDS, m.op)) throw new ReplayError("unknown_message", m.op);
  for (const k of Object.keys(m)) if (k !== "network" && k !== "op" && !FIELDS[m.op].includes(k)) throw new ReplayError("unknown_field", k);
  for (const k of ["effective_at", "observed_at"]) if (m[k] !== undefined && !isTime(m[k])) throw new ReplayError("bad_time", detail);
  if (m.source_generation !== undefined && !(typeof m.source_generation === "string" && m.source_generation)) throw new ReplayError("bad_source_generation", detail);
}
/** Only the given names that have a value, so an absent one stays absent. */
const given = (m, names) => Object.fromEntries(names.filter((k) => m[k] !== undefined).map((k) => [k, m[k]]));
const word = (x) => (x === null || x === undefined ? null : x.toString()), number = (x) => (x === null ? null : BigInt(x));

/**
 * Continue from a checkpoint. `expected` is the digest that was recorded apart
 * from the checkpoint when it was made. A checkpoint that only agrees with
 * itself proves nothing about who wrote it.
 */
export function restoreReplay(saved, { expected, network: id }) {
  if (saved?.schema !== CHECKPOINT) throw new ReplayError("unknown_checkpoint");
  const { digest: _digest, ...body } = saved;
  if (typeof expected !== "string" || digest(body) !== expected) throw new ReplayError("checkpoint_digest_mismatch");
  if (saved.network !== id) throw new ReplayError("wrong_chain", saved.network);
  return createReplay({ network: id, start: saved.start, maxRewind: saved.max_rewind }, structuredClone(saved.state));
}

export function createReplay({ network: id, start, maxRewind }, resume = null) {
  const profile = network(id);
  if (profile.replay === "unsupported") throw new ReplayError("unsupported_network", id);
  if (!Number.isSafeInteger(maxRewind) || maxRewind < 0) throw new ReplayError("max_rewind_required");
  const byWork = profile.regimes[0].kind === "work_depth";
  const headers = new Map([[start.hash, { position: start.position, hash: start.hash, parent: null, parent_position: null, total_work: BigInt(start.total_work ?? 0) }]]);
  const logs = new Map([[start.hash, { total: 0, items: [], seen: {} }]]);
  const children = new Map(), order = new Map(); // proof of work only: who builds on whom, and when we learned it
  const adopt = (h) => { order.set(h.hash, order.size); if (!children.has(h.parent)) children.set(h.parent, []); children.get(h.parent).push(h); };
  let chain = [headers.get(start.hash)]; // canonical path, ascending
  let finalized = { position: start.position, hash: start.hash };
  let wanted = start.hash, halted = null;
  const heads = new Map(), claimedByChild = new Map(); // announced head -> its seq or null; parent hash -> position its child expects
  let lastSeq = -1, stale = null; // why the wanted head may contradict finality: "marked" (announced before the latest mark) or "repeat"
  const orphans = new Map(), incidents = [], pending = []; // pending: finality marks not yet placed
  const stats = { duplicates: 0, ignored_heads: 0, rewinds: 0, max_rewind_seen: 0 };

  if (resume) {
    headers.clear(); logs.clear();
    for (const h of resume.headers) headers.set(h.hash, { ...h, work: number(h.work), total_work: number(h.total_work) });
    if (byWork) for (const h of headers.values()) adopt(h);
    for (const [hash, items, seen = {}] of resume.logs) logs.set(hash, { total: items.length, items, seen });
    for (const [k, v] of resume.heads) heads.set(k, v);
    for (const [k, v] of resume.claimed) claimedByChild.set(k, v);
    for (const [k, v] of resume.orphans) orphans.set(k, v);
    chain = resume.chain.map((h) => headers.get(h)); ({ finalized, wanted, halted, lastSeq, stale } = resume);
    incidents.push(...resume.incidents); pending.push(...resume.pending); Object.assign(stats, resume.stats);
  }

  const indexOf = (p) => { // canonical header at a position (binary search: slots can be sparse)
    let lo = 0, hi = chain.length - 1;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (chain[m].position === p) return m; if (chain[m].position < p) lo = m + 1; else hi = m - 1; }
    return -1;
  };
  const at = (p) => chain[indexOf(p)] ?? null;
  const halt = (reason, detail) => { halted ??= Object.freeze({ reason, ...detail }); };

  function follow() { // move the canonical path to `wanted` if it is fully linked
    const path = [];
    let h = headers.get(wanted);
    while (h && at(h.position)?.hash !== h.hash) { path.push(h); h = h.parent === null ? undefined : headers.get(h.parent); }
    if (!h) {
      const lowest = path.at(-1);
      if (lowest && lowest.parent_position <= start.position) halt("unknown_ancestor", { position: lowest.position });
      return; // otherwise a gap: status() reports it
    }
    const keep = indexOf(h.position) + 1; // the walk ended on the chain
    const dropped = chain.slice(keep);
    if (dropped.length && h.position < finalized.position && stale) { // finality outranks an older head: fall back to the finalized block, or stay put for a repeat
      wanted = stale === "repeat" ? chain.at(-1).hash : finalized.hash; stale = null; stats.ignored_heads++;
      if (wanted !== chain.at(-1).hash) follow();
      return;
    }
    if (dropped.length && h.position < finalized.position) return halt("finalized_conflict", { ancestor: h.position, finalized: finalized.position, orphan_would_be: dropped[0].hash });
    if (dropped.length > maxRewind) return halt("rewind_too_deep", { depth: dropped.length, max_rewind: maxRewind, ancestor: h.position });
    if (dropped.length && !path.length) { // a rollback: nothing replaced these blocks, so they are not orphans
      incidents.push({ kind: "head_moved_back", to: h.position, removed: dropped.map((x) => x.hash) });
      chain.length = keep; return;
    }
    if (dropped.length) {
      stats.rewinds++; stats.max_rewind_seen = Math.max(stats.max_rewind_seen, dropped.length);
      incidents.push({ kind: "reorg", ancestor: h.position, orphaned: dropped.map((x) => x.hash), replaced_by: path.map((x) => x.hash).reverse() });
    }
    chain.length = keep; path.reverse(); // in place: a copy per block makes a long chain quadratic
    for (const c of path) { chain.push(c); orphans.delete(c.hash); }
    for (const d of dropped) orphans.set(d.hash, d.position);
  }

  function apply(m) {
    if (halted) return;
    if (m.network !== id) throw new ReplayError("wrong_chain", m.network);
    checkFields(m, m.hash ?? m.block_hash);
    if (m.op === "header") {
      if (!Number.isSafeInteger(m.position)) throw new ReplayError("bad_position", m.hash);
      const prev = headers.get(m.hash);
      if (prev) {
        if (prev.position !== m.position || (prev.parent !== null && prev.parent !== m.parent)) throw new ReplayError("header_contradiction", m.hash);
        if (m.effective_at !== undefined) { if (prev.effective_at !== undefined && instant(prev.effective_at) !== instant(m.effective_at)) throw new ReplayError("header_contradiction", m.hash); prev.effective_at ??= m.effective_at; } // the time is part of the block
        stats.duplicates++; return;
      }
      if (profile.position === "height" && m.parent_position !== undefined && m.parent_position !== m.position - 1) throw new ReplayError("height_not_contiguous", m.hash);
      if (profile.position === "slot" && !(Number.isSafeInteger(m.parent_position) && m.parent_position < m.position)) throw new ReplayError("slot_parent_required", m.hash);
      const parent = headers.get(m.parent);
      const pp = m.parent_position ?? m.position - 1;
      if (parent && parent.position !== pp) throw new ReplayError("parent_position_mismatch", m.hash);
      if ((claimedByChild.get(m.hash) ?? m.position) !== m.position || (claimedByChild.get(m.parent) ?? pp) !== pp) throw new ReplayError("parent_position_mismatch", m.hash);
      if (byWork && !/^[1-9]\d*$/.test(String(m.work))) throw new ReplayError("work_required", m.hash);
      claimedByChild.set(m.parent, pp);
      const added = { position: m.position, hash: m.hash, parent: m.parent, parent_position: pp, work: m.work === undefined ? null : BigInt(m.work), total_work: null, ...given(m, ["effective_at", ...SEEN]) };
      headers.set(m.hash, added); if (byWork) { adopt(added); chooseByWork(added); } else follow();
    } else if (m.op === "logs") {
      if (m.block_hash === start.hash) { stats.duplicates++; return; } // the start state already contains them
      const items = [...m.items].sort((a, b) => a.ordinal - b.ordinal);
      if (items.length !== m.total || items.some((x, i) => x.ordinal !== i)) { incidents.push({ kind: "incomplete_logs", block: m.block_hash, got: items.length, declared: m.total }); return; }
      const prev = logs.get(m.block_hash);
      if (prev) {
        if (canonical(prev.items) !== canonical(items)) return halt("log_set_disagreement", { block: m.block_hash });
        stats.duplicates++; return;
      }
      logs.set(m.block_hash, { total: m.total, items, seen: given(m, SEEN) });
    } else if (m.op === "head") {
      if (byWork) throw new ReplayError("head_is_selected_by_work");
      // Heads need an order. `seq` states it, and an older one is ignored.
      // Without `seq`, arrival is the order and the last head wins. A head
      // below finality on our own chain is old news, or means the finalized
      // block if its `seq` is the newest. So is a repeat, without
      // `seq`, of a head that finality has since ruled out. A head first
      // announced after the mark that contradicts it halts.
      if (m.seq !== undefined && !(Number.isSafeInteger(m.seq) && m.seq >= 0)) throw new ReplayError("bad_head_seq", m.hash);
      for (const [hash, seq] of heads) if (m.seq !== undefined && seq === m.seq && hash !== m.hash) throw new ReplayError("head_seq_conflict", m.hash);
      const h = headers.get(m.hash), old = m.seq !== undefined && m.seq <= lastSeq;
      const settled = h && h.position < finalized.position && at(h.position)?.hash === m.hash;
      if (old || (settled && m.seq === undefined)) stats.ignored_heads++;
      else if (settled) { wanted = finalized.hash; stale = null; follow(); }
      else { wanted = m.hash; stale = m.seq === undefined && heads.has(m.hash) ? "repeat" : null; follow(); }
      heads.set(m.hash, m.seq ?? null); lastSeq = Math.max(lastSeq, m.seq ?? -1);
    } else if (m.op === "finalized") {
      if (byWork) throw new ReplayError("no_protocol_finality");
      pending.push({ position: m.position, hash: m.hash });
    }
    settleFinality();
  }

  // A finality mark waits until its header is held and linked, so marks and
  // headers can arrive in either order. Finality outranks the head: if the
  // finalized block is on another branch, the canonical path moves to it.
  function settleFinality() {
    pending.sort((a, b) => a.position - b.position);
    while (pending.length && !halted) {
      const m = pending[0];
      if (m.position <= finalized.position) {
        const ours = at(m.position);
        if (ours ? ours.hash !== m.hash : m.position >= start.position) return halt("finalized_disagreement", { position: m.position, held: ours?.hash ?? null, claimed: m.hash });
        pending.shift(); continue;
      }
      if (!headers.has(m.hash)) return;
      if (headers.get(m.hash).position !== m.position) return halt("finalized_disagreement", { position: m.position, held: null, claimed: m.hash });
      const before = wanted, wasStale = stale;
      if (at(m.position)?.hash !== m.hash) {
        wanted = m.hash; stale = null; follow();
        if (halted) return;
        if (at(m.position)?.hash !== m.hash) { wanted = before; stale = wasStale; return; }
      }
      finalized = m; pending.shift();
      // The announced head still counts if it builds on the finalized block.
      wanted = before; stale = "marked"; if (before !== chain.at(-1).hash) follow();
    }
  }

  function chooseByWork(added) { // only blocks that this header links to the start can change the choice
    const linked = [], link = (h) => { const p = headers.get(h.parent); if (h.total_work === null && p && p.total_work !== null) { h.total_work = p.total_work + h.work; linked.push(h); } };
    link(added); for (let i = 0; i < linked.length; i++) for (const c of children.get(linked[i].hash) ?? []) link(c);
    let best = chain.at(-1); // the first one learned wins a tie, and the current tip beats an equal one
    for (const h of linked) if (h.total_work > best.total_work || (h.total_work === best.total_work && best !== chain.at(-1) && order.get(h.hash) < order.get(best.hash))) best = h;
    if (best.hash !== chain.at(-1).hash) { wanted = best.hash; follow(); }
  }

  /** True if an unplaced finality mark names another block at a position we hold. */
  const disputed = () => pending.some((m) => { const ours = at(m.position); return ours && ours.hash !== m.hash; });

  function status() {
    if (halted) return { state: "halted", ...halted };
    const tip = chain.at(-1);
    const served_to = disputed() ? finalized.position : tip.position;
    if (wanted !== tip.hash) {
      let h = headers.get(wanted), missing = wanted;
      while (h && h.parent !== null && headers.has(h.parent)) h = headers.get(h.parent);
      if (h) missing = h.parent;
      return { state: "gap", missing_header: missing, served_to };
    }
    if (pending.length) return { state: "gap", missing_header: pending[0].hash, served_to };
    const hole = chain.find((c) => !logs.has(c.hash));
    return hole ? { state: "gap", missing_logs: hole.hash, served_to: hole.position } : { state: "ok", served_to: tip.position };
  }

  /** Balances from complete, contiguous blocks up to the served position. `through` limits to finalized. */
  function projection({ through = "head" } = {}) {
    const st = status();
    if (st.state === "halted") return { served: false, status: st };
    const balances = new Map(), evidence = [];
    let served = null; const cut = disputed();
    for (const c of chain) {
      if (through === "finalized" && c.position > finalized.position) break;
      if (!logs.has(c.hash)) break;
      if (c.position > finalized.position && cut) break;
      for (const x of logs.get(c.hash).items) balances.set(x.account, (balances.get(x.account) ?? 0n) + BigInt(x.delta));
      served = c; evidence.push([c.position, c.hash]);
    }
    const body = { network: id, through, tip: { position: served.position, hash: served.hash }, balances: Object.fromEntries([...balances].sort(([a], [b]) => (a < b ? -1 : 1)).map(([k, v]) => [k, v.toString()])) };
    return { served: true, complete: st.state === "ok" || (through === "finalized" && served.position === finalized.position), status: st, ...body, digest: digest({ ...body, evidence }) };
  }

  /** Why blocks above finality are contested right now, or null. */
  const contested = () => (wanted !== chain.at(-1).hash ? "canonical_head_unresolved" : pending.length ? "finality_unresolved" : null);

  /** May an event in this block support a current claim? */
  function supports(blockHash) {
    if (halted) return { supported: false, reason: "projection_halted" };
    const h = headers.get(blockHash);
    if (!h) return { supported: false, reason: logs.has(blockHash) ? "stream_only_no_header" : "unknown_block" };
    if (at(h.position)?.hash !== blockHash) return { supported: false, reason: orphans.has(blockHash) ? "orphaned" : "not_linked_to_canonical_chain" };
    if (!logs.has(blockHash)) return { supported: false, reason: "logs_incomplete" };
    if (h.position > finalized.position && contested()) return { supported: false, reason: contested() };
    return { supported: true, finality: h.position <= finalized.position ? "finalized" : "observed" };
  }

  /** What is held about a block, on any branch. `header` and `logs` say when, and by which version of the source, each was first given. */
  function block(hash) {
    const h = headers.get(hash), l = logs.get(hash); if (!h) return null;
    return structuredClone({ position: h.position, hash, parent: h.parent, parent_position: h.parent_position, effective_at: h.effective_at ?? null, header: given(h, SEEN), logs: l ? { items: l.items, ...l.seen } : null });
  }

  /** Everything that later messages can depend on, in the order it was learned. */
  function checkpoint() {
    const state = {
      headers: [...headers.values()].map((h) => ({ position: h.position, hash: h.hash, parent: h.parent, parent_position: h.parent_position, work: word(h.work), total_work: word(h.total_work), ...given(h, ["effective_at", ...SEEN]) })),
      logs: [...logs].map(([hash, l]) => (Object.keys(l.seen).length ? [hash, l.items, l.seen] : [hash, l.items])), chain: chain.map((h) => h.hash), heads: [...heads], claimed: [...claimedByChild], orphans: [...orphans],
      finalized, wanted, halted, lastSeq, stale, incidents, pending, stats,
    };
    const body = structuredClone({ schema: CHECKPOINT, network: id, start, max_rewind: maxRewind, state });
    return { ...body, digest: digest(body) };
  }

  return {
    apply, status, projection, supports, block, checkpoint,
    canonicalAt: (p) => at(p)?.hash ?? null,
    snapshot: () => ({ finalized: { ...finalized }, orphans: [...orphans.keys()].sort(), incidents: structuredClone(incidents), stats: { ...stats }, tip: chain.at(-1).hash }),
  };
}

/** Classify every slot in a range for a sparse-slot network. */
export function classifySlots(blocks, from, to) {
  const bySlot = new Map(blocks.map((b) => [b.slot, b]));
  const out = {};
  for (let s = from; s <= to; s++) out[s] = bySlot.has(s) ? "block" : "unknown";
  for (const b of blocks) for (let s = Math.max(from, b.parent_slot + 1); s < b.slot && s <= to; s++) if (out[s] === "unknown") out[s] = "skipped";
  for (const b of blocks) if (b.parent_slot >= from && b.parent_slot <= to && !bySlot.has(b.parent_slot)) out[b.parent_slot] = "gap";
  return out;
}
