import { parseArgs } from "node:util";
import { digest, pretty } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { DEV, devPools, REVISION } from "./bench/corpus.mjs";
import { evaluate } from "./bench/evaluate.mjs";
import { upstreamRetriever } from "./bench/upstream.mjs";
import { createRetriever } from "./retriever.mjs";

export const name = "retrieval";
export const summary = "Compare retrieval arms on the synthetic development set: retrieval bench [--website DIR] [--rows]";

const ARMS = { exact: ["exact"], lexical: ["lexical"], hashed: ["hashed"], "exact+lexical": ["exact", "lexical"], "exact+lexical+hashed": ["exact", "lexical", "hashed"] };

export async function run(argv, io) {
  const { values, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { website: { type: "string" }, rows: { type: "boolean" } } });
  if (positionals.length !== 1 || positionals[0] !== "bench") fail("usage", "unknown_action", "bench");
  const pools = devPools(), set = { queries: DEV.queries, revision: REVISION, as_of: DEV.as_of }, arms = {};
  const add = async (label, r) => { await evaluate(r, set); const { rows, ...score } = await evaluate(r, set); arms[label] = values.rows ? { ...score, rows } : score; };
  // The first pass warms the process. A new retriever has an empty cache, so the second pass is measured without it.
  for (const [label, list] of Object.entries(ARMS)) await add(label, createRetriever({ ...pools, config: { arms: list, cache_size: 0 } }));
  if (values.website) await add("website", await upstreamRetriever(values.website, pools));
  io.out(pretty({ schema: "dsi.retrieval-bench.v1", dataset: digest(DEV), arms, not_run: { learned: "no approved embedding model is available", reranked: "no approved reranker is available", ...(values.website ? {} : { website: "pass --website DIR" }) } }));
  return EXIT.ok;
}
