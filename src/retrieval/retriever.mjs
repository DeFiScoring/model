// Retrieval over two separate pools: released documents (#8) and code at one revision (#9).
//
//   filters -> arms -> fusion per pool -> optional rerank -> bounded merge -> support check -> recheck
//
// Filters run before ranking, after every cache read, and once more before the result is returned.
import { digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { utcMs } from "../intake/kit.mjs";
import { excluded } from "../knowledge/release/exclusion.mjs";
import { buildIndex, fuse } from "./rank.mjs";
import { pinOf, vectorProblem, vectorRank } from "./vectors.mjs";

export const ARMS = Object.freeze(["exact", "lexical", "hashed", "learned"]);
/** min_rerank lets the reranker alone decide what supports an answer. With null it only reorders. max_opposing is per claim and stance.
 * Chosen on the synthetic development queries. They are not validated on real research. */
export const DEFAULTS = Object.freeze({ arms: ["exact", "lexical"], depth: 50, rrf: 60, rerank_depth: 20, max_per_source: 3, max_pool_share: 0.7, min_coverage: 0.5, min_similarity: 0.6, min_rerank: null, max_opposing: 2, cache_size: 256 });

const HISTORICAL = ["rejected", "superseded"];
const sourceOf = (c) => (c.kind === "git" ? `${c.repo}:${c.path}` : c.source_id);
const trustOf = (p) => (p.pool === "code" ? "deterministic" : "reviewed");

/**
 * documents: { store, purpose, audience } from openReleaseStore().
 * code: { revision, chunks(), recheck?(ids) } with chunks { id, text, digest, citation, title?, valid_from? }, or null.
 * embedder, vectors, reranker: optional ports. reranker.score(query, texts, { signal }) returns one number per text.
 * exclusion: the evaluation exclusion port. Without it, nothing is eligible.
 */
export function createRetriever({ documents = null, code = null, exclusion, embedder = null, vectors = {}, reranker = null, config = {}, impact = null }) {
  const cfg = Object.freeze({ ...DEFAULTS, ...config });
  if (!cfg.arms.length || cfg.arms.some((a) => !ARMS.includes(a)) || (cfg.arms.includes("learned") && !embedder)) fail("usage", "retrieval_arms");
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
  function indexOf(name, docs) {
    const key = digest(docs.map((d) => [d.id, d.digest])), had = indexes.get(name);
    if (had?.key === key) return had.index;
    const index = buildIndex(docs);
    indexes.set(name, { key, index });
    // A code port that holds only the likely passages brings the word statistics of its whole pool.
    if (name === "code" && code.ranker) Object.assign(index, code.ranker(docs));
    return index;
  }

  async function rankPool(name, docs, query, scope, degraded, signal) {
    const index = indexOf(name, docs), lists = {};
    for (const arm of cfg.arms) {
      if (arm !== "learned") { lists[arm] = index[arm](query); continue; }
      const problem = vectorProblem(vectors[name], embedder, scope);
      if (problem) degraded.add(`${name}:${problem}`);
      else lists.learned = await vectorRank({ index: vectors[name], embedder, query, docs, query_prefix: embedder.query_prefix, signal });
    }
    let ranked = fuse(docs, lists, { constant: cfg.rrf, depth: cfg.depth });
    if (reranker && ranked.length) {
      const head = ranked.slice(0, cfg.rerank_depth), scores = await reranker.score(query, head.map((x) => docs[x.i].text), { signal });
      if (!Array.isArray(scores) || scores.length !== head.length || !scores.every(Number.isFinite)) degraded.add(`${name}:reranker_malformed`);
      else ranked = [...head.map((x, n) => ({ ...x, s: scores[n] })).sort((a, b) => b.s - a.s || b.score - a.score).map(({ s, ...x }, r) => ({ ...x, rerank: s, score: 1 / (cfg.rrf + r + 1) })), ...ranked.slice(cfg.rerank_depth).map((x, r) => ({ ...x, score: 1 / (cfg.rrf + head.length + r + 1) }))];
    }
    const exact = new Map(lists.exact?.map((x) => [x.i, x.score])), similar = new Map(lists.learned?.map((x) => [x.i, x.score]));
    // A rank says nothing about the other pool. How much of the query a passage covers does, so the merge uses both.
    return ranked.slice(0, cfg.depth).map((x) => {
      const covered = index.coverage(query, x.i), match = exact.get(x.i) ?? 0, close = similar.get(x.i) ?? 0;
      return { id: docs[x.i].id, score: x.score * (1 + Math.max(covered, match, close)), ranks: x.ranks, supported: cfg.min_rerank !== null ? x.rerank >= cfg.min_rerank : ((match === 1 || covered >= cfg.min_coverage) && index.about(query, x.i) >= cfg.min_coverage) || close >= cfg.min_similarity, named: match === 1, explains: index.related(query, x.i) && index.about(query, x.i) >= cfg.min_coverage, ...(x.rerank === undefined ? {} : { rerank: x.rerank }) };
    });
  }

  /**
   * Code often only has the name, and a document has the explanation. Together they support an answer that neither
   * supports alone. Only current passages of the final result count, so both halves reach the reader.
   */
  function joinSupport(kept, byId) {
    const now = kept.filter((x) => !HISTORICAL.includes(byId.get(x.id).state)), named = now.filter((x) => x.named), explains = now.filter((x) => x.explains);
    if (cfg.min_rerank !== null || !named.length || !explains.length) return kept;
    const partners = (x) => (named.includes(x) ? explains : explains.includes(x) ? named : []).map((y) => y.id);
    return kept.map((x) => (!x.supported && partners(x).length ? { ...x, supported: true, needs: partners(x) } : x));
  }
  /** Best first, with a cap for each source and for each pool, so one long document or one pool cannot fill the result. */
  function merge(lists, byId, k) {
    const all = Object.entries(lists).flatMap(([pool, l]) => l.map((x) => ({ ...x, pool }))).sort((a, b) => b.score - a.score || (a.id < b.id ? -1 : 1));
    const both = Object.values(lists).every((l) => l.some((x) => x.supported)), cap = both ? Math.max(1, Math.ceil(k * cfg.max_pool_share)) : k;
    const sources = new Map(), pools = {}, taken = [];
    for (const x of all) {
      if (taken.length === k) break;
      const s = sourceOf(byId.get(x.id).citation);
      if ((sources.get(s) ?? 0) >= cfg.max_per_source || (pools[x.pool] ?? 0) >= cap) continue;
      sources.set(s, (sources.get(s) ?? 0) + 1); pools[x.pool] = (pools[x.pool] ?? 0) + 1;
      taken.push(x);
    }
    return taken;
  }
  /**
   * The best passages of every stance that a claim in the result is missing, in addition to k. They are no more
   * relevant than the passage that brought them in. cut lists the ones above the limit.
   */
  function opposing(taken, docs, byId, ranked) {
    const claims = new Map(), score = new Map((ranked ?? []).map((x) => [x.id, x.score])), more = [], cut = [];
    for (const x of taken) { const { claim, stance } = byId.get(x.id); if (claim) { const c = claims.get(claim) ?? { stances: new Set(), supported: false }; c.stances.add(stance); c.supported ||= x.supported; claims.set(claim, c); } }
    for (const [claim, c] of claims) {
      const others = docs.filter((d) => d.claim === claim && !c.stances.has(d.stance)).sort((a, b) => (score.get(b.id) ?? 0) - (score.get(a.id) ?? 0) || (a.id < b.id ? -1 : 1)), n = {};
      for (const d of others) if ((n[d.stance] = (n[d.stance] ?? 0) + 1) > cfg.max_opposing) cut.push(d.id); else more.push({ id: d.id, score: 0, ranks: {}, supported: c.supported, pool: d.pool });
    }
    return { more, cut };
  }
  const present = (x, p, claims) => ({
    id: p.id, kind: p.pool === "code" ? "code" : ["proposed", "unclassified"].includes(p.state) ? "proposal" : "doc", source: p.citation, digest: p.digest, text: p.text, score: Number(x.score.toFixed(6)), ranks: x.ranks, supported: x.supported, ...(x.needs ? { support_needs: x.needs } : {}), ...(x.rerank === undefined ? {} : { rerank: x.rerank }),
    trust: trustOf(p), state: p.state, title: p.title ?? null, ...(p.pool === "documents" ? { access_class: p.access_class ?? null } : {}), confidence: p.confidence ?? null, valid_from: p.valid_from ?? null, review_expires_at: p.review_expires_at ?? null, original_ids: p.original_ids ?? [], injection_suspect: p.injection_suspect === true,
    ...(p.supersedes?.length ? { supersedes: p.supersedes } : {}), ...(p.claim ? { claim: p.claim, stance: p.stance, disputed: claims.get(p.claim).shown.size > 1 || claims.get(p.claim).hidden, ...(claims.get(p.claim).hidden && claims.get(p.claim).shown.size === 1 ? { other_side: "not_available" } : {}) } : {}),
  });

  const refused = (codeName, extra = {}) => ({ status: "refused", code: codeName, revision: code?.revision ?? null, release: null, passages: [], excluded: [], ...extra });

  /**
   * status "ok" means that at least one current passage supports the query. Otherwise the result is refused,
   * for example with "insufficient_evidence". The caller must then abstain.
   */
  async function search({ query, revision, release, as_of, k = 8, signal }) {
    signal?.throwIfAborted();
    if (typeof query !== "string" || !query.trim() || query.length > 4000 || !Number.isSafeInteger(k) || k < 1 || k > 50) return refused("invalid_query");
    const time = utcMs(as_of);
    if (Number.isNaN(time)) return refused("as_of_required");
    if (code && revision !== code.revision) return refused("revision_mismatch");
    let e;
    try { e = eligible(time); } catch (x) { return refused(x.code ?? "knowledge_unavailable"); }
    const { view, pools, out, hidden } = e, state = view && { generation: view.release.generation, manifest_sha256: view.release.manifest_sha256 };
    const base = { revision: code?.revision ?? null, release: state };
    if (release && digest(release) !== digest(state)) return refused("release_mismatch", base);

    const docs = [...pools.documents, ...pools.code], byId = new Map(docs.map((d) => [d.id, d]));
    if (byId.size !== docs.length) return refused("duplicate_passage_id", base);
    const key = digest({ pinned: pinned(), query, k, as_of, base, notice: view?.notice ?? null, eligible: docs.map((d) => [d.id, d.digest, d.state]) });
    const degraded = new Set();
    let entry = cache.get(key);
    if (entry && impact && !impact.isLive(entry.node)) entry = undefined;
    const cached = entry !== undefined;
    if (!cached) {
      const lists = {};
      if (pools.documents.length) lists.documents = await rankPool("documents", pools.documents, query, state, degraded, signal);
      if (pools.code.length) lists.code = await rankPool("code", pools.code, query, { revision: code.revision }, degraded, signal);
      signal?.throwIfAborted();
      const best = merge(lists, byId, k), { more, cut } = opposing(best, pools.documents, byId, lists.documents), all = [...best, ...more];
      // A model can order equal candidates differently next time, so the node also names what was found.
      entry = { taken: all, cut, node: `cache:${key}:${digest(all.map((x) => x.id)).slice(0, 16)}` };
      if (cfg.cache_size > 0 && !degraded.size && all.length) {
        if (cache.size >= cfg.cache_size) cache.delete(cache.keys().next().value);
        cache.set(key, entry);
        impact?.register({ id: entry.node, kind: "cache", parents: all.map((x) => x.id) });
      }
    }
    const { taken } = entry;
    out.push(...entry.cut.map((id) => ({ id, reason: "dispute_truncated" })));
    // A revocation or an index change can land while ranking runs.
    let live = new Set(taken.filter((x) => byId.has(x.id) && !excluded(exclusion, byId.get(x.id))).map((x) => x.id));
    try {
      const ids = (pool) => [...live].filter((id) => byId.get(id).pool === pool);
      live = new Set([...(view ? documents.store.recheck(view, ids("documents")).live : []), ...(code?.recheck ? code.recheck(ids("code")) : ids("code"))]);
    } catch (x) { return refused(x.code ?? "knowledge_unavailable", base); }
    for (const x of taken) if (!live.has(x.id)) out.push({ id: x.id, reason: "withdrawn_during_query" });
    const kept = joinSupport(taken.filter((x) => live.has(x.id)), byId), claims = new Map();
    for (const { id } of kept) { const p = byId.get(id); if (p.claim) { const c = claims.get(p.claim) ?? { shown: new Set(), hidden: false }; c.shown.add(p.stance); claims.set(p.claim, c); } }
    // The other side can be out of reach for this reader. The answer still says that there is one.
    for (const h of hidden) { const c = claims.get(h.claim); if (c && h.reason !== "revoked" && [...c.shown].some((s) => s !== h.stance)) c.hidden = true; }
    const passages = kept.map((x) => present(x, byId.get(x.id), claims));
    const result = { ...base, passages, excluded: out, cached, degraded: [...degraded].sort() };
    // A rejected or superseded finding is history. It cannot support an answer by itself.
    if (!passages.some((p) => p.supported && !HISTORICAL.includes(p.state))) return { ...refused(docs.length ? "insufficient_evidence" : "no_eligible_evidence"), ...result, passages: [], unsupported: passages.map((p) => p.id) };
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
