// Opens what `dsi ask` reads (#13): the code index (#9), released research (#8) and the retriever over both (#12).
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { readBlobs } from "../git/objects.mjs";
import { loadIndex } from "../index/store.mjs";
import { exclusionList } from "../knowledge/release/exclusion.mjs";
import { openReleaseStore } from "../knowledge/release/store.mjs";
import { fail } from "../lib/errors.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { codePool } from "../retrieval/code-pool.mjs";
import { createRetriever } from "../retrieval/retriever.mjs";
import { createRepositoryFacts } from "./facts.mjs";
import { createRetrievalEvidence } from "./retrieval.mjs";
import { buildCache, cacheKey, cacheServes, loadCache, questionPort, saveCache } from "./search-cache.mjs";

const isList = (v) => Array.isArray(v) && v.every((x) => typeof x === "string" && x.length <= 200);
function readJson(file, code) { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return fail("usage", code); } }
/** The evaluation exclusion list of #4: { version, ids, digests, families }. An empty list is allowed, but someone has to have written it. */
export function readExclusion(file) {
  if (!existsSync(file)) fail("unavailable", "exclusion_list_required", "the evaluation owner supplies it");
  const x = readJson(file, "bad_exclusion_list");
  if (typeof x?.version !== "string" || !x.version || Object.keys(x).some((k) => !["version", "ids", "digests", "families"].includes(k)) || ![x.ids ?? [], x.digests ?? [], x.families ?? []].every(isList)) fail("usage", "bad_exclusion_list");
  return exclusionList(x);
}
export const exclusionFor = (file, env) => readExclusion(file ?? path.join(storeDir("research", env), "exclusion.v1.json"));
const KNOWLEDGE = ["dir", "watermark", "keyring", "channel", "purpose", "audience"];
/** FILE: { dir, watermark, keyring, channel, purpose, audience }, as for openReleaseStore(). */
function openKnowledge(file, exclusion, now) {
  const k = readJson(file, "bad_knowledge_file");
  if (KNOWLEDGE.some((f) => !k?.[f]) || Object.keys(k).some((f) => !KNOWLEDGE.includes(f))) fail("usage", "bad_knowledge_file", KNOWLEDGE.join(", "));
  return { store: openReleaseStore({ dir: k.dir, watermark: k.watermark, keyring: k.keyring, channel: k.channel, exclusion, now }), purpose: k.purpose, audience: k.audience };
}

/**
 * Returns { facts, source, timing }. Code is searched with the stored word index of search-cache.mjs, which is made on the first
 * search of a revision. Research is never stored here: each search opens the signed release again and checks its revocations.
 */
export function openSources({ clone, repo, revision, release, exclusion_file, knowledge_file, env, clock, now, limit, config, use_cache = true, tick = () => performance.now() }) {
  const timing = {}, timed = (name, f) => { const t = tick(); try { return f(); } finally { timing[name] = (timing[name] ?? 0) + tick() - t; } };
  const exclusion = exclusionFor(exclusion_file, env);
  if (release !== "none" && !knowledge_file) fail("unavailable", "release_store_required", "pass --knowledge FILE");
  const dir = storeDir("code-index", env), { index, digest: index_digest } = timed("load_index", () => loadIndex(dir, repo, revision));
  const documents = release === "none" ? null : openKnowledge(knowledge_file, exclusion, clock);
  const read = (paths) => { const blobs = readBlobs(clone, paths.map((p) => index.files[p].blob)); return new Map(paths.map((p) => [p, blobs.get(index.files[p].blob)])); };
  let port = null, stored = null, whole = null;
  const all = () => whole ??= timed("cut_all_passages", () => codePool({ index, read }));
  const stale = (e) => e?.code === "search_cache_differs";
  function code(query) {
    if (!use_cache || !cacheServes(config)) return all();
    const key = cacheKey({ index, index_digest, exclusion });
    const build = () => {
      const built = timed("build_word_index", () => buildCache({ index, chunks: all().chunks(), exclusion }));
      // A full disk or a read-only store costs time on the next question. This one can still be answered.
      try { saveCache(dir, key, built); } catch { timing.word_index_not_saved = 1; }
      whole = null;
      return built;
    };
    stored ??= timed("load_word_index", () => loadCache(dir, key, index)) ?? build();
    const ask = () => timed("choose_passages", () => questionPort({ cache: stored, index, read, query, depth: config?.depth }));
    try { return ask(); } catch (e) { if (!stale(e)) throw e; stored = build(); return ask(); }
  }
  let last = null;
  function evidence(query) {
    const pool = code(query);
    if (pool !== last) port = createRetrievalEvidence({ retriever: createRetriever({ documents, code: pool, exclusion, ...(config ? { config } : {}) }), clone, now, ...(limit ? { limit } : {}) });
    last = pool;
    return port;
  }
  return {
    facts: createRepositoryFacts({ index, clone, exclusion, now }), timing,
    size: { files: Object.keys(index.files).length, passages: () => stored?.head.ids.length ?? whole?.chunks().length ?? null },
    source: {
      search: async (q) => { const p = evidence(q.question), t = tick(); try { return await p.search(q); } finally { timing.rank = (timing.rank ?? 0) + tick() - t; } },
      verify: (c, text, o) => timed("verify", () => (port ?? evidence("")).verify(c, text, o)),
    },
  };
}
