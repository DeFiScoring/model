// Rebuild scaled balances from an event tape. Order comes from
// (block, transaction index, log index), never from arrival. A repeated event
// is applied once. The same identity with different content is refused.
import { canonical } from "../replay/lib/canonical.mjs";
import { RAY, mulDiv } from "./fixed.mjs";
import { profile as getProfile } from "./profiles.mjs";

export class TapeError extends Error { constructor(code, id) { super(id ? `${code}:${id}` : code); this.code = code; this.id = id ?? null; } }
const KINDS = Object.freeze({
  supply:   { side: "collateral", sign: 1n,  directed: "floor" },
  withdraw: { side: "collateral", sign: -1n, directed: "ceil" },
  borrow:   { side: "debt",       sign: 1n,  directed: "ceil" },
  repay:    { side: "debt",       sign: -1n, directed: "floor" },
});
const ordinal = (e) => [e.block, e.tx_index, e.log_index];
const id = (e) => `${e.chain}|${e.block_hash}|${e.tx_index}|${e.log_index}`;

/** events: [{chain, block, block_hash, tx_index, log_index, kind, account_id, asset, amount, index_ray}] */
export function scaledBalances(events, profileId) {
  const p = getProfile(profileId);
  const byId = new Map(), hashes = new Map();
  for (const e of events) {
    if (!Object.hasOwn(KINDS, e.kind)) throw new TapeError("unknown_event_kind", e.kind);
    if (!ordinal(e).every((n) => Number.isSafeInteger(n) && n >= 0)) throw new TapeError("bad_ordinal", id(e));
    for (const f of ["amount", "index_ray"]) if (typeof e[f] !== "string" || !/^(0|[1-9]\d*)$/.test(e[f])) throw new TapeError("expected_uint_string", id(e));
    if (BigInt(e.index_ray) < RAY) throw new TapeError("index_below_one", id(e));
    if (e.chain !== events[0].chain) throw new TapeError("mixed_chains", id(e));
    const seen = byId.get(id(e));
    if (seen && canonical(seen) !== canonical(e)) throw new TapeError("conflicting_duplicate", id(e));
    const at = `${e.chain}|${e.block}`;
    if (hashes.has(at) && hashes.get(at) !== e.block_hash) throw new TapeError("two_hashes_at_height", at);
    hashes.set(at, e.block_hash);
    byId.set(id(e), e);
  }
  const sorted = [...byId.values()].sort((a, b) => { const x = ordinal(a), y = ordinal(b); return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]; });
  const out = new Map();
  for (const e of sorted) {
    const k = KINDS[e.kind];
    const mode = p.mint === "directed" ? k.directed : "half_up";
    const key = canonical([e.account_id, k.side, e.asset]);
    const next = (out.get(key) ?? 0n) + k.sign * mulDiv(BigInt(e.amount), RAY, BigInt(e.index_ray), mode);
    if (next < 0n) throw new TapeError("negative_scaled_balance", id(e));
    out.set(key, next);
  }
  return {
    applied: sorted.length, duplicates: events.length - sorted.length,
    balances: [...out].map(([k, v]) => { const [account_id, side, asset] = JSON.parse(k); return { account_id, side, asset, scaled_balance: v.toString() }; })
      .sort((a, b) => (canonical([a.account_id, a.side, a.asset]) < canonical([b.account_id, b.side, b.asset]) ? -1 : 1)),
  };
}
