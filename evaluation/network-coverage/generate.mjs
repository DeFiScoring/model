// Seeded synthetic snapshots. Names and values are invented.
import { sha256 } from "../../src/lib/canonical.mjs";
import { SCHEMA } from "./snapshot.mjs";

const M = (1n << 64n) - 1n;
/** SplitMix64 from a text seed, so any case can be rebuilt alone. */
export function prng(seed) {
  let s = BigInt(`0x${sha256(`dsi-coverage/1:${seed}`).slice(0, 16)}`);
  const next = () => {
    s = (s + 0x9e3779b97f4a7c15n) & M;
    let z = ((s ^ (s >> 30n)) * 0xbf58476d1ce4e5b9n) & M;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & M;
    return z ^ (z >> 31n);
  };
  const int = (lo, hi) => lo + Number(next() % BigInt(hi - lo + 1)); // tiny modulo bias is harmless for test data
  const pick = (xs) => xs[int(0, xs.length - 1)];
  const shuffle = (xs) => { const a = [...xs]; for (let i = a.length - 1; i > 0; i--) { const j = int(0, i); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  return { next, int, pick, shuffle };
}

export const NETWORKS = Object.freeze([["ethereum", "evm"], ["base", "evm"], ["arbitrum-one", "evm"], ["other-evm", "evm"], ["bitcoin", "utxo"], ["solana", "solana"], ["tron", "tron"], ["unknown", "unknown"]]);
export const SCENARIOS = Object.freeze([
  { id: "today", networks: ["ethereum", "base", "arbitrum-one"], families: [] },
  { id: "any-evm", networks: [], families: ["evm"] },
  { id: "evm-bitcoin", networks: [], families: ["evm", "utxo"] },
  { id: "evm-solana", networks: ["solana"], families: ["evm"] },
]);
export const QUERY = Object.freeze({ as_of: "2026-01-02T00:00:00Z", known_by: "2026-01-03T00:00:00Z", max_age_s: 172800, scenarios: SCENARIOS });
export const SOURCE = Object.freeze({ id: "synthetic", raw_sha256: "0".repeat(64), retrieved_at: "2026-01-01T00:00:00Z", rights: "synthetic" });

export function row(i, over = {}) {
  return { asset_id: `syn:asset-${i}`, asset_class: "native_l1", home_network: "ethereum", family: "evm", market_cap: { status: "observed", value: "1" }, effective_at: "2026-01-01T00:00:00Z", first_known_at: "2026-01-01T00:00:00Z", revision: 1, source_id: "synthetic", ...over };
}

/** `missing` and `revisions` are chances in percent. */
export function snapshot(seed, n, { missing = 0, revisions = 0 } = {}) {
  const r = prng(seed), rows = [];
  const cap = () => ({ status: "observed", value: r.pick([() => "0", () => String(r.int(1, 9)), () => String(r.int(1, 2 ** 40)), () => `${r.int(0, 2 ** 40)}.${String(r.int(0, 99)).padStart(2, "0")}`, () => `${r.int(1, 999)}${"0".repeat(r.int(0, 12))}`])() });
  for (let i = 0; i < n; i++) {
    const [home_network, family] = r.pick(NETWORKS), asset_class = r.pick(["native_l1", "native_l1", "native_l2_gas", "stablecoin", "protocol_token", "wrapped", "liquid_staking"]);
    const base = row(i, { asset_class, home_network, family, market_cap: r.int(1, 100) <= missing ? { status: "missing", reason: "not-reported" } : cap(), ...(["wrapped", "liquid_staking"].includes(asset_class) ? { represents: `syn:underlying-${i}` } : {}) });
    rows.push(base);
    if (r.int(1, 100) <= revisions) rows.push({ ...base, market_cap: cap(), revision: 2, first_known_at: r.pick(["2026-01-02T12:00:00Z", "2026-01-04T00:00:00Z"]) });
  }
  return { schema: SCHEMA, currency: "USD", sources: [SOURCE], rows: r.shuffle(rows) };
}
