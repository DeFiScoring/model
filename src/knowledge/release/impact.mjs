// Reverse map from knowledge records to everything derived from them: chunks, embeddings, caches,
// memories, drafts, plans and answers. A revocation or correction walks it and marks each descendant.
import { compare, digest, fail } from "../../intake/kit.mjs";

/** What happens to a derived artifact when one of its parents is withdrawn. */
export const ON_WITHDRAWAL = Object.freeze({ chunk: "purge", embedding: "purge", cache: "purge", memory: "invalidate", dossier: "invalidate", draft: "stale", plan: "stale", answer: "stale", queue_item: "stale" });

/**
 * state: a value from snapshot(), or nothing. Withdrawn IDs are kept for ever, so an artifact that is
 * registered late, or restored from a backup, is still marked.
 */
export function createImpactMap(state) {
  if (state && (state.schema !== "dsi.impact-map.v1" || digest({ ...state, digest: null }) !== state.digest)) fail("impact_map_corrupt");
  const artifacts = new Map((state?.artifacts ?? []).map((a) => [a.id, { ...a }]));
  const withdrawn = new Set(state?.withdrawn ?? []);
  const children = new Map();
  const attach = (a) => { for (const p of a.parents) children.set(p, (children.get(p) ?? new Set()).add(a.id)); };
  artifacts.forEach(attach);

  const reach = (ids) => {
    const seen = new Set(), queue = [...ids];
    while (queue.length) for (const c of children.get(queue.pop()) ?? []) if (!seen.has(c)) { seen.add(c); queue.push(c); }
    return [...seen].sort(compare);
  };
  const mark = (ids) => {
    const out = { purge: [], invalidate: [], stale: [] };
    for (const id of ids) { const a = artifacts.get(id), act = ON_WITHDRAWAL[a.kind]; if (a.status === "live") { a.status = act; out[act].push(id); } }
    return out;
  };
  return {
    register({ id, kind, parents }) {
      if (!Object.hasOwn(ON_WITHDRAWAL, kind) || typeof id !== "string" || !id || !Array.isArray(parents) || !parents.length) fail("artifact_malformed");
      const old = artifacts.get(id);
      if (old && (old.kind !== kind || digest(old.parents) !== digest([...new Set(parents)].sort(compare)))) fail("artifact_changed", "a new derivation needs a new id");
      if (old) return old.status;
      const a = { id, kind, parents: [...new Set(parents)].sort(compare), status: "live" };
      artifacts.set(id, a); attach(a);
      if (a.parents.some((p) => withdrawn.has(p) || (artifacts.has(p) && artifacts.get(p).status !== "live"))) mark([id, ...reach([id])]);
      return a.status;
    },
    /** Everything that would change. Nothing is marked. */
    affected: (ids) => reach(ids),
    withdraw(ids) { for (const id of ids) withdrawn.add(id); return mark(reach(ids)); },
    /**
     * Lets new artifacts use these IDs again, for example after a clean release contains the record that a
     * revoked generation also had. What was withdrawn before stays withdrawn.
     */
    reinstate(ids) { for (const id of ids) withdrawn.delete(id); },
    /** Only a registered artifact with no withdrawn ancestor is live. */
    isLive: (id) => artifacts.get(id)?.status === "live",
    withdrawn: () => [...withdrawn].sort(compare),
    snapshot() {
      const body = { schema: "dsi.impact-map.v1", withdrawn: [...withdrawn].sort(compare), artifacts: [...artifacts.values()].sort((a, b) => compare(a.id, b.id)), digest: null };
      return { ...body, digest: digest(body) };
    },
  };
}
