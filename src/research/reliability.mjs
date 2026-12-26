// Finds research that should not be relied on any more, and gives it to findGaps() as findings.
//
// A finding holds IDs and digests only, never text or a value from a source. A finding means "look at this" and not
// "this is wrong". A detector without its input is listed under not_checked, so that silence is never taken for health.
import { compare, digest } from "../lib/canonical.mjs";
import { fail, isObj, isUtc, utcMs } from "../intake/kit.mjs";
import { asOfGraph, auditScope, partsOf } from "../domain/protocols/graph-view.mjs";
import { grantAllows } from "../knowledge/release/record.mjs";
import { possibleConflicts } from "../retrieval/contradictions.mjs";

const DAY = 86_400_000, uniq = (xs) => [...new Set(xs.filter(Boolean))].sort(compare);
/** More passages than this in one topic are not compared with each other. The result says so. */
export const LIMITS = Object.freeze({ topic: 150, observed_days: 45 });
const PAST = ["rejected", "superseded"], NUMBER = /(?<![\p{L}\p{N}_-])\d[\d,.]*\s?(?:%|percent|basis points|bps|usd|eur|eth|seconds|minutes|hours|days|x\b)|[$€]\s?\d/iu;
/** What an entity of this kind has to state before anyone can follow its dependencies. */
const REQUIRED = Object.freeze({ deployment: ["deployed_on"], lending_market: ["priced_by", "accepts_collateral"], liquidity_pool: ["holds"], vault: ["allocates_to"], oracle: ["reads_from"], bridge: ["connects"], protocol: ["governed_by"], audit: ["covers"] });

const from = (rs) => ({ source_ids: uniq(rs.flatMap((r) => r.sources.map((s) => s.source_id))), record_ids: uniq(rs.flatMap((r) => r.sources.map((s) => s.record_id))) });
const item = (type, subject, evidence, o = {}) => ({ type, subject, evidence: evidence.map((e) => digest(e)).sort(compare), source_ids: [], record_ids: [], affected: [], age_days: 0, ...o });
/** A path or a name can hold any character. In a subject it becomes a digest when it is not a plain ID. */
const plain = (s) => (/^[\w.:/@-]{1,200}$/.test(s) ? s : `id-${digest(s).slice(0, 16)}`);
const age = (then, at) => Math.max(0, (utcMs(at) - utcMs(then)) / DAY);

function graphFindings(graph, at, withdrawn, limits) {
  const v = asOfGraph(graph, { at, known_at: at }, { withdrawn }), out = [], first = new Map(graph.sources.map((s) => [s.id, s.first_known_at]));
  // A document that is older than a change of the deployment or version that it describes.
  for (const e of v.entities.values()) {
    if (!["deployment", "protocol_version"].includes(e.kind)) continue;
    const replaced = (v.to.get(e.id) ?? []).filter((r) => r.predicate === "supersedes"), parts = new Set(partsOf(v, e.id)), own = v.relations.filter((r) => parts.has(r.subject));
    const changes = [...replaced, ...(e.kind === "deployment" ? own.filter((r) => r.predicate === "implemented_by" && v.excluded.some((x) => x.predicate === "implemented_by" && x.subject === r.subject && x.object !== r.object && ["ended", "replaced"].includes(x.reason))) : [])];
    if (!changes.length) continue;
    const last = changes.reduce((a, b) => (utcMs(b.effective.from) > utcMs(a.effective.from) ? b : a)), old = own.filter((r) => ["documented", "reported"].includes(r.evidence_status) && r.sources.every((s) => utcMs(first.get(s.source_id)) < utcMs(last.effective.from)));
    if (old.length) out.push(item("documentation_outdated", e.id, [last.id, ...uniq(old.flatMap((r) => r.sources.map((s) => s.digest)))], { ...from(old), affected: old.map((r) => r.id), age_days: age(last.effective.from, at) }));
  }
  for (const e of v.entities.values()) {
    if (e.kind === "contract" && auditScope(v, e.id).code === "implementation_unknown") out.push(item("dependency_unresolved", `${e.id} implemented_by`, [[e.id, "implemented_by"]], { affected: [e.id] }));
    // Code behind a proxy is judged through the proxy. Code that nothing runs any more needs no new audit.
    if (e.kind !== "contract" || [...v.relations, ...v.excluded].some((r) => r.predicate === "implemented_by" && r.object === e.id)) continue;
    const s = auditScope(v, e.id);
    if (s.status === "ok" && s.coverage === "outdated") out.push(item("audit_superseded", e.id, [s.code, ...s.audits.map((a) => a.relation_id)], { ...from(v.relations.filter((r) => s.audits.some((a) => a.relation_id === r.id))), affected: s.audits.map((a) => a.relation_id) }));
  }
  for (const c of v.conflicts) out.push(item("claims_contradict", c.slot, c.relation_ids, { ...from(v.relations.filter((r) => c.relation_ids.includes(r.id))), affected: c.relation_ids }));
  for (const e of v.entities.values()) for (const p of REQUIRED[e.kind] ?? []) if (!(v.from.get(e.id) ?? []).some((r) => r.predicate === p)) out.push(item("dependency_unresolved", `${e.id} ${p}`, [[e.id, p]], { affected: (v.from.get(e.id) ?? []).map((r) => r.id) }));
  // Code behind a proxy can change at any time, so an old observation is no evidence about today.
  for (const r of v.relations) if (r.predicate === "implemented_by" && age(r.known_at, at) > limits.observed_days) out.push(item("deployment_stale", `${r.subject} ${r.predicate}`, [r.id], { ...from([r]), affected: [r.id], age_days: age(r.known_at, at) }));
  for (const x of v.excluded) if (x.reason === "review_expired" && ["deployment_of", "deployed_on", "implemented_by", "part_of"].includes(x.predicate) && !v.relations.some((r) => r.subject === x.subject && r.predicate === x.predicate)) out.push(item("deployment_stale", `${x.subject} ${x.predicate}`, [x.relation_id], { source_ids: x.source_ids.filter((s) => !withdrawn.includes(s)), affected: [x.relation_id] }));
  for (const r of v.relations) if (typeof r.detail?.value === "number" && r.evidence_status !== "observed" && r.independent_groups.length < 2) out.push(item("number_unverified", r.id, [r.id], { ...from([r]), affected: [r.id] }));
  return { out, networks: new Set([...v.entities.values()].filter((e) => e.kind === "deployment").map((e) => e.network)) };
}

/** records: passages of a release view with their grant, see view() in the release store. */
function recordFindings(records, { at, uses, limits }) {
  const out = [], not_checked = [], byId = new Map(records.map((r) => [r.id, r])), about = (rs) => ({ record_ids: uniq(rs.map((r) => r.id)), source_ids: uniq(rs.map((r) => r.citation?.source_id)), affected: uniq(rs.map((r) => r.id)) }), now = records.filter((r) => !PAST.includes(r.source_state)), time = utcMs(at);
  for (const r of records) for (const u of uses) {
    const why = isObj(r.grant) ? grantAllows(r.grant, { ...u, at: time }) : "no_grant";
    if (why) out.push(item("content_unlicensed", `${r.id} ${u.use}`, [r.digest, u.use, why], about([r])));
  }
  for (const r of now) for (const d of r.depends_on ?? []) if (!byId.has(d) || PAST.includes(byId.get(d).source_state)) out.push(item("dependency_unresolved", `${r.id} ${d}`, [r.digest, d], about([r])));
  // One origin cannot confirm its own number, whatever state the source gives itself.
  for (const r of now) if (NUMBER.test(r.text) && (r.source_state !== "verified" || r.confidence === "low")) out.push(item("number_unverified", r.id, [r.digest], about([r])));
  const topics = new Map();
  for (const r of now) topics.set(r.topic ?? "", [...(topics.get(r.topic ?? "") ?? []), r]);
  for (const [topic, rs] of topics) {
    if (rs.length > limits.topic) { not_checked.push({ check: "claims_contradict", reason: "too_many_records_in_a_topic", topic_digest: digest(topic), records: rs.length }); continue; }
    for (const c of possibleConflicts(rs)) { const pair = c.ids.map((id) => byId.get(id)); out.push(item("claims_contradict", c.ids.join(" "), [c.kind, ...pair.map((p) => p.digest)], about(pair))); }
  }
  const sides = new Map();
  for (const r of now) if (r.claim) sides.set(r.claim, [...(sides.get(r.claim) ?? []), r]);
  for (const [claim, rs] of sides) if (new Set(rs.map((r) => r.stance)).size > 1) out.push(item("claims_contradict", claim, rs.map((r) => r.digest), about(rs)));
  return { out, not_checked };
}

/**
 * coverage: the evidence matrix of evaluation/network-coverage. chain_ids: slug -> CAIP-2 ID, to compare it with the graph.
 * A dimension without a finding or a source is a gap. A low confidence is one too, because someone has to look again.
 */
function networkFindings({ core, dimensions, networks }, chain_ids, drawn) {
  if (!Array.isArray(core) || !Array.isArray(dimensions) || !isObj(networks)) fail("reliability_input_malformed", "coverage");
  const out = [];
  for (const n of core) {
    for (const d of dimensions) { const x = networks[n]?.[d]; if (!x?.finding || !x.sources?.length || x.confidence === "low") out.push(item("network_uncovered", `${plain(n)} ${plain(d)}`, [n, d, x?.confidence ?? null])); }
    if (drawn && chain_ids && !drawn.has(chain_ids[n])) out.push(item("network_uncovered", `${plain(n)} deployments`, [n, "deployments"]));
  }
  return out;
}

/**
 * implementations: [{ id, revision, current, cites: [{ record_id, digest }] }]. current is false for code that a later
 * version replaced. Code that still follows old research is a problem, and so is research that only old code uses.
 */
function implementationFindings(implementations, records, withdrawn) {
  const out = [], byId = new Map(records.map((r) => [r.id, r])), gone = new Set(withdrawn), followed = new Set(implementations.filter((i) => i.current).flatMap((i) => i.cites.map((c) => c.record_id)));
  for (const i of implementations) for (const c of i.cites) {
    const r = byId.get(c.record_id), why = i.current ? (gone.has(c.record_id) ? "withdrawn" : !r ? "not_released" : PAST.includes(r.source_state) ? "superseded" : c.digest !== null && r.digest !== c.digest ? "other_version" : null) : r && !followed.has(c.record_id) ? "only_old_code" : null;
    if (why) out.push(item("implementation_outdated", `${plain(i.id)} ${plain(c.record_id)}`, [i.revision, c.digest, why], { record_ids: gone.has(c.record_id) ? [] : [c.record_id], withdrawn_ids: gone.has(c.record_id) ? [c.record_id] : [], affected: [i.id] }));
  }
  return out;
}
/** Which of these records a code pool names by ID. Only a literal mention counts. digests: record ID -> digest that the code was written for. */
export function citationsInCode(chunks, record_ids, digests = {}) {
  const files = new Map();
  for (const c of chunks) for (const id of record_ids) if (new RegExp(`(?<![\\w.-])${id.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w-])`).test(c.text)) { const key = `${c.citation.repo}:${c.citation.path}`, f = files.get(key) ?? { id: key, revision: c.citation.commit, cites: new Set() }; f.cites.add(id); files.set(key, f); }
  return [...files.values()].map((f) => ({ ...f, cites: [...f.cites].sort(compare).map((id) => ({ record_id: id, digest: digests[id] ?? null })) }));
}

/** Runs every detector that has its input. uses: [{ use, purpose, audience }] says what the records are used for. */
export function reliabilityFindings({ graph = null, records = null, uses = null, coverage = null, chain_ids = null, implementations = null, withdrawn = [], at, limits: given = {} }) {
  if (!isUtc(at)) fail("as_of_required");
  if (Object.entries(given).some(([k, n]) => !Object.hasOwn(LIMITS, k) || !Number.isFinite(n) || n < 0)) fail("reliability_input_malformed", "limits");
  const limits = { ...LIMITS, ...given }, out = [], not_checked = [], skip = (check, reason) => not_checked.push({ check, reason }), gone = new Set(withdrawn), live = records?.filter((r) => ![r.id, r.citation?.source_id, ...(r.lineage ?? [])].some((x) => gone.has(x))) ?? [];
  let drawn = null;
  if (graph) { const g = graphFindings(graph, at, withdrawn, limits); drawn = g.networks; out.push(...g.out); } else for (const c of ["documentation_outdated", "audit_superseded", "deployment_stale"]) skip(c, "no_graph");
  if (records) { const r = recordFindings(live, { at, uses: uses ?? [], limits }); out.push(...r.out); not_checked.push(...r.not_checked); }
  if (!records || !uses?.length) skip("content_unlicensed", records ? "no_uses" : "no_records");
  // Each of these looks at the graph and at the records. One of the two alone is half a check.
  for (const [has, reason] of [[records, "no_records"], [graph, "no_graph"]]) if (!has) for (const c of ["claims_contradict", "dependency_unresolved", "number_unverified"]) skip(c, reason);
  if (coverage) { out.push(...networkFindings(coverage, chain_ids, drawn)); if (!drawn || !chain_ids) skip("network_uncovered", "deployments_not_compared"); } else skip("network_uncovered", "no_coverage");
  if (implementations && records) out.push(...implementationFindings(implementations, live, withdrawn)); else skip("implementation_outdated", implementations ? "no_records" : "no_implementations");
  const unknown = (implementations ?? []).flatMap((i) => i.cites).filter((c) => c.digest === null).length;
  if (unknown) not_checked.push({ check: "implementation_outdated", reason: "cited_version_unknown", citations: unknown });
  return { findings: out.sort((a, b) => compare(a.type, b.type) || compare(a.subject, b.subject)), not_checked };
}
