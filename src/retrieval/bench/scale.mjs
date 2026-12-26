// Indexing time, memory and query time for a growing synthetic corpus, from nothing and after a small change.
import { setFlagsFromString } from "node:v8";
import { runInNewContext } from "node:vm";
import { digest, sha256 } from "../../lib/canonical.mjs";
import { exclusionList } from "../../knowledge/release/exclusion.mjs";
import { buildIndex } from "../rank.mjs";
import { createRetriever } from "../retriever.mjs";
import { documentOf, memoryStore } from "./corpus.mjs";

const VOCABULARY = 4000, WORDS = 120, AS_OF = "2026-06-01T00:00:00Z";
/** Words follow a skewed distribution, as in real text. The digest makes the corpus the same in every run. */
const word = (seed) => { const h = parseInt(sha256(seed).slice(0, 8), 16) / 2 ** 32; return `term${Math.floor(h ** 3 * VOCABULARY)}`; };
export const syntheticDocument = (i, version = 1) => documentOf({ id: `doc.scale-${i}`, topic: "scale", title: `Note ${i}`, text: Array.from({ length: WORDS }, (_, j) => word(`${i}.${j < 10 ? version : 1}.${j}`)).join(" ") });

const median = (xs) => [...xs].sort((a, b) => a - b)[xs.length >> 1], round = (x) => Number(x.toFixed(1));
const timed = (fn, runs) => { const ms = []; let r; for (let i = 0; i < runs; i++) { const t = performance.now(); r = fn(); ms.push(performance.now() - t); } return [r, round(median(ms))]; };

export async function measureScale({ passages, changed = 0.01, runs = 5, queries = 20 }) {
  setFlagsFromString("--expose-gc");
  const gc = runInNewContext("gc"), heap = () => { gc(); return process.memoryUsage().heapUsed; };
  const before = Array.from({ length: passages }, (_, i) => syntheticDocument(i)), n = Math.max(1, Math.round(passages * changed)), after = before.map((d, i) => (i < n ? syntheticDocument(i, 2) : d));
  buildIndex(before);
  const empty = heap(), first = buildIndex(before), memory = heap() - empty;
  const [, full] = timed(() => buildIndex(after), runs), [again, incremental] = timed(() => buildIndex(after, { previous: first }), runs);
  const r = createRetriever({ documents: { store: memoryStore(after), purpose: "engineering", audience: "programme" }, exclusion: exclusionList({ version: "scale" }), config: { cache_size: 0 } }), ms = [];
  await r.search({ query: "term1", as_of: AS_OF });
  for (let i = 0; i < queries; i++) { const t = performance.now(); await r.search({ query: `${word(`q${i}`)} ${word(`r${i}`)} ${word(`s${i}`)}`, as_of: AS_OF }); ms.push(performance.now() - t); }
  ms.sort((a, b) => a - b);
  // Known-item search: four words from one passage. A larger corpus holds more passages with some of the same words.
  let found = 0; const answers = []; const items = Math.min(100, passages);
  for (let i = 0; i < items; i++) { const id = Math.floor((i * passages) / items), query = Array.from({ length: 4 }, (_, j) => word(`${id}.1.${20 + j}`)).join(" "); const ids = (await r.search({ query, as_of: AS_OF, k: 5 })).passages.map((p) => p.id); answers.push(ids); if (ids.includes(`doc.scale-${id}`)) found++; }
  return { passages, changed: n, reused: again.reused, index_ms: { full, incremental }, found_at_5: found / items, input: digest(after.map((d) => d.digest)), output: digest(answers), index_mib: round(memory / 2 ** 20), query_ms: { p50: round(median(ms)), p95: round(ms[Math.min(ms.length - 1, Math.floor(0.95 * ms.length))]) } };
}
