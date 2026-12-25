// Vector index for a learned embedder. It is bound to one model, dimension, text form and release.
// The caller keeps it in private storage. Vectors never go into Git or to a hosted service.
import { digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { dot, unit } from "./rank.mjs";

export const VECTOR_TEXT = "dsi-vector-text/1";
const textOf = (p) => `${p.title ?? ""}\n${p.text}`;
export const pinOf = (embedder) => ({ name: embedder.name, version: embedder.version, model_digest: embedder.model_digest, dim: embedder.dim });

function check(vectors, count, dim) {
  if (!Array.isArray(vectors) || vectors.length !== count || vectors.some((v) => v?.length !== dim || !Array.prototype.every.call(v, Number.isFinite))) fail("drift", "embedding_malformed");
  return vectors.map((v) => unit(Float64Array.from(v)));
}

/**
 * view: store.view({ use: "embedding" }). A right to quote is not a right to embed, so a view for another use is refused.
 * chunks: code chunks, with a scope such as { revision }.
 * previous: an earlier index. A vector is reused only for the same model and the same text. What the view no longer
 * allows is not taken over, so a revoked passage or a withdrawn right also ends its vector.
 */
export async function buildVectors({ embedder, view = null, chunks = [], scope = view?.release, batch = 16, signal, previous = null }) {
  if (view ? view.use !== "embedding" || chunks.length : chunks.some((c) => c.citation?.kind !== "git")) fail("refused", "embedding_right_missing");
  const passages = view ? view.passages : chunks, entries = new Map(), old = previous?.text === VECTOR_TEXT && digest(previous.model) === digest(pinOf(embedder)) ? previous.entries : new Map(), todo = [];
  for (const p of passages) { const e = old.get(p.id), text = sha256(textOf(p)); if (e?.digest === p.digest && e.text === text) entries.set(p.id, e); else todo.push(p); }
  const reused = entries.size;
  for (let i = 0; i < todo.length; i += batch) {
    signal?.throwIfAborted();
    const part = todo.slice(i, i + batch), out = check(await embedder.embed(part.map(textOf), { signal }), part.length, embedder.dim);
    part.forEach((p, j) => entries.set(p.id, { digest: p.digest, text: sha256(textOf(p)), vector: out[j] }));
  }
  return Object.freeze({ schema: "dsi.vector-index.v1", model: pinOf(embedder), text: VECTOR_TEXT, scope, reused, entries });
}

/** Why an index cannot be used now, or null. */
export function vectorProblem(index, embedder, scope) {
  if (!index) return "vectors_missing";
  if (index.text !== VECTOR_TEXT || digest(index.model) !== digest(pinOf(embedder))) return "vectors_other_model";
  return digest(index.scope) === digest(scope) ? null : "vectors_stale";
}

/** query_prefix is the instruction some models want in front of a query. */
export async function vectorRank({ index, embedder, query, docs, query_prefix = "", signal }) {
  const [q] = check(await embedder.embed([query_prefix + query], { signal }), 1, embedder.dim);
  return docs.flatMap((d, i) => { const e = index.entries.get(d.id); return e && e.digest === d.digest ? [{ i, score: dot(q, e.vector) }] : []; })
    .filter((x) => x.score > 0).sort((a, b) => b.score - a.score || a.i - b.i);
}
