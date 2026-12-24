// Gives the retrieval index (#12) an embedder backed by the gateway (#10).
import { fail } from "../lib/errors.mjs";

/** embed(texts) returns one Float64Array per text, or throws. It never falls back to another embedder. */
export function createEmbedder({ gateway, task, model_id, version, model_digest, dim, query_prefix = "" }) {
  if (!/^[0-9a-f]{64}$/.test(model_digest ?? "")) fail("usage", "embedder_digest_required");
  let attempt = 0;
  return Object.freeze({
    name: model_id, version, model_digest, dim, query_prefix, learned: true,
    async embed(texts, { signal } = {}) {
      const r = await gateway.embed({ ...task, attempt: attempt++ }, { model_id, texts }, { signal });
      if (!r.ok) fail("unavailable", r.error.code);
      if (r.dim !== dim) fail("drift", "embedding_dimension_changed");
      return r.vectors;
    },
  });
}
