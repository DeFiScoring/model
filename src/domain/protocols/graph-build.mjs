// Builds a graph from released records. A person writes down each relation with the words that support it. This module
// checks that the words are in the record, and takes everything else about the source from the record itself.
import { compare, digest, fail, isObj, utcMs } from "../../intake/kit.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { checkGraph } from "./graph.mjs";

const flat = (s) => s.replace(/\s+/g, " ").trim(), NEEDED = ["id", "subject", "predicate", "object", "evidence_status", "support", "effective", "known_at", "review_expires_at"], OTHER = ["detail", "replaces", "withdraws"];
/** Shorter words than this fit almost anywhere. */
const MIN_QUOTE = 12;

/**
 * Records with a common ancestor or the same text are one origin. before: sources of the previous graph. They keep what
 * was known about their origin, also when their record is gone, so that a withdrawal never makes two origins out of one.
 */
function groupsOf(passages, before) {
  const groups = [], have = new Set(passages.map((p) => p.id)), old = new Map(before.map((s) => [s.id, s]));
  const items = [...passages.map((p) => ({ id: p.id, keys: [...(p.lineage ?? [p.citation.source_id]), p.digest], old: old.get(p.id) })), ...before.filter((s) => !have.has(s.id)).map((s) => ({ id: s.id, keys: [s.digest], old: s }))];
  for (const x of items) {
    const own = new Set([...x.keys, ...(x.old ? [x.old.digest, x.old.upstream_group] : [])]), near = groups.filter((g) => [...own].some((k) => g.keys.has(k)));
    for (const g of near) groups.splice(groups.indexOf(g), 1);
    groups.push({ keys: new Set([...own, ...near.flatMap((g) => [...g.keys])]), ids: [x.id, ...near.flatMap((g) => g.ids)], names: [...(x.old ? [x.old.upstream_group] : []), ...near.flatMap((g) => g.names)] });
  }
  return new Map(groups.flatMap((g) => { const name = [...g.names].sort(compare)[0] ?? `origin.${digest([...g.ids].sort(compare)).slice(0, 16)}`; return g.ids.map((id) => [id, name]); }));
}

/**
 * passages: view().passages of the release store. assertions: [{ id, subject, predicate, object, evidence_status,
 * support: [{ record_id, quote }], effective, known_at, review_expires_at, detail?, replaces?, withdraws? }].
 * previous: the last graph. Its entities and relations are carried over unchanged, also when a source was withdrawn since
 * then, because a view leaves those out by itself. A correction is a new relation. entities and assertions are then
 * only what is new.
 * Returns { graph, problems, weakened }. With one problem there is no graph. weakened lists carried relations with a
 * source that is no longer released, or that another record replaced.
 */
export function buildGraph({ graph_id, passages, entities, assertions, previous = null, synthetic = false }) {
  const byId = new Map(passages.map((p) => [p.id, p])), problems = [], used = new Set(), no = (id, reason) => { problems.push({ id: String(id), reason }); return null; };
  // A record can say that something was replaced, and another record can replace it. Neither is evidence that it still holds.
  const replaced = new Set(passages.flatMap((p) => p.supersedes ?? [])), past = (p) => replaced.has(p.id) || ["rejected", "superseded"].includes(p.source_state);
  const locate = (id, { record_id, quote } = {}) => {
    const p = byId.get(record_id);
    if (!p) return no(id, "record_not_released");
    if (typeof quote !== "string" || flat(quote).length < MIN_QUOTE) return no(id, "quote_too_short");
    const at = p.text.indexOf(quote);
    if (at < 0) return no(id, "quote_not_in_record");
    used.add(record_id);
    return { source_id: record_id, locator: `characters ${at} to ${at + quote.length}` };
  };
  const made = assertions.map((a) => {
    if (!isObj(a) || NEEDED.some((k) => !Object.hasOwn(a, k)) || Object.keys(a).some((k) => ![...NEEDED, ...OTHER].includes(k)) || !Array.isArray(a.support)) return no(a?.id, "assertion_malformed");
    const { support, ...r } = a, from = support.map((s) => byId.get(s?.record_id)).filter(Boolean), until = from.map((p) => p.review_expires_at ?? null);
    if (a.evidence_status !== "unverified" && from.some(past)) no(a.id, "source_state_not_usable");
    if (a.evidence_status === "observed" && !from.some((p) => p.source_state === "verified")) no(a.id, "observation_not_verified");
    if (until.length && until.every((t) => t !== null && utcMs(t) < utcMs(a.review_expires_at))) no(a.id, "review_outlasts_its_sources");
    return { detail: null, replaces: null, withdraws: false, ...r, sources: support.map((s) => locate(a.id, s)).filter(Boolean) };
  }).filter(Boolean);
  for (const e of entities) if (e?.address && "value" in e.address) {
    const p = byId.get(e.address.source_id), value = String(e.address.value);
    // Forty digits inside a longer number, such as a transaction hash, are no address.
    if (!p) no(e.id, "record_not_released"); else if (past(p)) no(e.id, "source_state_not_usable"); else if (!/^0x[0-9a-f]{40}$/i.test(value) || !new RegExp(`(?<![0-9a-z])${value}(?![0-9a-z])`, "i").test(p.text)) no(e.id, "address_not_in_record"); else used.add(p.id);
  }
  /** Adds what is new. The same ID with another content would rewrite what the graph said before. */
  const carry = (old, fresh) => { const out = new Map(old.map((x) => [x.id, x])); for (const x of fresh) if (!out.has(x?.id)) out.set(x?.id, x); else if (digest(out.get(x.id)) !== digest(x)) no(x.id, "history_rewritten"); return [...out.values()]; };
  const known = new Set((previous?.relations ?? []).map((r) => r.id)), twice = made.map((r) => r.id).filter((id, i, all) => all.indexOf(id) !== i);
  for (const id of twice) no(id, "assertion_listed_twice");
  const relations = carry(previous?.relations ?? [], made), all = carry(previous?.entities ?? [], entities), before = previous?.sources ?? [];
  // A record ID stands for one text. Another text under it is no source for what was quoted before.
  for (const s of before) if (byId.has(s.id) && byId.get(s.id).digest !== s.digest) no(s.id, "record_text_changed");
  if (problems.length) return { graph: null, problems, weakened: [] };
  const origins = groupsOf(passages, before), had = new Set(before.map((s) => s.id));
  const sources = [...before.map((s) => ({ ...s, upstream_group: origins.get(s.id) })), ...[...used].filter((id) => !had.has(id)).map((id) => { const p = byId.get(id); return { id, upstream_group: origins.get(id), revision: p.citation.revision ?? p.citation.commit, digest: p.digest, first_known_at: p.valid_from, citation: p.citation, record_id: id }; })].sort((a, b) => compare(a.id, b.id));
  const weak = (r) => r.sources.flatMap(({ source_id: id }) => (!byId.has(id) ? [{ relation_id: r.id, source_id: id, reason: "not_released" }] : past(byId.get(id)) ? [{ relation_id: r.id, source_id: id, reason: "replaced" }] : []));
  const graph = { schema: "dsi.protocol-graph.v1", graph_id, synthetic, sources, entities: all, relations }, weakened = relations.filter((r) => known.has(r.id)).flatMap(weak);
  try { return { graph: checkGraph(graph), problems, weakened }; } catch (e) { if (e instanceof DsiError) return { graph: null, problems: [{ id: graph_id, reason: e.message }], weakened: [] }; throw e; }
}
/** Like buildGraph(), for code that cannot continue without a graph. */
export function mustBuildGraph(input) { const { graph, problems } = buildGraph(input); return graph ?? fail("graph_not_supported", `${problems.length} problems, first: ${problems[0].reason}`); }
