// A synthetic graph of two invented protocols on two networks. Networks have real chain IDs, and nothing else is real.
import { sha256 } from "../../lib/canonical.mjs";

const D = (day) => `2026-01-${String(day).padStart(2, "0")}T00:00:00Z`, ONE = "eip155:1", L2 = "eip155:8453";
/** suffix makes a separate copy, for measurements. */
export function syntheticGraph(suffix = "") {
  const n = (x) => (x.startsWith("net-") ? x : `${x}${suffix}`), name = (s) => (suffix ? `${s} ${suffix.slice(1)}` : s), entities = [], relations = [];
  const entity = (id, kind, label, o = {}) => entities.push({ id: n(id), kind, label: kind === "network" ? label : name(label), aliases: (o.aliases ?? []).map(name), network: o.network ?? null, version: o.version ?? null, address: ["contract", "token"].includes(kind) ? { synthetic: `synthetic.${n(id)}` } : null });
  entity("net-one", "network", "Ethereum", { network: ONE }); entity("net-l2", "network", "Base", { network: L2 });
  entity("lend", "protocol", "Example Lend"); entity("lend-v2", "protocol_version", "Example Lend V2", { version: "2" }); entity("lend-v3", "protocol_version", "Example Lend V3", { version: "3" }); entity("swap", "protocol", "Example Swap"); entity("swap-v1", "protocol_version", "Example Swap V1", { version: "1" });
  for (const [x, net] of [["one", ONE], ["l2", L2]]) {
    entity(`dep-${x}`, "deployment", `Example Lend V3 on ${x === "one" ? "Ethereum" : "Base"}`, { network: net });
    // Two contracts with one name. Only the ID tells them apart.
    entity(`pool-${x}`, "contract", "Lend Pool", { network: net }); entity(`impl-${x}-1`, "contract", `Lend Pool implementation 1 ${x}`, { network: net }); entity(`market-${x}`, "lending_market", `Core market ${x}`, { network: net }); entity(`oracle-${x}`, "oracle", `Price oracle ${x}`, { network: net });
  }
  entity("impl-one-2", "contract", "Lend Pool implementation 2 one", { network: ONE });
  entity("feed-a", "price_feed", "Feed A", { network: ONE }); entity("feed-b", "price_feed", "Feed B", { network: ONE }); entity("feed-up", "price_feed", "Upstream feed", { network: ONE });
  entity("usd", "token", "Example Dollar", { network: ONE, aliases: ["xUSD"] }); entity("usd-l2", "token", "Bridged Example Dollar", { network: L2, aliases: ["xUSD"] }); entity("bridge", "bridge", "Example Bridge"); entity("dao", "governance", "Example DAO");
  entity("dep-swap", "deployment", "Example Swap on Ethereum", { network: ONE }); entity("lp", "liquidity_pool", "xUSD pool", { network: ONE }); entity("vault", "vault", "Example Yield Vault", { network: ONE });
  entity("gov-upgrade", "governance_action", "Example DAO decision 7"); entity("audit-1", "audit", "Example audit 1"); entity("audit-2", "audit", "Example audit 2"); entity("incident", "incident", "Example oracle incident"); entity("fix", "correction", "Corrected incident report"); entity("method-1", "methodology", "Liquidity method 1"); entity("method-2", "methodology", "Liquidity method 2");
  const source = (id, upstream_group, day) => ({ id: n(id), upstream_group: n(upstream_group), revision: "rev-1", digest: sha256(n(id)), first_known_at: D(day), citation: null, record_id: `doc.${n(id)}` });
  const sources = [source("s-docs", "lend-docs", 2), source("s-mirror", "lend-docs", 3), source("s-chain", "chain", 2), source("s-chain-2", "chain", 16), source("s-gov", "forum", 10), source("s-audit", "auditor", 4), source("s-audit-2", "auditor", 20), source("s-incident", "incident-report", 5), source("s-fix", "incident-report", 22), source("s-swap", "swap-docs", 3), source("s-method", "method-notes", 6)];
  const rel = (id, subject, predicate, object, from = ["s-docs"], o = {}) => relations.push({
    id: n(`r-${id}`), subject: n(subject), predicate, object: n(object), detail: o.detail ?? null, evidence_status: o.status ?? "documented", sources: from.map((x) => ({ source_id: n(x), locator: o.locator ?? `section ${id}` })),
    effective: { from: D(o.from ?? 1), to: o.to ? D(o.to) : null }, known_at: D(o.known ?? 5), review_expires_at: o.expires ?? "2026-07-01T00:00:00Z", replaces: o.replaces ? n(`r-${o.replaces}`) : null, withdraws: o.withdraws ?? false,
  });
  rel("v2", "lend-v2", "version_of", "lend"); rel("v3", "lend-v3", "version_of", "lend"); rel("v3-new", "lend-v3", "supersedes", "lend-v2"); rel("swap-v", "swap-v1", "version_of", "swap", ["s-swap"]); rel("gov", "lend", "governed_by", "dao"); rel("l2", "net-l2", "settles_on", "net-one", ["s-chain"], { status: "observed" });
  for (const x of ["one", "l2"]) {
    rel(`dep-${x}`, `dep-${x}`, "deployment_of", "lend-v3"); rel(`on-${x}`, `dep-${x}`, "deployed_on", `net-${x}`, ["s-docs", "s-chain"]); rel(`pool-${x}`, `pool-${x}`, "part_of", `dep-${x}`); rel(`market-${x}`, `market-${x}`, "part_of", `dep-${x}`); rel(`runs-${x}`, `market-${x}`, "controlled_by_contract", `pool-${x}`); rel(`price-${x}`, `market-${x}`, "priced_by", `oracle-${x}`);
    rel(`impl-${x}`, `pool-${x}`, "implemented_by", `impl-${x}-1`, ["s-chain"], { status: "observed" });
  }
  // The upgrade is announced on day 12 for day 15 and seen on chain on day 16.
  rel("impl-next", "pool-one", "implemented_by", "impl-one-2", ["s-gov"], { from: 15, known: 12 }); rel("impl-one-end", "pool-one", "implemented_by", "impl-one-1", ["s-chain", "s-chain-2"], { status: "observed", to: 15, known: 16, replaces: "impl-one" }); rel("impl-seen", "pool-one", "implemented_by", "impl-one-2", ["s-chain-2"], { status: "observed", from: 15, known: 16, replaces: "impl-next" });
  rel("reads-a", "oracle-one", "reads_from", "feed-a"); rel("reads-b", "oracle-one", "reads_from", "feed-b"); rel("up-a", "feed-a", "reads_from", "feed-up", ["s-docs", "s-mirror"]); rel("up-b", "feed-b", "reads_from", "feed-up");
  rel("collateral", "market-one", "accepts_collateral", "usd"); rel("lends", "market-one", "lends", "usd"); rel("collateral-l2", "market-l2", "accepts_collateral", "usd-l2"); rel("bridged", "usd-l2", "bridged_through", "bridge"); rel("bridge-one", "bridge", "connects", "net-one"); rel("bridge-l2", "bridge", "connects", "net-l2");
  rel("swap-dep", "dep-swap", "deployment_of", "swap-v1", ["s-swap"]); rel("swap-on", "dep-swap", "deployed_on", "net-one", ["s-swap"]); rel("lp-of", "lp", "part_of", "dep-swap", ["s-swap"]); rel("lp-holds", "lp", "holds", "usd", ["s-swap"]); rel("vault-market", "vault", "allocates_to", "market-one", ["s-swap"], { status: "reported" }); rel("vault-lp", "vault", "allocates_to", "lp", ["s-swap"], { status: "reported" });
  rel("audit-1", "audit-1", "covers", "impl-one-1", ["s-audit"], { detail: { name: "code_revision", value: "synthetic-1" } }); rel("audit-2", "audit-2", "covers", "impl-one-2", ["s-audit-2"], { known: 20, from: 18 }); rel("audit-new", "audit-2", "supersedes", "audit-1", ["s-audit-2"], { known: 20, from: 18 });
  rel("gov-by", "gov-upgrade", "decided_by", "dao", ["s-gov"], { known: 12 }); rel("gov-what", "gov-upgrade", "changes", "pool-one", ["s-gov"], { known: 12, from: 15, detail: { name: "change", value: "implementation" } });
  rel("incident", "incident", "affected", "oracle-one", ["s-incident"], { from: 4, status: "reported" }); rel("fix", "fix", "corrects", "incident", ["s-fix"], { known: 22, from: 22 });
  rel("method", "method-1", "applies_to", "lp", ["s-method"], { known: 6 }); rel("method-new", "method-2", "supersedes", "method-1", ["s-method"], { known: 8, from: 8 }); rel("guess", "usd", "priced_by", "oracle-l2", [], { status: "unverified" });
  return { schema: "dsi.protocol-graph.v1", graph_id: `graph.synthetic${suffix}`, synthetic: true, sources, entities, relations };
}
/** count copies in one graph. They share the networks and nothing else. */
export function scaledGraph(count) {
  const parts = Array.from({ length: count }, (_, i) => syntheticGraph(i ? `-c${i}` : ""));
  const only = (list) => [...new Map(list.map((x) => [x.id, x])).values()];
  return { ...parts[0], graph_id: "graph.scaled", sources: only(parts.flatMap((p) => p.sources)), entities: only(parts.flatMap((p) => p.entities)), relations: parts.flatMap((p, i) => p.relations.filter((r) => !i || r.predicate !== "settles_on")) };
}
