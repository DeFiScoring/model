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

const isList = (v) => Array.isArray(v) && v.every((x) => typeof x === "string" && x.length <= 200);
function readJson(file, code) { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return fail("usage", code); } }
/** The evaluation exclusion list of #4: { version, ids, digests, families }. An empty list is allowed, but someone has to have written it. */
export function readExclusion(file) {
  if (!existsSync(file)) fail("unavailable", "exclusion_list_required", "the evaluation owner supplies it");
  const x = readJson(file, "bad_exclusion_list");
  if (typeof x?.version !== "string" || !x.version || Object.keys(x).some((k) => !["version", "ids", "digests", "families"].includes(k)) || ![x.ids ?? [], x.digests ?? [], x.families ?? []].every(isList)) fail("usage", "bad_exclusion_list");
  return exclusionList(x);
}
const KNOWLEDGE = ["dir", "watermark", "keyring", "channel", "purpose", "audience"];
/** FILE: { dir, watermark, keyring, channel, purpose, audience }, as for openReleaseStore(). */
function openKnowledge(file, exclusion, now) {
  const k = readJson(file, "bad_knowledge_file");
  if (KNOWLEDGE.some((f) => !k?.[f]) || Object.keys(k).some((f) => !KNOWLEDGE.includes(f))) fail("usage", "bad_knowledge_file", KNOWLEDGE.join(", "));
  return { store: openReleaseStore({ dir: k.dir, watermark: k.watermark, keyring: k.keyring, channel: k.channel, exclusion, now }), purpose: k.purpose, audience: k.audience };
}

/**
 * Returns { facts, source }. The retriever is built on the first search, because reading a large repository takes
 * seconds and many questions never need it.
 */
export function openSources({ clone, repo, revision, release, exclusion_file, knowledge_file, env, clock, now, limit, config }) {
  const exclusion = readExclusion(exclusion_file ?? path.join(storeDir("research", env), "exclusion.v1.json"));
  if (release !== "none" && !knowledge_file) fail("unavailable", "release_store_required", "pass --knowledge FILE");
  const { index } = loadIndex(storeDir("code-index", env), repo, revision);
  const documents = release === "none" ? null : openKnowledge(knowledge_file, exclusion, clock);
  let port = null;
  const evidence = () => {
    if (port) return port;
    const code = codePool({ index, read: (paths) => { const blobs = readBlobs(clone, paths.map((p) => index.files[p].blob)); return new Map(paths.map((p) => [p, blobs.get(index.files[p].blob)])); } });
    port = createRetrievalEvidence({ retriever: createRetriever({ documents, code, exclusion, ...(config ? { config } : {}) }), clone, now, ...(limit ? { limit } : {}) });
    return port;
  };
  return { facts: createRepositoryFacts({ index, clone, exclusion, now }), source: { search: (q) => evidence().search(q), verify: (c, text, o) => evidence().verify(c, text, o) } };
}
