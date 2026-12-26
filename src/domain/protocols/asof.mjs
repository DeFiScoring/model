// The state of a dossier at one block, as it was known at one time.
import { canonical, compare } from "../../lib/canonical.mjs";
import { fail, utcMs } from "../../intake/kit.mjs";
import { visibleOrigins } from "./origins.mjs";
import { checkDossier, EVIDENCE_CLASSES, isDependency, isSingle } from "./dossier.mjs";

/**
 * Independent support of each claim: the upstream groups that its evidence ends in. Two sources with one upstream
 * or the same bytes count once. A conclusion needs all its premises, so it is only as well supported as the weakest one.
 * The weakest evidence class of a claim and its premises comes with it, so a calculation on a guess stays a guess.
 * Claims in a circle, and what was derived from them, never get a value and are missing from the result. A source of
 * their own does not help them, because one premise is still unproven.
 */
function supportOf(claims, sources, origins) {
  const support = new Map(), rank = (k) => EVIDENCE_CLASSES.indexOf(k);
  for (let changed = true; changed;) {
    changed = false;
    for (const c of claims) {
      const premises = c.derived_from.map((p) => support.get(p));
      if (support.has(c.id) || premises.includes(undefined)) continue;
      const parts = premises.map((p) => p.groups), own = [...new Set(c.source_ids.filter((s) => sources.has(s)).map((s) => origins.get(s)))].sort(compare);
      if (own.length || !parts.length) parts.push(own);
      support.set(c.id, { groups: parts.reduce((x, y) => (y.length < x.length ? y : x)), weakest: [c.evidence_class, ...premises.map((p) => p.weakest)].reduce((x, y) => (rank(y) > rank(x) ? y : x)) });
      changed = true;
    }
  }
  return support;
}

/**
 * query: { block, known_at }. withdrawn: IDs of sources or knowledge records that were revoked.
 *
 * Anything learned after known_at is not mentioned at all, not even as an exclusion. Otherwise a replay of the
 * past would reveal what happened next. A change that was known but not yet in force is listed as scheduled.
 */
export function asOf(dossier, { block, known_at }, { withdrawn = [] } = {}) {
  checkDossier(dossier);
  const now = utcMs(known_at);
  if (!Number.isSafeInteger(block) || block < 0 || Number.isNaN(now)) fail("as_of_required", "block and known_at");
  const gone = new Set(withdrawn);
  const sources = new Map(dossier.sources.filter((s) => utcMs(s.captured_at) <= now && !gone.has(s.id) && !gone.has(s.record_id)).map((s) => [s.id, s]));
  const known = dossier.claims.filter((c) => utcMs(c.known_at) <= now);
  const excluded = [], byId = new Map(dossier.claims.map((c) => [c.id, c])), recordsOf = (ids) => ids.map((id) => dossier.sources.find((s) => s.id === id).record_id).filter(Boolean);
  /** The sources of a claim and of everything it was derived from. */
  const roots = (c) => { const seen = new Set([c.id]), out = new Set(); for (const id of seen) { const x = byId.get(id); x.source_ids.forEach((s) => out.add(s)); x.derived_from.forEach((p) => seen.add(p)); } return [...out].sort(compare); };
  const drop = (c, reason) => { excluded.push({ claim_id: c.id, reason, source_ids: roots(c), record_ids: recordsOf(roots(c)) }); return false; };

  // A claim stands while a source of its own stands, or every claim it was derived from.
  const standing = new Map(known.map((c) => [c.id, c])), replaced = new Set(known.filter((c) => c.replaces !== null).map((c) => c.replaces));
  for (const c of known) if (replaced.has(c.id)) standing.delete(c.id) && drop(c, "replaced");
  for (let changed = true; changed;) {
    changed = false;
    for (const c of [...standing.values()]) {
      const own = c.source_ids.some((s) => sources.has(s)), lost = c.source_ids.length > 0 && !own;
      if (c.derived_from.some((p) => !standing.has(p)) || (lost && !c.derived_from.length)) { standing.delete(c.id); drop(c, lost ? "source_withdrawn" : "premise_lost"); changed = true; }
    }
  }
  const scheduled = [], current = new Map();
  for (const c of standing.values()) {
    if (c.withdraws) continue;
    if (c.effective.from_block > block) scheduled.push({ claim_id: c.id, from_block: c.effective.from_block });
    else if (c.effective.to_block !== null && c.effective.to_block <= block) drop(c, "ended");
    else if (utcMs(c.review_expires_at) <= now) drop(c, "review_expired");
    else current.set(c.id, c);
  }
  // A conclusion holds only while each premise holds, at this block and before its review date.
  for (let changed = true; changed;) { changed = false; for (const c of [...current.values()]) if (c.derived_from.some((p) => !current.has(p))) { current.delete(c.id); drop(c, "premise_lost"); changed = true; } }
  const support = supportOf([...current.values()], sources, visibleOrigins(dossier.sources.filter((s) => utcMs(s.captured_at) <= now), sources)), claims = [];
  for (const c of current.values()) {
    if (!support.has(c.id)) { drop(c, "circular"); continue; }
    claims.push({ ...c, independent_groups: support.get(c.id).groups, weakest_class: support.get(c.id).weakest, root_source_ids: roots(c), root_record_ids: recordsOf(roots(c)), sources: c.source_ids.filter((s) => sources.has(s)).map((s) => { const { id, upstream_group, revision, digest, citation, record_id } = sources.get(s); return { id, upstream_group, revision, digest, citation, ...(record_id ? { record_id } : {}) }; }) });
  }
  claims.sort((a, b) => compare(a.id, b.id));

  const slots = new Map();
  for (const c of claims) {
    const slot = isSingle(c.predicate) ? `${c.subject} ${c.predicate}` : ["parameter", "tokenomics"].includes(c.predicate) ? `${c.subject} ${c.predicate} ${c.object.name}` : null;
    if (slot) slots.set(slot, [...(slots.get(slot) ?? []), c]);
  }
  const conflicts = [...slots].filter(([, cs]) => new Set(cs.map((c) => canonical(c.object))).size > 1).map(([slot, cs]) => ({ slot, claim_ids: cs.map((c) => c.id) }));
  const disputed = new Set(conflicts.flatMap((x) => x.claim_ids));
  for (const c of claims) if (disputed.has(c.id)) c.disputed = true;
  // An address is knowledge too. It is shown only while its source is known and not withdrawn.
  const entities = dossier.entities.filter((e) => claims.some((c) => c.subject === e.id || c.object.entity === e.id)).map((e) => ("value" in e.address && !sources.has(e.address.source_id) ? { ...e, address: { unknown: "no source for the address at this time" } } : e));
  const edge = (c) => ({ from: c.subject, predicate: c.predicate, to: c.object.entity, claim_id: c.id, evidence_class: c.evidence_class, weakest_class: c.weakest_class, confidence: c.confidence, independent_groups: c.independent_groups, sources: c.sources, derived_from: c.derived_from, ...(c.disputed ? { disputed: true } : {}) });
  const links = claims.filter((c) => "entity" in c.object), guess = (c) => c.weakest_class === "hypothesis" || !c.independent_groups.length;
  return {
    schema: "dsi.dossier-view.v1", dossier_id: dossier.dossier_id, protocol_id: dossier.protocol_id, network: dossier.network, market: dossier.market, synthetic: dossier.synthetic, support: dossier.support,
    block, known_at, entities,
    claims, edges: links.filter((c) => !guess(c)).map(edge),
    // Links without evidence. They are ideas to check and no part of the graph.
    hypothetical_edges: links.filter(guess).map(edge),
    conflicts, scheduled: scheduled.sort((a, b) => compare(a.claim_id, b.claim_id)), excluded: excluded.sort((a, b) => compare(a.claim_id, b.claim_id)),
  };
}

/** Everything a failure could reach `entity` from, with the claims along the way. Incidents are not dependencies. */
export function dependencies(view, entity) {
  const found = new Map(), queue = [[entity, []]];
  while (queue.length) {
    const [at, via] = queue.shift();
    for (const e of view.edges) if (e.from === at && isDependency(e.predicate) && e.to !== entity && !found.has(e.to)) { const path = [...via, e.claim_id]; found.set(e.to, { entity: e.to, kind: view.entities.find((x) => x.id === e.to).kind, path }); queue.push([e.to, path]); }
  }
  return [...found.values()];
}
/** Feeds of one oracle that end in one upstream group. They fail together, whatever their number. */
export function sharedUpstreams(view, oracle) {
  const by = new Map();
  for (const c of view.claims) if (c.subject === oracle && c.predicate === "reads_from") for (const d of view.claims) if (d.subject === c.object.entity && d.predicate === "relies_on_service") by.set(d.object.entity, (by.get(d.object.entity) ?? new Set()).add(c.object.entity));
  return [...by].filter(([, feeds]) => feeds.size > 1).map(([upstream, feeds]) => ({ upstream, feeds: [...feeds].sort(compare) }));
}

/** An incident is history. Whether it matters now needs its own current evidence, and without that the answer is unknown. */
export const incidents = (view) => view.claims.filter((c) => c.predicate === "affected_by").map((c) => ({ incident: c.object.entity, subject: c.subject, claim_id: c.id, current_exposure: "unknown" }));

/** What changed between two views of one dossier. */
export function compareViews(a, b) {
  if (a.dossier_id !== b.dossier_id) fail("different_dossiers");
  const A = new Set(a.claims.map((c) => c.id)), B = new Set(b.claims.map((c) => c.id));
  return { added: [...B].filter((x) => !A.has(x)), removed: [...A].filter((x) => !B.has(x)) };
}
