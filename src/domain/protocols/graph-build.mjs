// Builds a graph from released records. A person writes down each relation with the words that support it. This module
// checks that the words are in the record, and takes everything else about the source from the record itself.
import { compare, digest, fail, isObj } from "../../intake/kit.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { checkGraph } from "./graph.mjs";

const flat = (s) => s.replace(/\s+/g, " ").trim(), NEEDED = ["id", "subject", "predicate", "object", "evidence_status", "support", "effective", "known_at", "review_expires_at"], OTHER = ["detail", "replaces", "withdraws"];
/** Shorter words than this fit almost anywhere. */
const MIN_QUOTE = 12;

/** Records with a common ancestor or the same text are one origin. */
function groupsOf(passages) {
  const groups = [];
  for (const p of passages) {
    const own = new Set([...(p.lineage ?? [p.citation.source_id]), p.digest]), near = groups.filter((g) => [...own].some((x) => g.keys.has(x)));
    for (const g of near) groups.splice(groups.indexOf(g), 1);
    groups.push({ keys: new Set([...own, ...near.flatMap((g) => [...g.keys])]), ids: [p.id, ...near.flatMap((g) => g.ids)] });
  }
  return new Map(groups.flatMap((g) => g.ids.map((id) => [id, `origin.${digest([...g.ids].sort(compare)).slice(0, 16)}`])));
}

/**
 * passages: view().passages of the release store. assertions: [{ id, subject, predicate, object, evidence_status,
 * support: [{ record_id, quote }], effective, known_at, review_expires_at, detail?, replaces?, withdraws? }].
 * previous: the last graph. Its relations have to be there unchanged, because a correction is a new relation.
 * Returns { graph, problems }. With one problem there is no graph.
 */
export function buildGraph({ graph_id, passages, entities, assertions, previous = null, synthetic = false }) {
  const byId = new Map(passages.map((p) => [p.id, p])), problems = [], used = new Set(), no = (id, reason) => { problems.push({ id: String(id), reason }); return null; };
  const locate = (id, { record_id, quote } = {}) => {
    const p = byId.get(record_id);
    if (!p) return no(id, "record_not_released");
    if (typeof quote !== "string" || flat(quote).length < MIN_QUOTE) return no(id, "quote_too_short");
    const at = p.text.indexOf(quote);
    if (at < 0) return no(id, "quote_not_in_record");
    used.add(record_id);
    return { source_id: record_id, locator: `characters ${at} to ${at + quote.length}` };
  };
  const relations = assertions.map((a) => {
    if (!isObj(a) || NEEDED.some((k) => !Object.hasOwn(a, k)) || Object.keys(a).some((k) => ![...NEEDED, ...OTHER].includes(k)) || !Array.isArray(a.support)) return no(a?.id, "assertion_malformed");
    const { support, ...r } = a, states = support.map((s) => byId.get(s?.record_id)?.source_state);
    // A record can say that something was replaced. It is then no evidence that it still holds.
    if (a.evidence_status !== "unverified" && states.some((s) => ["rejected", "superseded"].includes(s))) no(a.id, "source_state_not_usable");
    if (a.evidence_status === "observed" && !states.includes("verified")) no(a.id, "observation_not_verified");
    return { detail: null, replaces: null, withdraws: false, ...r, sources: support.map((s) => locate(a.id, s)).filter(Boolean) };
  }).filter(Boolean);
  for (const e of entities) if (e?.address && "value" in e.address) {
    const p = byId.get(e.address.source_id);
    if (!p) no(e.id, "record_not_released"); else if (!p.text.toLowerCase().includes(String(e.address.value).toLowerCase())) no(e.id, "address_not_in_record"); else used.add(p.id);
  }
  const have = new Map(relations.map((r) => [r.id, digest(r)]));
  for (const r of previous?.relations ?? []) if (have.get(r.id) !== digest(r)) no(r.id, "history_rewritten");
  if (problems.length) return { graph: null, problems };
  const origins = groupsOf(passages), sources = [...used].sort(compare).map((id) => { const p = byId.get(id); return { id, upstream_group: origins.get(id), revision: p.citation.revision ?? p.citation.commit, digest: p.digest, first_known_at: p.valid_from, citation: p.citation, record_id: id }; });
  const graph = { schema: "dsi.protocol-graph.v1", graph_id, synthetic, sources, entities, relations };
  try { return { graph: checkGraph(graph), problems }; } catch (e) { if (e instanceof DsiError) return { graph: null, problems: [{ id: graph_id, reason: e.message }] }; throw e; }
}
/** Like buildGraph(), for code that cannot continue without a graph. */
export function mustBuildGraph(input) { const { graph, problems } = buildGraph(input); return graph ?? fail("graph_not_supported", `${problems.length} problems, first: ${problems[0].reason}`); }
