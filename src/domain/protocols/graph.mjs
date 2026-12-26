// Versioned graph over many protocols and networks (dsi.protocol-graph.v1).
//
// A dossier describes one deployment by block. The graph connects deployments, versions, audits, incidents and methods
// by time. Every relation has two clocks: `effective` says when it holds, and `known_at` when we first knew it.
// Relations are never edited. A correction is a new relation that names the one it replaces.
import { digest } from "../../lib/canonical.mjs";
import { DIGEST, fail, hasExactly, isUtc, utcMs } from "../../intake/kit.mjs";
import { problems } from "../../contracts/index.mjs";
import { checkAddress } from "./dossier.mjs";

/** kind -> whether an entity of it lives on one network. The same name on two networks is two entities. */
export const KINDS = Object.freeze({
  network: true, protocol: false, protocol_version: false, deployment: true, contract: true, token: true, oracle: true, price_feed: true, governance: false, bridge: false,
  lending_market: true, liquidity_pool: true, vault: true, audit: false, incident: false, correction: false, methodology: false, governance_action: false,
});
const VENUE = ["lending_market", "liquidity_pool", "vault"], PRODUCT = ["protocol", "protocol_version", "deployment", ...VENUE], ONCHAIN = ["deployment", "contract", "token", "oracle", "price_feed", "bridge", ...VENUE];
const rule = (from, to, o = {}) => Object.freeze({ from, to, single: false, depends: false, structure: false, ...o });
/** single: only one object at a time. depends: a failure of the object can reach the subject. structure: the subject is a part of the object. */
export const PREDICATES = Object.freeze({
  version_of: rule(["protocol_version"], ["protocol"], { single: true, structure: true }), deployment_of: rule(["deployment"], ["protocol_version"], { single: true, structure: true }), part_of: rule(["contract", "oracle", ...VENUE], ["deployment"], { single: true, structure: true }),
  deployed_on: rule(["deployment"], ["network"], { single: true, depends: true }), settles_on: rule(["network"], ["network"], { single: true, depends: true }), implemented_by: rule(["contract"], ["contract"], { single: true, depends: true }), controlled_by_contract: rule(["token", "bridge", "oracle", ...VENUE], ["contract"], { depends: true }),
  governed_by: rule(["protocol", "deployment", "contract"], ["governance"], { single: true, depends: true }), priced_by: rule(["token", ...VENUE], ["oracle"], { depends: true }), reads_from: rule(["oracle", "price_feed"], ["price_feed"], { depends: true }),
  accepts_collateral: rule(["lending_market"], ["token"], { depends: true }), lends: rule(["lending_market"], ["token"], { depends: true }), holds: rule(["liquidity_pool", "vault"], ["token"], { depends: true }), allocates_to: rule(["vault"], VENUE, { depends: true }),
  wraps: rule(["token"], ["token"], { single: true, depends: true }), bridged_through: rule(["token"], ["bridge"], { depends: true }), connects: rule(["bridge"], ["network"], { depends: true }),
  covers: rule(["audit"], ["protocol_version", "deployment", "contract"]), affected: rule(["incident"], [...PRODUCT, ...ONCHAIN]), corrects: rule(["correction"], ["incident", "audit", "methodology", ...PRODUCT]), supersedes: rule(["audit", "methodology", "protocol_version"], ["audit", "methodology", "protocol_version"]), decided_by: rule(["governance_action"], ["governance"], { single: true }), changes: rule(["governance_action"], [...PRODUCT, ...ONCHAIN]), applies_to: rule(["methodology"], [...PRODUCT, "token", "network"]),
});
/** How we know a relation. `unverified` is an idea to check. It is no part of the graph. */
export const EVIDENCE_STATUS = Object.freeze(["observed", "documented", "reported", "inferred", "unverified"]);
const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/, NETWORK = /^[-a-z0-9]{3,8}:[-_a-zA-Z0-9]{1,32}$/;
const id = (x) => typeof x === "string" && x.length <= 128 && ID.test(x), label = (s) => typeof s === "string" && s.trim().length > 0 && s.length <= 200;

/** Throws at the first problem. The result is the same object. */
export function checkGraph(g) {
  const bad = (what) => fail("graph_malformed", what), sources = new Map(), entities = new Map(), relations = new Map(), addresses = new Set();
  if (!hasExactly(g, ["schema", "graph_id", "synthetic", "sources", "entities", "relations"]) || g.schema !== "dsi.protocol-graph.v1" || !id(g.graph_id) || typeof g.synthetic !== "boolean" || ![g.sources, g.entities, g.relations].every(Array.isArray)) bad("fields");
  for (const s of g.sources) {
    if (!hasExactly(s, ["id", "upstream_group", "revision", "digest", "first_known_at", "citation", "record_id"]) || !id(s.id) || sources.has(s.id)) bad("source");
    if (!id(s.upstream_group) || !label(s.revision) || !DIGEST.test(s.digest) || !isUtc(s.first_known_at) || !(s.record_id === null || id(s.record_id))) bad(`source ${s.id}`);
    if (s.citation === null ? !g.synthetic : problems("citation", s.citation).length) bad(`source ${s.id}: only a synthetic graph can have a source without a citation`);
    sources.set(s.id, s);
  }
  for (const e of g.entities) {
    if (!hasExactly(e, ["id", "kind", "label", "aliases", "network", "version", "address"]) || !id(e.id) || entities.has(e.id) || !Object.hasOwn(KINDS, e.kind) || !label(e.label)) bad("entity");
    const no = (what) => bad(`entity ${e.id}: ${what}`);
    if (!Array.isArray(e.aliases) || !e.aliases.every(label)) no("aliases");
    if (KINDS[e.kind] ? !NETWORK.test(e.network ?? "") : e.network !== null) no("network");
    if ((e.kind === "protocol_version") !== (e.version !== null) || (e.version !== null && !label(e.version))) no("version");
    if (["contract", "token"].includes(e.kind)) {
      checkAddress(e.address, sources, no);
      if ("value" in e.address) {
        if (g.synthetic) no("a synthetic graph has no real address");
        const key = `${e.network} ${e.kind} ${e.address.value.toLowerCase()}`;
        if (addresses.has(key)) no("one address is listed as two entities");
        addresses.add(key);
      }
    } else if (e.address !== null) no("only a contract or token has an address");
    entities.set(e.id, e);
  }
  const networks = new Set();
  for (const e of entities.values()) if (e.kind === "network" && networks.size === networks.add(e.network).size) bad(`entity ${e.id}: network listed twice`);
  for (const r of g.relations) {
    if (!hasExactly(r, ["id", "subject", "predicate", "object", "detail", "evidence_status", "sources", "effective", "known_at", "review_expires_at", "replaces", "withdraws"]) || !id(r.id) || relations.has(r.id)) bad("relation");
    const no = (what) => bad(`relation ${r.id}: ${what}`), s = entities.get(r.subject), o = entities.get(r.object), p = Object.hasOwn(PREDICATES, r.predicate) ? PREDICATES[r.predicate] : null;
    if (!s || !o || s === o || !p || !p.from.includes(s.kind) || !p.to.includes(o.kind)) no("type");
    if (r.predicate === "supersedes" && s.kind !== o.kind) no("only the same kind can be superseded");
    // A part is on the network of the whole, and a proxy cannot run code of another network.
    if (["deployed_on", "part_of", "implemented_by", "reads_from", "accepts_collateral", "lends", "holds", "wraps"].includes(r.predicate) && s.network !== o.network) no("two networks");
    if (!(r.detail === null || (hasExactly(r.detail, ["name", "value"]) && label(r.detail.name) && ["string", "number", "boolean"].includes(typeof r.detail.value)))) no("detail");
    if (!EVIDENCE_STATUS.includes(r.evidence_status) || !Array.isArray(r.sources) || r.sources.some((x) => !hasExactly(x, ["source_id", "locator"]) || !sources.has(x.source_id) || !label(x.locator)) || new Set(r.sources.map((x) => x.source_id)).size !== r.sources.length) no("evidence");
    if (r.evidence_status !== "unverified" && !r.sources.length) no("a relation needs a source and the place in it");
    if (!hasExactly(r.effective, ["from", "to"]) || !isUtc(r.effective.from) || !(r.effective.to === null || (isUtc(r.effective.to) && utcMs(r.effective.to) > utcMs(r.effective.from)))) no("effective time");
    if (!isUtc(r.known_at) || !isUtc(r.review_expires_at) || utcMs(r.review_expires_at) <= utcMs(r.known_at)) no("dates");
    if (r.sources.some((x) => utcMs(sources.get(x.source_id).first_known_at) > utcMs(r.known_at))) no("known before its source");
    if (typeof r.withdraws !== "boolean" || (r.withdraws && r.replaces === null)) no("withdrawal");
    relations.set(r.id, r);
  }
  for (const r of relations.values()) if (r.replaces !== null && !(relations.has(r.replaces) && r.replaces !== r.id && utcMs(relations.get(r.replaces).known_at) < utcMs(r.known_at))) bad(`relation ${r.id}: replaces a missing or later relation`);
  return g;
}
export const graphDigest = (g) => digest(checkGraph(g));
