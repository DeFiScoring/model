import fs from "node:fs";
import { parseArgs } from "node:util";
import { digest, pretty } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { DEV, devPools, REVISION } from "./bench/corpus.mjs";
import { evaluate } from "./bench/evaluate.mjs";
import { measureScale } from "./bench/scale.mjs";
import { INDEPENDENT, independentPools } from "./bench/independent.mjs";
import { SCENARIOS, scenarioPools } from "./bench/scenarios.mjs";
import { localEmbedder, localReranker } from "./bench/local-models.mjs";
import { upstreamRetriever } from "./bench/upstream.mjs";
import { createRetriever } from "./retriever.mjs";
import { buildVectors } from "./vectors.mjs";

export const name = "retrieval";
export const summary = "Compare retrieval arms on the synthetic development set: retrieval bench [--website DIR] [--models FILE.json] [--rows] | retrieval scenarios [--rows] | retrieval independent [--rows] | retrieval scale [--passages N]";

const ARMS = { exact: ["exact"], lexical: ["lexical"], hashed: ["hashed"], "exact+lexical": ["exact", "lexical"], "exact+lexical+hashed": ["exact", "lexical", "hashed"] };
/** Every setting gets the same passages, filters, number of results and tokens. */
const SETTINGS = { lexical: ["lexical"], "exact+lexical": ["exact", "lexical"], "+symbol": ["exact", "lexical", "symbol"], "+entity": ["exact", "lexical", "entity"], "+symbol+entity": ["exact", "lexical", "symbol", "entity"], "all with hashed": ["exact", "lexical", "hashed", "symbol", "entity"] };
async function scenarios(io, rows) {
  const pools = scenarioPools(), set = { queries: SCENARIOS.queries, revision: REVISION }, settings = {};
  for (const [label, arms] of Object.entries(SETTINGS)) {
    const r = createRetriever({ ...pools, config: { arms, cache_size: 0 } });
    await evaluate(r, set);
    const { rows: all, ...sum } = await evaluate(r, set);
    settings[label] = rows ? { ...sum, rows: all } : sum;
  }
  io.out(pretty({ schema: "dsi.retrieval-scenario-bench.v1", dataset: digest(SCENARIOS), settings }));
  return EXIT.ok;
}
/** Both halves of the independent set. Neither is a holdout any more, see the file. */
async function independent(io, rows) {
  const halves = {};
  for (const half of ["tuned_on", "scored_once"]) for (const label of ["lexical", "exact+lexical", "exact+lexical+hashed", "+symbol"]) {
    const r = createRetriever({ ...independentPools(), config: { arms: ARMS[label] ?? SETTINGS[label], cache_size: 0 } }), set = { queries: INDEPENDENT[half], revision: REVISION };
    await evaluate(r, set);
    const { rows: all, ...sum } = await evaluate(r, set);
    (halves[half] ??= {})[label] = rows ? { ...sum, rows: all } : sum;
  }
  io.out(pretty({ schema: "dsi.retrieval-independent-bench.v1", dataset: digest(INDEPENDENT), halves }));
  return EXIT.ok;
}
async function scale(io, passages) {
  if (!Number.isSafeInteger(passages) || passages < 10 || passages > 50_000) fail("usage", "invalid_arguments", "passages");
  const sizes = [];
  for (const n of [passages, passages * 2]) sizes.push(await measureScale({ passages: n }));
  io.out(pretty({ schema: "dsi.retrieval-scale.v1", node: process.version, sizes }));
  return EXIT.ok;
}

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
  const { values, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { website: { type: "string" }, models: { type: "string" }, rows: { type: "boolean" }, passages: { type: "string" } } });
  if (positionals.length === 1 && positionals[0] === "scenarios" && !values.website && !values.models && !values.passages) return scenarios(io, values.rows);
  if (positionals.length === 1 && positionals[0] === "independent" && !values.website && !values.models && !values.passages) return independent(io, values.rows);
  if (positionals.length === 1 && positionals[0] === "scale" && !values.website && !values.models && !values.rows) return scale(io, Number(values.passages ?? 2000));
  if (positionals.length !== 1 || positionals[0] !== "bench" || values.passages) fail("usage", "unknown_action", "bench, scenarios, independent or scale");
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
