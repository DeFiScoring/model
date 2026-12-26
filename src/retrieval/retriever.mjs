// Retrieval over two separate pools: released documents (#8) and code at one revision (#9).
//
//   filters -> arms -> fusion per pool -> optional rerank -> bounded merge -> support check -> recheck
//
// Filters run before ranking, after every cache read, and once more before the result is returned.
import { digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { utcMs } from "../intake/kit.mjs";
import { excluded } from "../knowledge/release/exclusion.mjs";
import { possibleConflicts } from "./contradictions.mjs";
import { filterProblem, matches } from "./filters.mjs";
import { answerForm, partsOfQuestion, withSubject } from "./question.mjs";
import { buildIndex, fuse, literals } from "./rank.mjs";
import { pinOf, vectorProblem, vectorRank } from "./vectors.mjs";

export const ARMS = Object.freeze(["exact", "lexical", "hashed", "learned", "symbol", "entity"]);
/** min_rerank lets the reranker alone decide what supports an answer. With null it only reorders. max_opposing is per claim and stance.
 * Chosen on the synthetic development queries. They are not validated on real research. */
export const DEFAULTS = Object.freeze({ arms: ["exact", "lexical"], depth: 50, rrf: 60, rerank_depth: 20, max_per_source: 3, max_pool_share: 0.7, min_coverage: 0.45, min_similarity: 0.6, min_rerank: null, max_opposing: 2, absent_weight: 0.5, names: true, answer_form: true, parts: true, cache_size: 256 });

const HISTORICAL = ["rejected", "superseded"];
const sourceOf = (c) => (c.kind === "git" ? `${c.repo}:${c.path}` : c.source_id);
const trustOf = (p) => (p.pool === "code" ? "deterministic" : p.decision_checked === true ? "reviewed" : "simulated");

/**
 * documents: { store, purpose, audience } from openReleaseStore().
 * code: { revision, chunks(), recheck?(ids) } with chunks { id, text, digest, citation, title?, valid_from? }, or null.
 * embedder, vectors, reranker: optional ports. reranker.score(query, texts, { signal }) returns one number per text.
 * entities: optional port with match(query, as_of, available), records(id, as_of, available) and state(), from graphEntities() (#19).
 * exclusion: the evaluation exclusion port. Without it, nothing is eligible.
 */
export function createRetriever({ documents = null, code = null, exclusion, embedder = null, vectors = {}, reranker = null, entities = null, config = {}, impact = null }) {
  const cfg = Object.freeze({ ...DEFAULTS, ...config });
  if (!cfg.arms.length || cfg.arms.some((a) => !ARMS.includes(a)) || (cfg.arms.includes("learned") && !embedder) || (cfg.arms.includes("entity") && !entities)) fail("usage", "retrieval_arms");
  if (cfg.min_rerank !== null && !reranker) fail("usage", "reranker_required", "min_rerank needs one");
  const cache = new Map(), indexes = new Map(), intact = new WeakSet();
  /** Checked once for a frozen chunk, and every time for one that can change. */
  const chunkIntact = (c) => intact.has(c) || (sha256(c.text) === c.digest && (!Object.isFrozen(c) || Boolean(intact.add(c))));
  const pinned = () => digest({ cfg, reranker: reranker ? { name: reranker.name, version: reranker.version } : null, embedder: embedder ? pinOf(embedder) : null, vectors: Object.entries(vectors).map(([k, v]) => [k, v.model, v.scope]), exclusion: exclusion?.digest ?? null });

  /** Eligible passages of both pools for one question time, with a reason for every passage left out. */
  function eligible(as_of) {
    const out = [], hidden = [], pools = { documents: [], code: [] };
    const view = documents ? documents.store.view({ use: "rag", purpose: documents.purpose, audience: documents.audience }) : null;
    if (view) {
      out.push(...view.excluded);
      hidden.push(...(view.hidden ?? []).filter((p) => utcMs(p.valid_from) <= as_of));
      // Evaluation material is removed first, so that it cannot replace or dispute anything.
      const visible = view.passages.filter((p) => (utcMs(p.valid_from) <= as_of || !out.push({ id: p.id, reason: "not_yet_valid" })) && (!excluded(exclusion, p) || !out.push({ id: p.id, reason: "evaluation_material" })));
      // A successor that was withdrawn or has expired does not make the old text right again.
      const replaced = new Set([...visible, ...hidden].flatMap((p) => p.supersedes ?? []));
      for (const p of visible) {
        if (utcMs(p.review_expires_at) <= as_of) { out.push({ id: p.id, reason: "review_expired" }); hidden.push({ id: p.id, reason: "review_expired", claim: p.claim, stance: p.stance }); }
        else pools.documents.push({ ...p, pool: "documents", state: replaced.has(p.id) ? "superseded" : p.source_state });
      }
    }
    for (const c of code?.chunks() ?? []) {
      if (c.citation?.kind !== "git" || c.citation.commit !== code.revision) out.push({ id: c.id, reason: "wrong_revision" });
      else if (c.valid_from !== undefined && !(utcMs(c.valid_from) <= as_of)) out.push({ id: c.id, reason: "not_yet_valid" });
      else if (!chunkIntact(c)) out.push({ id: c.id, reason: "text_changed" });
      else if (excluded(exclusion, c)) out.push({ id: c.id, reason: "evaluation_material" });
      else pools.code.push({ ...c, pool: "code", state: "current" });
    }
    return { view, pools, out, hidden };
  }
  /** Everything of a passage that ranking reads. A new title alone changes what is found. */
  const searched = (d) => [d.digest, d.title ?? null, d.topic ?? null, d.original_ids ?? [], d.symbols ?? [], d.citation.path ?? null];
  function indexOf(name, docs) {
    const key = digest(docs.map((d) => [d.id, ...searched(d)])), had = indexes.get(name);
    if (had?.key === key) return had.index;
    const index = buildIndex(docs, { previous: had?.index ?? null });
    indexes.set(name, { key, index });
    // A code port that holds only the likely passages brings the word statistics of its whole pool.
    if (name === "code" && code.ranker) Object.assign(index, code.ranker(docs));
    return index;
  }

  async function rankPool(name, docs, { text: query, search: wide, names: asked }, scope, degraded, signal, named) {
    const index = indexOf(name, docs), lists = {}, names = cfg.names ? asked : [], form = cfg.answer_form ? answerForm(query) : null, strict = cfg.names && cfg.arms.includes("exact") && literals(query).length > 0;
    for (const arm of cfg.arms) {
      // What the graph links to a named entity. This helps the order and never supports an answer by itself.
      if (arm === "entity") { lists.entity = name === "documents" ? docs.flatMap((d, i) => (named.has(d.id) ? [{ i, score: 1 }] : [])).sort((a, b) => index.coverage(query, b.i) - index.coverage(query, a.i) || (docs[a.i].id < docs[b.i].id ? -1 : 1)) : []; continue; }
      if (arm !== "learned") { lists[arm] = index[arm](wide); continue; }
      const problem = vectorProblem(vectors[name], embedder, scope);
      if (problem) degraded.add(`${name}:${problem}`);
      else lists.learned = await vectorRank({ index: vectors[name], embedder, query: wide, docs, query_prefix: embedder.query_prefix, signal });
    }
    let ranked = fuse(docs, lists, { constant: cfg.rrf, depth: cfg.depth });
    if (reranker && ranked.length) {
      const head = ranked.slice(0, cfg.rerank_depth), scores = await reranker.score(wide, head.map((x) => docs[x.i].text), { signal });
      if (!Array.isArray(scores) || scores.length !== head.length || !scores.every(Number.isFinite)) degraded.add(`${name}:reranker_malformed`);
      else ranked = [...head.map((x, n) => ({ ...x, s: scores[n] })).sort((a, b) => b.s - a.s || b.score - a.score).map(({ s, ...x }, r) => ({ ...x, rerank: s, score: 1 / (cfg.rrf + r + 1) })), ...ranked.slice(cfg.rerank_depth).map((x, r) => ({ ...x, score: 1 / (cfg.rrf + head.length + r + 1) }))];
    }
    const exact = new Map(lists.exact?.map((x) => [x.i, x.score])), similar = new Map(lists.learned?.map((x) => [x.i, x.score]));
    // A rank says nothing about the other pool. How much of the query a passage covers does, so the merge uses both.
    return ranked.slice(0, cfg.depth).map((x) => {
      const covered = index.coverage(query, x.i, cfg.absent_weight), match = exact.get(x.i) ?? 0, close = similar.get(x.i) ?? 0, about = index.about(query, x.i, cfg.absent_weight) >= cfg.min_coverage;
      // A passage about another version, or one without a number for "how many", does not answer, however many words it shares.
      const fits = index.holds(names, x.i) && !(strict && match === 0) && (form === null || form(docs[x.i].text));
      return { id: docs[x.i].id, score: x.score * (1 + Math.max(covered, match, close)), ranks: x.ranks, supported: cfg.min_rerank !== null ? x.rerank >= cfg.min_rerank : fits && (((match === 1 || covered >= cfg.min_coverage) && about) || close >= cfg.min_similarity), named: match === 1, explains: index.holds(names, x.i) && (form === null || form(docs[x.i].text)) && index.related(query, x.i) && about, ...(x.rerank === undefined ? {} : { rerank: x.rerank }) };
    });
  }

  /**
   * Code often only has the name, and a document has the explanation. Together they support an answer that neither
   * supports alone. Only current passages of the final result count, so both halves reach the reader. Both halves have
   * to belong to the same part of the question.
   */
  function joinSupport(kept, byId) {
    const now = kept.filter((x) => !HISTORICAL.includes(byId.get(x.id).state));
    const partners = (x, n) => (cfg.min_rerank !== null || !now.includes(x) ? [] : now.filter((y) => (x.by[n].named ? y.by[n].explains : x.by[n].explains && y.by[n].named)).map((y) => y.id));
    return kept.map((x) => {
      const alone = x.by.map((b) => b.supported), pairs = x.by.map((_, n) => (alone[n] ? [] : partners(x, n))), needs = [...new Set(pairs.flat())];
      return { ...x, supported: alone.some(Boolean) || needs.length > 0, parts: x.by.flatMap((_, n) => (alone[n] || pairs[n].length ? [n] : [])), ...(!alone.some(Boolean) && needs.length ? { needs } : {}) };
    });
  }
  const NOT = Object.freeze({ supported: false, named: false, explains: false }), flags = ({ supported, named, explains }) => ({ supported, named, explains });
  /**
   * The best of every part in turn, up to k. by[n] says what a passage does for part n, so support for one part is
   * never taken for support of another. The cap for each source and the merging of copies hold for the whole result.
   */
  function interleave(found, byId, k) {
    const out = new Map(), texts = new Map(), sources = new Map(), of = (x) => out.get(x.id) ?? (byId.get(x.id).claim ? undefined : out.get(texts.get(copyKey(byId.get(x.id)))));
    const join = (had, x, n) => { had.by[n] = flags(x); const copies = [...new Set([...(had.copies ?? []), x.id, ...(x.copies ?? [])])].filter((id) => id !== had.id); if (copies.length) had.copies = copies; };
    for (let r = 0; r < k; r++) for (const [n, list] of found.entries()) {
      const x = list[r], had = x && of(x);
      if (!x || had) { if (had) join(had, x, n); continue; }
      const p = byId.get(x.id), s = sourceOf(p.citation);
      if (out.size === k || (sources.get(s) ?? 0) >= cfg.max_per_source) continue;
      sources.set(s, (sources.get(s) ?? 0) + 1);
      out.set(x.id, { ...x, by: found.map((_, m) => (m === n ? flags(x) : NOT)) });
      if (!p.claim) texts.set(copyKey(p), x.id);
    }
    // A passage that was taken for one part can also say something about another, further down in its list.
    for (const [n, list] of found.entries()) for (const x of list) { const had = of(x); if (had) join(had, x, n); }
    return [...out.values()].map((x) => ({ ...x, supported: x.by.some((b) => b.supported) }));
  }
  /** Two passages are copies only when the reader has to treat them alike. */
  const copyKey = (p) => digest([p.pool, p.state, p.digest, p.confidence ?? null, p.access_class ?? null, p.injection_suspect === true, p.supersedes ?? []]);
  /** Best first, with a cap for each source and for each pool, so one long document or one pool cannot fill the result. */
  function merge(lists, byId, k) {
    const all = Object.entries(lists).flatMap(([pool, l]) => l.map((x) => ({ ...x, pool }))).sort((a, b) => b.score - a.score || (a.id < b.id ? -1 : 1));
    const both = Object.values(lists).every((l) => l.some((x) => x.supported)), cap = both ? Math.max(1, Math.ceil(k * cfg.max_pool_share)) : k;
    const sources = new Map(), pools = {}, taken = [], texts = new Map();
    for (const x of all) {
      // The same text from another place is a second citation of one passage. A claim is left alone, because each side has to stay visible.
      const p = byId.get(x.id), twin = p.claim ? undefined : texts.get(copyKey(p));
      if (twin) { (twin.copies ??= []).push(x.id); continue; }
      if (taken.length === k) continue;
      const s = sourceOf(byId.get(x.id).citation);
      if ((sources.get(s) ?? 0) >= cfg.max_per_source || (pools[x.pool] ?? 0) >= cap) continue;
      sources.set(s, (sources.get(s) ?? 0) + 1); pools[x.pool] = (pools[x.pool] ?? 0) + 1;
      taken.push(x);
      if (!p.claim) texts.set(copyKey(p), x);
    }
    return taken;
  }
  /**
   * The best passages of every stance that a claim in the result is missing, in addition to k. They are no more
   * relevant than the passage that brought them in. cut lists the ones above the limit.
   */
  function opposing(taken, docs, byId, ranked) {
    const claims = new Map(), score = new Map((ranked ?? []).map((x) => [x.id, x.score])), more = [], cut = [];
    for (const x of taken) { const { claim, stance } = byId.get(x.id); if (claim) { const c = claims.get(claim) ?? { stances: new Set(), by: x.by.map(() => NOT) }; c.stances.add(stance); c.by = c.by.map((b, n) => (x.by[n].supported ? { ...NOT, supported: true } : b)); claims.set(claim, c); } }
    for (const [claim, c] of claims) {
      const others = docs.filter((d) => d.claim === claim && !c.stances.has(d.stance)).sort((a, b) => (score.get(b.id) ?? 0) - (score.get(a.id) ?? 0) || (a.id < b.id ? -1 : 1)), n = {};
      for (const d of others) if ((n[d.stance] = (n[d.stance] ?? 0) + 1) > cfg.max_opposing) cut.push(d.id); else more.push({ id: d.id, score: 0, ranks: {}, supported: c.by.some((b) => b.supported), by: c.by, pool: d.pool });
    }
    return { more, cut };
  }
  /**
   * Groups of sources without a common ancestor. This is an upper limit for independent support: two sources can copy
   * a third one that nobody recorded here.
   */
  function originsOf(ps) {
    let groups = [];
    for (const p of ps) { const own = new Set(p.pool === "code" ? [`${p.citation.repo}@${p.citation.commit}`] : p.lineage ?? [p.citation.source_id]), near = groups.filter((g) => [...own].some((s) => g.has(s))); groups = [...groups.filter((g) => !near.includes(g)), new Set([...own, ...near.flatMap((g) => [...g])])]; }
    return groups.length;
  }
  const copyOf = (id, p) => ({ id, source: p.citation, original_ids: p.original_ids ?? [], ...(p.pool === "documents" ? { access_class: p.access_class ?? null, decision_checked: p.decision_checked === true } : {}) });
  const present = (x, p, claims, live, byId) => ({
    id: p.id, kind: p.pool === "code" ? "code" : ["proposed", "unclassified"].includes(p.state) ? "proposal" : "doc", source: p.citation, digest: p.digest, text: p.text, score: Number(x.score.toFixed(6)), ranks: x.ranks, supported: x.supported, ...(x.needs ? { support_needs: x.needs } : {}), ...(x.copies?.some((c) => live.has(c)) ? { copies: x.copies.filter((c) => live.has(c)).map((c) => copyOf(c, byId.get(c))) } : {}), ...(x.rerank === undefined ? {} : { rerank: x.rerank }),
    trust: trustOf(p), state: p.state, title: p.title ?? null, ...(p.pool === "documents" ? { access_class: p.access_class ?? null, decision_checked: p.decision_checked === true } : {}), confidence: p.confidence ?? null, valid_from: p.valid_from ?? null, review_expires_at: p.review_expires_at ?? null, original_ids: p.original_ids ?? [], injection_suspect: p.injection_suspect === true,
    ...(p.supersedes?.length ? { supersedes: p.supersedes } : {}), ...(p.claim ? { claim: p.claim, stance: p.stance, disputed: claims.get(p.claim).shown.size > 1 || claims.get(p.claim).hidden, ...(claims.get(p.claim).hidden && claims.get(p.claim).shown.size === 1 ? { other_side: "not_available" } : {}) } : {}),
  });

  const refused = (codeName, extra = {}) => ({ status: "refused", code: codeName, revision: code?.revision ?? null, release: null, passages: [], excluded: [], ...extra });

  /**
   * status "ok" means that at least one current passage supports the query. Otherwise the result is refused,
   * for example with "insufficient_evidence". The caller must then abstain.
   */
  async function search({ query, revision, release, as_of, k = 8, filters = {}, signal }) {
    signal?.throwIfAborted();
    if (typeof query !== "string" || !query.trim() || query.length > 4000 || !Number.isSafeInteger(k) || k < 1 || k > 50) return refused("invalid_query");
    const time = utcMs(as_of);
    if (Number.isNaN(time)) return refused("as_of_required");
    if (filterProblem(filters) || (filters.entities && !entities)) return refused("invalid_filter");
    if (code && revision !== code.revision) return refused("revision_mismatch");
    let e;
    try { e = eligible(time); } catch (x) { return refused(x.code ?? "knowledge_unavailable"); }
    const { view, pools, out, hidden } = e, state = view && { generation: view.release.generation, manifest_sha256: view.release.manifest_sha256 };
    const base = { revision: code?.revision ?? null, release: state };
    if (release && digest(release) !== digest(state)) return refused("release_mismatch", base);

    let named = { entities: [], ambiguous: [], records: [] };
    const wanted = new Set(), available = new Set(pools.documents.map((p) => p.id));
    if (entities) try {
      named = entities.match(query, as_of, available);
      for (const id of filters.entities ?? []) { const r = entities.records(id, as_of, available); if (r === null) return refused("unknown_entity", base); r.forEach((x) => wanted.add(x)); }
    } catch (x) { return refused(x.code ?? "entities_unavailable", base); }
    let filtered = 0;
    if (Object.keys(filters).length) for (const name of ["documents", "code"]) pools[name] = pools[name].filter((p) => {
      if (matches(p, filters, wanted)) return true;
      // A filter must not make a dispute look settled.
      if (p.claim) hidden.push({ id: p.id, reason: "filtered", claim: p.claim, stance: p.stance });
      filtered++; return false;
    });
    const docs = [...pools.documents, ...pools.code], byId = new Map(docs.map((d) => [d.id, d]));
    if (byId.size !== docs.length) return refused("duplicate_passage_id", base);
    const key = digest({ pinned: pinned(), query, k, filters, entities: entities ? [entities.state(), named] : null, as_of, base, notice: view?.notice ?? null, eligible: docs.map((d) => [d.id, d.state, ...searched(d), d.claim ?? null, d.stance ?? null, copyKey(d)]) }), linked = new Set(named.records);
    const degraded = new Set(), parts = withSubject(cfg.parts ? partsOfQuestion(query) : [query]);
    let entry = cache.get(key);
    if (entry && impact && !impact.isLive(entry.node)) entry = undefined;
    const cached = entry !== undefined;
    if (!cached) {
      const found = [], ranked = [];
      for (const part of parts) {
        const lists = {};
        if (pools.documents.length) lists.documents = await rankPool("documents", pools.documents, part, state, degraded, signal, linked);
        if (pools.code.length) lists.code = await rankPool("code", pools.code, part, { revision: code.revision }, degraded, signal, linked);
        signal?.throwIfAborted();
        found.push(merge(lists, byId, k)); ranked.push(...(lists.documents ?? []));
      }
      const best = parts.length > 1 ? interleave(found, byId, k) : found[0].map((x) => ({ ...x, by: [flags(x)] })), { more, cut } = opposing(best, pools.documents, byId, ranked), all = [...best, ...more];
      // A model can order equal candidates differently next time, so the node also names what was found.
      entry = { taken: all, cut, answered: found.map((l) => l.some((x) => x.supported && !HISTORICAL.includes(byId.get(x.id).state))), node: `cache:${key}:${digest(all.map((x) => x.id)).slice(0, 16)}` };
      if (cfg.cache_size > 0 && !degraded.size && all.length) {
        if (cache.size >= cfg.cache_size) cache.delete(cache.keys().next().value);
        cache.set(key, entry);
        impact?.register({ id: entry.node, kind: "cache", parents: all.flatMap((x) => [x.id, ...(x.copies ?? [])]) });
      }
    }
    const { taken } = entry;
    out.push(...entry.cut.map((id) => ({ id, reason: "dispute_truncated" })));
    // A revocation or an index change can land while ranking runs.
    const shown = taken.flatMap((x) => [x.id, ...(x.copies ?? [])]);
    let live = new Set(shown.filter((id) => byId.has(id) && !excluded(exclusion, byId.get(id))));
    try {
      const ids = (pool) => [...live].filter((id) => byId.get(id).pool === pool);
      live = new Set([...(view ? documents.store.recheck(view, ids("documents")).live : []), ...(code?.recheck ? code.recheck(ids("code")) : ids("code"))]);
    } catch (x) { return refused(x.code ?? "knowledge_unavailable", base); }
    for (const id of shown) if (!live.has(id)) out.push({ id, reason: "withdrawn_during_query" });
    const kept = joinSupport(taken.filter((x) => live.has(x.id)), byId), claims = new Map();
    for (const { id } of kept) { const p = byId.get(id); if (p.claim) { const c = claims.get(p.claim) ?? { shown: new Set(), hidden: false }; c.shown.add(p.stance); claims.set(p.claim, c); } }
    // The other side can be out of reach for this reader. The answer still says that there is one.
    for (const h of hidden) { const c = h.claim ? claims.get(h.claim) : undefined; if (c && h.reason !== "revoked" && [...c.shown].some((s) => s !== h.stance)) c.hidden = true; }
    const passages = kept.map((x) => present(x, byId.get(x.id), claims, live, byId)), current = passages.filter((p) => p.supported && !HISTORICAL.includes(p.state));
    const result = {
      ...base, passages, evidence: { passages: current.length, origins: originsOf(current.flatMap((p) => [p, ...(p.copies ?? [])]).map((p) => byId.get(p.id))) }, possible_conflicts: possibleConflicts(passages.filter((p) => !HISTORICAL.includes(p.state))),
      ...(entities ? { entities: { matched: named.entities, ambiguous: named.ambiguous } } : {}), ...(Object.keys(filters).length ? { filtered } : {}), ...(parts.length > 1 ? { parts: parts.map(({ text }, n) => { const by = current.filter((p) => kept.find((x) => x.id === p.id).parts.includes(n)).map((p) => p.id); return { query: text, status: by.length ? "supported" : entry.answered[n] ? "not_shown" : "insufficient_evidence", passages: by }; }) } : {}), excluded: out, cached, degraded: [...degraded].sort(),
    };
    // A rejected or superseded finding is history. It cannot support an answer by itself.
    if (!current.length) return { ...refused(docs.length ? "insufficient_evidence" : "no_eligible_evidence"), ...result, passages: [], possible_conflicts: [], unsupported: passages.map((p) => p.id) };
    return { status: "ok", ...result };
  }

  /** The current text behind a citation, or a refusal. A citation that was not released cannot be resolved. */
  function resolve(source, { as_of } = {}) {
    let e;
    try { e = eligible(as_of === undefined ? Date.now() : utcMs(as_of)); } catch (x) { return { ok: false, code: x.code ?? "knowledge_unavailable" }; }
    const want = digest(source), p = [...e.pools.documents, ...e.pools.code].find((x) => digest(x.citation) === want);
    return p ? { ok: true, id: p.id, digest: p.digest, text: p.text, state: p.state } : { ok: false, code: "citation_not_available" };
  }
  return Object.freeze({ search, resolve, config: cfg });
}
