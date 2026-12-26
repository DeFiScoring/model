// The graph at one time, as it was known at one time, and the questions it answers.
import { compare } from "../../lib/canonical.mjs";
import { fail, utcMs } from "../../intake/kit.mjs";
import { checkGraph, graphDigest, PREDICATES } from "./graph.mjs";

const group = (rs, key) => { const m = new Map(); for (const r of rs) { const k = key(r), l = m.get(k); if (l) l.push(r); else m.set(k, [r]); } return m; };

/**
 * source ID -> name of its origin. Sources of one upstream group are one origin. So are sources with the same bytes,
 * whatever group somebody wrote down for them, and everything that such a copy connects.
 */
function originsOf(sources) {
  const up = new Map(), root = (x) => { while (up.has(x)) x = up.get(x); return x; }, first = new Map();
  for (const s of sources) {
    const a = root(s.upstream_group), b = root(first.get(s.digest) ?? s.upstream_group);
    first.set(s.digest, s.upstream_group);
    // The smaller name wins, so the order of the sources does not matter.
    if (a !== b) up.set(...(compare(a, b) < 0 ? [b, a] : [a, b]));
  }
  return new Map(sources.map((s) => [s.id, root(s.upstream_group)]));
}
/** The same groups, each named after one that the reader can see. A copy that is gone still connects its groups. */
function visibleOrigins(sources, shown) {
  const all = originsOf(sources), name = new Map();
  for (const s of sources) if (shown.has(s.id)) { const o = all.get(s.id), had = name.get(o); if (had === undefined || compare(s.upstream_group, had) < 0) name.set(o, s.upstream_group); }
  return new Map([...shown.keys()].map((id) => [id, name.get(all.get(id))]));
}

/** Sources that were withdrawn, by their own ID or that of their record, or because they hold the same bytes as one. */
function withdrawnSources(graph, withdrawn) {
  const named = new Set(withdrawn), bytes = new Set(graph.sources.filter((s) => named.has(s.id) || named.has(s.record_id)).map((s) => s.digest));
  return new Set(graph.sources.filter((s) => bytes.has(s.digest)).map((s) => s.id));
}
/**
 * when: { at, known_at }. withdrawn: IDs of sources or knowledge records that were revoked.
 * A copy with the same bytes falls with them. hidden: records that this reader may not see. Their copies are not touched.
 * Nothing learned after known_at appears, not even as a reason. A change that was known but is not in force yet is
 * listed under scheduled.
 */
export function asOfGraph(graph, { at, known_at }, { withdrawn = [], hidden = [] } = {}) {
  checkGraph(graph);
  const time = utcMs(at), now = utcMs(known_at);
  if (Number.isNaN(time) || Number.isNaN(now)) fail("as_of_required", "at and known_at");
  const gone = withdrawnSources(graph, withdrawn), unseen = new Set(hidden), sources = new Map(graph.sources.filter((s) => utcMs(s.first_known_at) <= now && !gone.has(s.id) && !unseen.has(s.record_id)).map((s) => [s.id, s]));
  const known = graph.relations.filter((r) => utcMs(r.known_at) <= now), origins = visibleOrigins(graph.sources.filter((s) => utcMs(s.first_known_at) <= now), sources), replaced = new Set(known.map((r) => r.replaces).filter(Boolean)), current = [], hypotheses = [], scheduled = [], excluded = [];
  for (const r of known) {
    const live = r.sources.filter((x) => sources.has(x.source_id)), drop = (reason) => excluded.push({ relation_id: r.id, subject: r.subject, predicate: r.predicate, object: r.object, reason, source_ids: r.sources.map((x) => x.source_id) });
    if (replaced.has(r.id)) drop("replaced");
    else if (r.withdraws) continue;
    else if (r.sources.length && !live.length) drop("source_withdrawn");
    else if (utcMs(r.effective.from) > time) scheduled.push({ relation_id: r.id, subject: r.subject, predicate: r.predicate, object: r.object, from: r.effective.from });
    else if (r.effective.to !== null && utcMs(r.effective.to) <= time) drop("ended");
    else if (utcMs(r.review_expires_at) <= now) drop("review_expired");
    else (r.evidence_status === "unverified" ? hypotheses : current).push({ ...r, sources: live.map((x) => { const { upstream_group, revision, digest, citation, record_id } = sources.get(x.source_id); return { ...x, upstream_group, revision, digest, citation, record_id }; }), independent_groups: [...new Set(live.map((x) => origins.get(x.source_id)))].sort(compare) });
  }
  const conflicts = [...group(current.filter((r) => PREDICATES[r.predicate].single), (r) => `${r.subject} ${r.predicate}`)].filter(([, rs]) => new Set(rs.map((r) => r.object)).size > 1).map(([slot, rs]) => ({ slot, relation_ids: rs.map((r) => r.id).sort(compare) })), disputed = new Set(conflicts.flatMap((c) => c.relation_ids));
  for (const r of current) if (disputed.has(r.id)) r.disputed = true;
  // Only entities of a relation that was known by then. An entity alone would already give away what comes next.
  const seen = new Set([...current, ...hypotheses].flatMap((r) => [r.subject, r.object])), byId = (a, b) => compare(a.id, b.id), entities = new Map(graph.entities.filter((e) => seen.has(e.id)).map((e) => [e.id, e.address && "value" in e.address && !sources.has(e.address.source_id) ? { ...e, address: { unknown: "no source for the address at this time" } } : e]));
  current.sort(byId);
  return Object.freeze({
    schema: "dsi.graph-view.v1", graph_id: graph.graph_id, synthetic: graph.synthetic, at, known_at, entities, relations: current, hypotheses: hypotheses.sort(byId), conflicts: conflicts.sort((a, b) => compare(a.slot, b.slot)),
    scheduled: scheduled.sort((a, b) => compare(a.relation_id, b.relation_id)), excluded: excluded.sort((a, b) => compare(a.relation_id, b.relation_id)), from: group(current, (r) => r.subject), to: group(current, (r) => r.object),
  });
}

const abstain = (code) => ({ status: "abstained", code });
const answer = (view, id, fn) => (view.entities.has(id) ? { status: "ok", ...fn() } : abstain("unknown_entity"));
const depends = (r) => PREDICATES[r.predicate].depends, structure = (r) => PREDICATES[r.predicate].structure;

/**
 * A breadth-first walk over [entity, inherited]. An entity depends on its parts and on what the whole depends on, for
 * example the network of its deployment. It does not depend on the other parts of that whole. `inherited` marks an
 * entity that was reached as the whole of something, so the walk does not go down again from there.
 */
function walk(view, starts, next, listed = () => true) {
  const seen = new Set(starts.map(String)), queue = starts.map((s) => [s, [], false]), found = new Map(), origin = starts[0][0];
  for (const [state, path, disputed] of queue) for (const [r, to] of next(...state)) {
    if (seen.has(String(to))) continue;
    seen.add(String(to));
    const step = [to, [...path, r.id], disputed || r.disputed === true];
    queue.push(step);
    if (to[0] !== origin && !found.has(to[0]) && listed(to)) found.set(to[0], { entity: to[0], kind: view.entities.get(to[0]).kind, path: step[1], disputed: step[2] });
  }
  return [...found.values()];
}
const out = (view, id, test) => (view.from.get(id) ?? []).filter(test), into = (view, id, test) => (view.to.get(id) ?? []).filter(test);

/** Everything whose failure can reach this entity, with the relations along the way. */
export const dependenciesOf = (view, id) => answer(view, id, () => ({ dependencies: walk(view, [[id, false]], (x, inherited) => [...out(view, x, depends).map((r) => [r, [r.object, false]]), ...out(view, x, structure).map((r) => [r, [r.object, true]]), ...(inherited ? [] : into(view, x, structure).map((r) => [r, [r.subject, false]]))]) }));
/** Everything that a failure of this entity can reach. It is the same walk backwards. */
export const dependentsOf = (view, id) => answer(view, id, () => ({
  dependents: walk(view, [[id, false], [id, true]], (x, inherited) => (inherited ? into(view, x, structure).flatMap((r) => [[r, [r.subject, false]], [r, [r.subject, true]]]) : [...into(view, x, depends).flatMap((r) => [[r, [r.subject, false]], [r, [r.subject, true]]]), ...out(view, x, structure).map((r) => [r, [r.object, false]])]), ([, inherited]) => !inherited),
}));
/** The entity and all its parts: versions, deployments, contracts, markets. */
export const partsOf = (view, id) => [id, ...walk(view, [[id, false]], (x) => into(view, x, structure).map((r) => [r, [r.subject, false]])).map((x) => x.entity)];

const plain = (s) => s.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
/** Every entity with this ID, name, alias or address. A name can fit several, and then the caller has to choose by ID. */
export function findEntities(view, text) {
  const want = plain(text), hits = [...view.entities.values()].filter((e) => e.id === text || [e.label, ...e.aliases].some((n) => plain(n) === want) || (e.address && "value" in e.address && e.address.value.toLowerCase() === text.toLowerCase()));
  return hits.map(({ id, kind, label, network, version }) => ({ id, kind, label, network, version })).sort((a, b) => compare(a.id, b.id));
}

/**
 * Do the audits that we know of cover the code that runs now? An audit of an earlier implementation says nothing about
 * the current one. "covered" means only that an audit names this code. It is no statement about its safety.
 */
export function auditScope(view, contract) {
  const c = view.entities.get(contract);
  if (c?.kind !== "contract") return abstain(c ? "not_a_contract" : "unknown_entity");
  // A proxy can point to a proxy. The code that runs is at the end of the chain.
  const chain = [], old = [];
  let code = contract;
  for (;;) {
    const impl = (view.from.get(code) ?? []).filter((r) => r.predicate === "implemented_by"), past = [...view.excluded, ...view.hypotheses].filter((x) => x.predicate === "implemented_by" && x.subject === code);
    if (impl.some((r) => r.disputed)) return abstain("conflicting_implementation");
    // It was a proxy, and nobody knows what it runs now. An audit of the proxy itself does not answer that.
    if (!impl.length && past.length) return abstain("implementation_unknown");
    if (!impl.length) break;
    old.push(...past.filter((x) => x.reason === "ended").map((x) => x.object)); chain.push(code); code = impl[0].object;
    if (chain.includes(code)) return abstain("implementation_unknown");
  }
  const on = (id) => (view.to.get(id) ?? []).filter((r) => r.predicate === "covers");
  const superseded = (audit) => (view.to.get(audit) ?? []).some((r) => r.predicate === "supersedes"), audits = [
    ...on(code).map((r) => ({ audit: r.subject, relation_id: r.id, scope: "current_code", superseded: superseded(r.subject) })), ...chain.flatMap(on).map((r) => ({ audit: r.subject, relation_id: r.id, scope: "proxy_only", superseded: superseded(r.subject) })), ...[...new Set(old)].filter((x) => x !== code && !chain.includes(x)).flatMap(on).map((r) => ({ audit: r.subject, relation_id: r.id, scope: "earlier_code", superseded: superseded(r.subject) })),
  ];
  const live = audits.filter((a) => a.scope === "current_code" && !a.superseded);
  return { status: "ok", contract, code, audits, coverage: live.length ? "covered" : audits.some((a) => a.scope !== "proxy_only") ? "outdated" : "unknown" };
}
/** Incidents are history, and a correction changes what an incident report means. Current exposure needs its own evidence. */
export const incidentHistory = (view, id) => answer(view, id, () => ({ incidents: (view.to.get(id) ?? []).filter((r) => r.predicate === "affected").map((r) => ({ incident: r.subject, relation_id: r.id, corrections: (view.to.get(r.subject) ?? []).filter((x) => x.predicate === "corrects").map((x) => x.subject), current_exposure: "unknown" })) }));

/**
 * How many independent origins state this. Several relations can say the same, and their origins are counted once.
 * "corroborated" needs two origins. It is an upper limit, because a copy that nobody recorded as one still counts.
 */
export function supportFor(view, { subject, predicate, object }) {
  const same = view.relations.filter((r) => r.subject === subject && r.predicate === predicate && r.object === object), origins = [...new Set(same.flatMap((r) => r.independent_groups))].sort(compare);
  return same.length ? { status: "ok", relation_ids: same.map((r) => r.id), sources: new Set(same.flatMap((r) => r.sources.map((s) => s.source_id))).size, origins, support: origins.length > 1 ? "corroborated" : "single_origin", disputed: same.some((r) => r.disputed === true) } : abstain("not_stated");
}
/** What several entities have in common below them: a bridge, an oracle, a token or a contract that can reach all of them. */
export function sharedDependencies(view, wanted) {
  const ids = [...new Set(wanted)];
  const each = ids.map((id) => dependenciesOf(view, id)), bad = each.find((x) => x.status !== "ok");
  if (bad || ids.length < 2) return bad ?? abstain("two_entities_needed");
  const by = new Map();
  each.forEach((x, i) => { for (const d of x.dependencies) by.set(d.entity, [...(by.get(d.entity) ?? []), { of: ids[i], path: d.path }]); });
  return { status: "ok", shared: [...by].filter(([, v]) => v.length > 1).sort((a, b) => b[1].length - a[1].length || compare(a[0], b[0])).map(([entity, v]) => ({ entity, kind: view.entities.get(entity).kind, reaches: v })) };
}
/**
 * Every value that one slot had, by effective time, as it was known at known_at. For contract versions, governance or
 * prices over time. A relation that was replaced or that lost its sources is left out, because it is no history.
 */
export function timelineOf(graph, { subject, predicate, known_at }, { withdrawn = [] } = {}) {
  if (!Object.hasOwn(PREDICATES, predicate)) fail("unknown_predicate");
  const v = asOfGraph(graph, { at: known_at, known_at }, { withdrawn }), rows = [...v.relations, ...v.hypotheses, ...v.scheduled, ...v.excluded.filter((x) => ["ended", "review_expired"].includes(x.reason))].map((x) => x.relation_id ?? x.id);
  const list = graph.relations.filter((r) => rows.includes(r.id) && r.subject === subject && r.predicate === predicate).sort((a, b) => utcMs(a.effective.from) - utcMs(b.effective.from) || compare(a.id, b.id));
  return list.length ? { status: "ok", steps: list.map((r) => ({ relation_id: r.id, object: r.object, ...r.effective, known_at: r.known_at, evidence_status: r.evidence_status, state: v.scheduled.some((x) => x.relation_id === r.id) ? "scheduled" : v.excluded.find((x) => x.relation_id === r.id)?.reason ?? (r.evidence_status === "unverified" ? "hypothesis" : "current") })) } : abstain("not_stated");
}

/** Relations that lose every source, in the form that the research gaps read. */
export function invalidated(graph, { withdrawn, cause, at }) {
  const dead = withdrawnSources(graph, withdrawn);
  return graph.relations.filter((r) => r.sources.length && r.sources.every((x) => dead.has(x.source_id))).map((r) => ({ relation_id: r.id, subject: r.subject, cause, at, source_ids: r.sources.map((x) => x.source_id).sort(compare) }));
}

/**
 * Entity port for retrieval (#12). It finds the entities that a question names and the released records that carry
 * evidence about them or their parts. The time of the question is used for both clocks.
 * available: IDs of the records that the reader may see. An entity that only other records mention is not named.
 */
export function graphEntities(graph, { withdrawn = () => [] } = {}) {
  const views = new Map(), base = graphDigest(graph);
  const linked = [...new Set(graph.sources.map((s) => s.record_id).filter(Boolean))];
  const viewAt = (as_of, available) => {
    const gone = [...withdrawn()].sort(compare), hidden = available ? linked.filter((id) => !available.has(id)) : [], key = JSON.stringify([as_of, gone, hidden]);
    if (!views.has(key)) { if (views.size > 32) views.clear(); views.set(key, asOfGraph(graph, { at: as_of, known_at: as_of }, { withdrawn: gone, hidden })); }
    return views.get(key);
  };
  const recordsIn = (view, id) => [...new Set(partsOf(view, id).flatMap((x) => [...(view.from.get(x) ?? []), ...(view.to.get(x) ?? [])]).flatMap((r) => r.sources.map((s) => s.record_id)).filter(Boolean))].sort(compare);
  return Object.freeze({
    state: () => [base, [...withdrawn()].sort(compare)],
    /** null when the entity was not known at this time. */
    records(id, as_of, available = null) { const v = viewAt(as_of, available); return v.entities.has(id) ? recordsIn(v, id) : null; },
    match(query, as_of, available = null) {
      const v = viewAt(as_of, available), text = ` ${plain(query)} `, names = new Map();
      for (const e of v.entities.values()) for (const n of new Set([e.label, ...e.aliases].map(plain))) if (n.length > 2 && text.includes(` ${n} `)) names.set(n, [...(names.get(n) ?? []), e.id]);
      // "Example Lend V3" also contains "Example Lend". The longer name is what the question means.
      const longest = [...names].filter(([n]) => ![...names.keys()].some((m) => m !== n && ` ${m} `.includes(` ${n} `))), ids = [...new Set(longest.flatMap(([, x]) => x))].sort(compare);
      return { entities: ids, ambiguous: longest.filter(([, x]) => x.length > 1).map(([n]) => n).sort(compare), records: [...new Set(ids.flatMap((x) => recordsIn(v, x)))].sort(compare) };
    },
  });
}
