// Ports to an embedding model and a reranker that run on this machine behind an OpenAI-style HTTP server.
// Only a loopback address is accepted, so no text can leave the machine.
import { fail } from "../../lib/errors.mjs";

const MS = 120_000;
function base(url) {
  if (!URL.canParse(url)) fail("usage", "invalid_arguments");
  const u = new URL(url);
  if (u.protocol !== "http:" || !["127.0.0.1", "[::1]"].includes(u.hostname) || u.username) fail("refused", "not_a_loopback_address");
  return u.origin;
}
async function post(url, body, signal) {
  let r;
  try { r = await fetch(url, { method: "POST", redirect: "error", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(MS)]) : AbortSignal.timeout(MS) }); } catch (e) { if (signal?.aborted) throw e; return fail("unavailable", "local_model_unreachable"); }
  if (!r.ok) fail("unavailable", "local_model_failed", String(r.status));
  return r.json();
}
/** model: { name, version, digest, dim }. The digest is stated by the caller, because a server cannot prove what it loaded. */
export function localEmbedder(url, model, { query_prefix = "" } = {}) {
  const at = base(url);
  return Object.freeze({ name: model.name, version: model.version, model_digest: model.digest, dim: model.dim, learned: true, query_prefix, async embed(texts, { signal } = {}) { const r = await post(`${at}/v1/embeddings`, { input: texts }, signal); return [...(r.data ?? [])].sort((a, b) => a.index - b.index).map((d) => Float64Array.from(d.embedding)); } });
}
export function localReranker(url, model) {
  const at = base(url);
  return Object.freeze({ name: model.name, version: `${model.version}@${model.digest}`, async score(query, texts, { signal } = {}) { const r = await post(`${at}/v1/rerank`, { query, documents: texts }, signal), out = Array(texts.length).fill(NaN); for (const x of r.results ?? []) out[x.index] = x.relevance_score; return out; } });
}
