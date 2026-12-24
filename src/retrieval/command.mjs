import fs from "node:fs";
import { parseArgs } from "node:util";
import { digest, pretty } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { DEV, devPools, REVISION } from "./bench/corpus.mjs";
import { evaluate } from "./bench/evaluate.mjs";
import { localEmbedder, localReranker } from "./bench/local-models.mjs";
import { upstreamRetriever } from "./bench/upstream.mjs";
import { createRetriever } from "./retriever.mjs";
import { buildVectors } from "./vectors.mjs";

export const name = "retrieval";
export const summary = "Compare retrieval arms on the synthetic development set: retrieval bench [--website DIR] [--models FILE.json] [--rows]";

const ARMS = { exact: ["exact"], lexical: ["lexical"], hashed: ["hashed"], "exact+lexical": ["exact", "lexical"], "exact+lexical+hashed": ["exact", "lexical", "hashed"] };

/** FILE.json: { embedder?: { url, name, version, digest, dim, query_prefix?, min_similarity }, reranker?: { url, name, version, digest, min_rerank } }. */
function readModels(file) {
  let m;
  try { m = JSON.parse(fs.readFileSync(file, "utf8")); } catch { return fail("usage", "input_unreadable"); }
  const ok = (x, limit) => x === undefined || (typeof x.name === "string" && typeof x.version === "string" && /^[0-9a-f]{64}$/.test(x.digest) && Number.isFinite(x[limit]));
  if ((!m?.embedder && !m?.reranker) || !ok(m.embedder, "min_similarity") || !ok(m.reranker, "min_rerank") || (m.embedder && !(Number.isSafeInteger(m.embedder.dim) && m.embedder.dim > 0))) fail("usage", "invalid_arguments", "models file");
  return m;
}
async function modelArms({ embedder: e, reranker: r }, pools) {
  const arms = {}, words = ["exact", "lexical"], embedder = e && localEmbedder(e.url, e, { query_prefix: e.query_prefix }), reranker = r && localReranker(r.url, r);
  const vectors = e && { documents: await buildVectors({ embedder, view: pools.documents.store.view({ ...pools.documents, use: "embedding" }) }), code: await buildVectors({ embedder, chunks: pools.code.chunks(), scope: { revision: REVISION } }) };
  if (e) arms.learned = { embedder, vectors, config: { arms: [...words, "learned"], min_similarity: e.min_similarity } };
  if (r) arms.reranked = { reranker, config: { arms: words, min_rerank: r.min_rerank } };
  if (e && r) arms["learned+reranked"] = { embedder, vectors, reranker, config: { arms: [...words, "learned"], min_rerank: r.min_rerank } };
  return arms;
}

export async function run(argv, io) {
  const { values, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { website: { type: "string" }, models: { type: "string" }, rows: { type: "boolean" } } });
  if (positionals.length !== 1 || positionals[0] !== "bench") fail("usage", "unknown_action", "bench");
  const pools = devPools(), models = values.models ? readModels(values.models) : {}, set = { queries: DEV.queries, revision: REVISION, as_of: DEV.as_of }, arms = {};
  const score = async (label, r) => { const { rows, ...sum } = await evaluate(r, set); arms[label] = values.rows ? { ...sum, rows } : sum; };
  // The first pass warms the process. A new retriever has an empty cache, so the second pass is measured without it.
  const add = async (label, r) => { await evaluate(r, set); await score(label, r); };
  for (const [label, list] of Object.entries(ARMS)) await add(label, createRetriever({ ...pools, config: { arms: list, cache_size: 0 } }));
  // A model is slow and already loaded, so one pass is enough.
  for (const [label, o] of Object.entries(await modelArms(models, pools))) await score(label, createRetriever({ ...pools, ...o, config: { ...o.config, cache_size: 0 } }));
  if (values.website) await add("website", await upstreamRetriever(values.website, pools));
  const pin = (m) => m && { name: m.name, version: m.version, digest: m.digest }, none = "pass --models FILE.json";
  io.out(pretty({ schema: "dsi.retrieval-bench.v1", dataset: digest(DEV), arms, models: { embedder: pin(models.embedder) ?? null, reranker: pin(models.reranker) ?? null }, not_run: { ...(models.embedder ? {} : { learned: none }), ...(models.reranker ? {} : { reranked: none }), ...(values.website ? {} : { website: "pass --website DIR" }) } }));
  return EXIT.ok;
}
