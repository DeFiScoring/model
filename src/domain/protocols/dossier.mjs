// Protocol dossier: entities, sources and typed claims about one deployment (dsi.dossier.v1).
//
// A claim has two clocks. `effective` says for which blocks it holds on chain. `known_at` says when we learned it.
// Claims are never edited. A correction is a new claim that names the one it replaces.
import { digest } from "../../lib/canonical.mjs";
import { DIGEST, fail, hasExactly, isObj, isUtc, unknownKeys, utcMs } from "../../intake/kit.mjs";
import { problems } from "../../contracts/index.mjs";

export const ENTITY_KINDS = Object.freeze(["contract", "implementation", "governance", "access_control", "oracle", "price_feed", "bridge", "liquidity_venue", "asset", "library", "offchain_service", "incident"]);
/** What the evidence is. A judgment or hypothesis never becomes an observation by being repeated. */
export const EVIDENCE_CLASSES = Object.freeze(["observation", "deterministic_calculation", "statistical_estimate", "expert_judgment", "hypothesis"]);
/** Kinds of position are separate, because a deposit, a borrow, a receipt and a derivative carry different risks. */
export const DOMAINS = Object.freeze(["core", "lending", "borrowing", "staking_receipt", "liquid_staking", "derivative", "tokenomics"]);
const ENTITY = "entity", VALUE = "value";
/** predicate -> [object type, whether a failure of the object can reach the subject]. */
export const PREDICATES = Object.freeze({
  implemented_by: [ENTITY, true], governed_by: [ENTITY, true], administered_by: [ENTITY, true], priced_by: [ENTITY, true], reads_from: [ENTITY, true], bridged_through: [ENTITY, true], wraps: [ENTITY, true], links_library: [ENTITY, true],
  accepts_collateral: [ENTITY, true], lends: [ENTITY, true], traded_on: [ENTITY, true], relies_on_service: [ENTITY, true], issues: [ENTITY, false], affected_by: [ENTITY, false],
  release: [VALUE, false], parameter: [VALUE, false], source_verified: [VALUE, false], governance_change: [VALUE, false], tokenomics: [VALUE, false],
});
/** Only one object can hold at a time. Two current ones are a conflict and not a choice. */
const SINGLE = new Set(["implemented_by", "governed_by", "release", "source_verified", "wraps"]);
const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
const CONFIDENCE = ["high", "medium", "low"];
const id = (x) => typeof x === "string" && x.length <= 128 && ID.test(x);
const block = (n) => Number.isSafeInteger(n) && n >= 0;
const label = (s) => typeof s === "string" && s.length > 0 && s.length <= 200;

export function checkAddress(a, sources, bad) {
  if (hasExactly(a, ["unknown"])) { if (!label(a.unknown)) bad("address: an unknown needs a reason"); return; }
  if (hasExactly(a, ["synthetic"])) { if (!id(a.synthetic)) bad("address: synthetic reference"); return; }
  // An address is copied from a named source. It is never typed from memory or generated.
  if (!hasExactly(a, ["value", "source_id"]) || !/^0x[0-9a-fA-F]{40}$/.test(a.value) || !sources.has(a.source_id)) bad("address: a value needs its source");
}

/** Throws at the first problem. The result is the same object. */
export function checkDossier(d) {
  const bad = (what) => fail("dossier_malformed", what);
  if (!hasExactly(d, ["schema", "dossier_id", "protocol_id", "network", "market", "synthetic", "support", "entities", "sources", "claims"]) || d.schema !== "dsi.dossier.v1") bad("fields");
  if (!id(d.dossier_id) || !id(d.protocol_id) || !id(d.market) || !/^[-a-z0-9]{3,8}:[-_a-zA-Z0-9]{1,32}$/.test(d.network) || typeof d.synthetic !== "boolean") bad("identity");
  // Supporting a deployment is a human decision elsewhere. A dossier can only say what it covers.
  if (!hasExactly(d.support, ["status", "reason"]) || !["research_only", "unsupported"].includes(d.support.status) || !label(d.support.reason)) bad("support");
  const sources = new Map(), entities = new Map(), claims = new Map();
  for (const s of d.sources) {
    if (!isObj(s) || unknownKeys(s, ["id", "upstream_group", "revision", "digest", "captured_at", "citation", "record_id"]).length || !id(s.id) || sources.has(s.id)) bad("source");
    if (!id(s.upstream_group) || !label(s.revision) || !DIGEST.test(s.digest) || !isUtc(s.captured_at)) bad(`source ${s.id}`);
    if (s.citation !== null && problems("citation", s.citation).length) bad(`source ${s.id}: citation`);
    if (!d.synthetic && s.citation === null) bad(`source ${s.id}: only a synthetic dossier can have a source without a citation`);
    sources.set(s.id, s);
  }
  for (const e of d.entities) {
    if (!hasExactly(e, ["id", "kind", "label", "network", "address"]) || !id(e.id) || entities.has(e.id) || !ENTITY_KINDS.includes(e.kind) || !label(e.label)) bad("entity");
    checkAddress(e.address, sources, (what) => bad(`entity ${e.id}: ${what}`));
    if (d.synthetic && "value" in e.address) bad(`entity ${e.id}: a synthetic dossier has no real address`);
    entities.set(e.id, e);
  }
  for (const c of d.claims) {
    if (!isObj(c) || !id(c.id) || claims.has(c.id)) bad("claim id");
    const no = (what) => bad(`claim ${c.id}: ${what}`);
    if (!hasExactly(c, ["id", "domain", "subject", "predicate", "object", "evidence_class", "effective", "known_at", "review_expires_at", "confidence", "source_ids", "derived_from", "replaces", "withdraws"])) no("fields");
    if (!DOMAINS.includes(c.domain) || !entities.has(c.subject) || !Object.hasOwn(PREDICATES, c.predicate) || !EVIDENCE_CLASSES.includes(c.evidence_class) || !CONFIDENCE.includes(c.confidence)) no("type");
    if (PREDICATES[c.predicate][0] === ENTITY ? !(hasExactly(c.object, ["entity"]) && entities.has(c.object.entity)) : !(hasExactly(c.object, ["name", "value"]) && label(c.object.name) && ["string", "number", "boolean"].includes(typeof c.object.value))) no("object");
    if (!hasExactly(c.effective, ["from_block", "to_block"]) || !block(c.effective.from_block) || (c.effective.to_block !== null && !(block(c.effective.to_block) && c.effective.to_block > c.effective.from_block))) no("effective range");
    if (!isUtc(c.known_at) || !isUtc(c.review_expires_at) || utcMs(c.review_expires_at) <= utcMs(c.known_at)) no("dates");
    if (!Array.isArray(c.source_ids) || c.source_ids.some((s) => !sources.has(s)) || new Set(c.source_ids).size !== c.source_ids.length || !Array.isArray(c.derived_from)) no("provenance");
    // Knowledge cannot be older than the capture it rests on.
    if (c.source_ids.some((s) => utcMs(sources.get(s).captured_at) > utcMs(c.known_at))) no("known before its source was captured");
    if (c.evidence_class === "observation" && !c.source_ids.length) no("an observation needs a source");
    if (c.evidence_class !== "observation" && c.evidence_class !== "hypothesis" && !c.source_ids.length && !c.derived_from.length) no("no provenance");
    if (typeof c.withdraws !== "boolean" || (c.withdraws && c.replaces === null)) no("withdrawal");
    claims.set(c.id, c);
  }
  for (const c of claims.values()) {
    for (const p of c.derived_from) if (!claims.has(p) || utcMs(claims.get(p).known_at) > utcMs(c.known_at)) bad(`claim ${c.id}: derived from a missing or later claim`);
    if (c.replaces !== null && !(claims.has(c.replaces) && c.replaces !== c.id && utcMs(claims.get(c.replaces).known_at) < utcMs(c.known_at))) bad(`claim ${c.id}: replaces a missing or later claim`);
  }
  return d;
}
export const dossierDigest = (d) => digest(checkDossier(d));
export const isDependency = (predicate) => PREDICATES[predicate][1];
export const isSingle = (predicate) => SINGLE.has(predicate);
