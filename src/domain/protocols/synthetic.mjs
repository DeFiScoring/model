// A synthetic dossier shaped like the Ethereum Aave V3 Core market. The structure is realistic. Every block number,
// date, reference and incident is invented, and there is no address. It says nothing about the real deployment.
import { sha256 } from "../../lib/canonical.mjs";

const D = (day) => `2026-01-${String(day).padStart(2, "0")}T00:00:00Z`;
const NET = "eip155:1";
export function syntheticAaveV3Core() {
  const entities = [
    ["pool", "contract", "Pool"], ["pool-etherfi", "contract", "Pool"], ["pool-impl-1", "implementation", "Pool implementation 1"], ["pool-impl-2", "implementation", "Pool implementation 2"],
    ["governance", "governance", "Governance executor"], ["acl", "access_control", "Access control manager"], ["emergency", "access_control", "Emergency admin"],
    ["oracle", "oracle", "Price oracle"], ["feed-eth", "price_feed", "ETH price feed"], ["feed-steth", "price_feed", "Staked ETH price feed"], ["feed-provider", "offchain_service", "Feed provider"],
    ["weth", "asset", "Wrapped ether"], ["wsteth", "asset", "Wrapped staked ether"], ["steth", "asset", "Staked ether"], ["bridged", "asset", "Bridged token"], ["bridge", "bridge", "Example bridge"], ["atoken", "asset", "Interest-bearing deposit receipt"],
    ["dex", "liquidity_venue", "Example exchange pool"], ["logic", "library", "Liquidation logic library"], ["incident-1", "incident", "Synthetic oracle incident"],
  ].map(([id, kind, label]) => ({ id, kind, label, network: NET, address: { synthetic: `synthetic.${id}` } }));
  const source = (id, upstream_group, day) => ({ id, upstream_group, revision: "rev-1", digest: sha256(id), captured_at: D(day), citation: null, record_id: `doc.${id}` });
  const sources = [source("src-chain-a", "chain", 2), source("src-docs", "protocol-docs", 2), source("src-mirror", "protocol-docs", 3), source("src-gov", "governance-forum", 10), source("src-chain-b", "chain", 15), source("src-feed", "feed-docs", 2), source("src-incident", "incident-report", 4)];
  const claims = [];
  const claim = (id, subject, predicate, object, o = {}) => claims.push({
    id: `claim.${id}`, domain: o.domain ?? "core", subject, predicate, object: typeof object === "string" ? { entity: object } : object, evidence_class: o.evidence ?? "observation",
    effective: { from_block: o.from ?? 100, to_block: o.to ?? null }, known_at: D(o.known ?? 5), review_expires_at: o.expires ?? "2026-07-01T00:00:00Z", confidence: o.confidence ?? "medium",
    source_ids: o.sources ?? ["src-chain-a"], derived_from: (o.derived ?? []).map((x) => `claim.${x}`), replaces: o.replaces ? `claim.${o.replaces}` : null, withdraws: false,
  });
  claim("impl-1", "pool", "implemented_by", "pool-impl-1");
  // The upgrade was announced on day 12 and seen on chain on day 16. The open range of the first claim is corrected then.
  claim("upgrade-proposal", "pool", "governance_change", { name: "implementation", value: "pool-impl-2" }, { from: 200, known: 12, sources: ["src-gov"] });
  claim("impl-1-ended", "pool", "implemented_by", "pool-impl-1", { from: 100, to: 200, known: 16, sources: ["src-chain-a", "src-chain-b"], replaces: "impl-1" });
  claim("impl-2", "pool", "implemented_by", "pool-impl-2", { from: 200, known: 16, sources: ["src-chain-b"] });
  claim("impl-1-release", "pool-impl-1", "release", { name: "release", value: "synthetic-3.0" }, { sources: ["src-docs", "src-mirror"] });
  claim("impl-2-release", "pool-impl-2", "release", { name: "release", value: "synthetic-3.1" }, { from: 200, known: 16, sources: ["src-chain-b"] });
  claim("impl-1-verified", "pool-impl-1", "source_verified", { name: "source_verified", value: true });
  claim("etherfi-impl", "pool-etherfi", "implemented_by", "pool-impl-1");
  claim("governed", "pool", "governed_by", "governance"); claim("admin", "pool", "administered_by", "acl"); claim("emergency", "pool", "administered_by", "emergency"); claim("library", "pool", "links_library", "logic");
  claim("priced", "pool", "priced_by", "oracle"); claim("reads-eth", "oracle", "reads_from", "feed-eth"); claim("reads-steth", "oracle", "reads_from", "feed-steth");
  claim("feed-eth-provider", "feed-eth", "relies_on_service", "feed-provider", { sources: ["src-feed"] }); claim("feed-steth-provider", "feed-steth", "relies_on_service", "feed-provider", { sources: ["src-feed"] });
  claim("collateral-weth", "pool", "accepts_collateral", "weth", { domain: "lending" }); claim("collateral-wsteth", "pool", "accepts_collateral", "wsteth", { domain: "lending" }); claim("collateral-bridged", "pool", "accepts_collateral", "bridged", { domain: "lending" });
  claim("borrow-weth", "pool", "lends", "weth", { domain: "borrowing" }); claim("receipt", "pool", "issues", "atoken", { domain: "lending" });
  claim("wsteth-wraps", "wsteth", "wraps", "steth", { domain: "liquid_staking" }); claim("bridged-via", "bridged", "bridged_through", "bridge"); claim("liquidity", "wsteth", "traded_on", "dex", { domain: "liquid_staking" });
  claim("threshold", "wsteth", "parameter", { name: "liquidation_threshold_bps", value: 6000 }, { domain: "lending", sources: ["src-docs", "src-mirror"] });
  claim("incident", "oracle", "affected_by", "incident-1", { sources: ["src-incident"], from: 120 });
  claim("shared-feed-risk", "oracle", "parameter", { name: "independent_feeds", value: 1 }, { evidence: "deterministic_calculation", sources: [], derived: ["feed-eth-provider", "feed-steth-provider"], known: 6 });
  claim("bridge-view", "bridged", "parameter", { name: "bridge_risk", value: "elevated" }, { evidence: "expert_judgment", sources: ["src-docs"], confidence: "low" });
  return { schema: "dsi.dossier.v1", dossier_id: "dossier.synthetic-aave-v3-core", protocol_id: "aave-v3", network: NET, market: "core", synthetic: true, support: { status: "research_only", reason: "synthetic data" }, entities, sources, claims };
}
