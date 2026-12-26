// Several networks side by side. Each has its own replay, so a halt, a gap or
// a bad message on one cannot change another. The only link is the parent
// chain: a layer-2 block is worth no more than the parent block it came from.
import { compare, digest } from "../replay/lib/canonical.mjs";
import { network } from "./profiles.mjs";
import { ReplayError, createReplay, restoreReplay } from "./replay.mjs";

export function createFleet(configs) {
  const nets = new Map();
  for (const c of configs) { if (nets.has(c.network)) throw new ReplayError("network_listed_twice", c.network); nets.set(c.network, createReplay(c)); }
  return fleet(nets, new Map(configs.map((c) => [c.network, new Map()])));
}
/** `expected` maps each network to the digest that was recorded for its checkpoint. */
export function restoreFleet(saved, { expected }) {
  if (digest(saved.origins) !== expected.origins) throw new ReplayError("checkpoint_digest_mismatch", "origins");
  const nets = new Map(saved.networks.map((c) => [c.network, restoreReplay(c, { expected: expected[c.network], network: c.network })]));
  return fleet(nets, new Map(saved.origins.map(([id, xs]) => [id, new Map(xs)])));
}
function fleet(nets, origins) {
  const get = (id) => { const r = nets.get(id); if (!r) throw new ReplayError("network_not_configured", id); return r; };
  /** Faults stay with their network. Every result says which one it belongs to. */
  function apply(m) {
    const r = nets.get(m?.network); if (!r) return { accepted: false, network: m?.network ?? null, reason: "network_not_configured" };
    if (m.op === "origin") { // { network, op, block_hash, origin: { position, hash } }: the parent block that a layer-2 block came from
      if (!network(m.network).anchor) return { accepted: false, network: m.network, reason: "network_has_no_parent_chain" };
      if (!Number.isSafeInteger(m.origin?.position) || !m.origin.hash) return { accepted: false, network: m.network, reason: "bad_origin" };
      const known = origins.get(m.network), prev = known.get(m.block_hash);
      if (prev && (prev.hash !== m.origin.hash || prev.position !== m.origin.position)) return { accepted: false, network: m.network, reason: "origin_contradiction" };
      known.set(m.block_hash, { position: m.origin.position, hash: m.origin.hash }); return { accepted: true, network: m.network };
    }
    try { r.apply(m); return { accepted: true, network: m.network }; } catch (e) { if (!(e instanceof ReplayError)) throw e; return { accepted: false, network: m.network, reason: e.code }; }
  }
  /** replay.supports(), limited by the parent chain where there is one. */
  function supports(id, blockHash) {
    const own = get(id).supports(blockHash), anchor = network(id).anchor;
    if (!own.supported || !anchor) return own;
    const o = origins.get(id).get(blockHash), parent = nets.get(anchor), no = (reason) => ({ supported: false, reason });
    if (!o) return no("parent_block_unknown"); if (!parent) return no("parent_chain_not_configured");
    const p = parent.supports(o.hash);
    if (!p.supported) return no(`parent_${p.reason}`);
    if (parent.canonicalAt(o.position) !== o.hash) return no("parent_position_contradiction");
    // Data on the parent is final only once the parent block is.
    return { supported: true, finality: own.finality === "finalized" && p.finality === "finalized" ? "finalized" : "observed" };
  }
  function checkpoint() {
    const networks = [...nets].sort(([a], [b]) => compare(a, b)).map(([, r]) => r.checkpoint()), known = [...origins].sort(([a], [b]) => compare(a, b)).map(([id, m]) => [id, [...m]]);
    return { saved: { networks, origins: known }, expected: { origins: digest(known), ...Object.fromEntries(networks.map((c) => [c.network, c.digest])) } };
  }
  return { apply, supports, checkpoint, status: () => Object.fromEntries([...nets].sort(([a], [b]) => compare(a, b)).map(([id, r]) => [id, r.status()])), projection: (id, o) => get(id).projection(o), snapshot: (id) => get(id).snapshot() };
}
