// Builds both pools from the synthetic development set, without a release or a signature.
import { readFileSync } from "node:fs";
import { digest, sha256 } from "../../lib/canonical.mjs";
import { exclusionList } from "../../knowledge/release/exclusion.mjs";

export const DEV = JSON.parse(readFileSync(new URL("./dev.v1.json", import.meta.url), "utf8"));
export const REVISION = "a".repeat(40);

export function documentOf(d) {
  const text = d.text, h = sha256(text);
  return {
    id: d.id, kind: "doc", topic: d.topic, title: d.title, text, digest: h, source_state: d.state ?? "verified", confidence: d.confidence ?? "medium", original_ids: d.original_ids ?? [], supersedes: d.supersedes ?? [],
    citation: { schema: "dsi.citation.v1", kind: "document", source_id: d.source_id ?? `src_${sha256(d.id).slice(0, 32)}`, revision: "rev_1", object_digest: h, text_digest: h, locator: { start_char: 0, end_char: text.length } },
    valid_from: d.valid_from ?? "2026-01-01T00:00:00Z", review_expires_at: d.review_expires_at ?? "2027-01-01T00:00:00Z", injection_suspect: d.injection_suspect === true, depends_on: [], ...(d.claim ? { claim: d.claim, stance: d.stance } : {}),
  };
}
export function chunkOf(c, revision = REVISION) {
  const lines = c.text.split("\n").length, h = sha256(c.text);
  return { id: c.id, title: c.title, text: c.text, digest: h, citation: { schema: "dsi.citation.v1", kind: "git", repo: "example/synthetic", commit: revision, path: c.path, blob: h.slice(0, 40), start_line: c.start_line, end_line: c.start_line + lines - 1, start_byte: 0, end_byte: Buffer.byteLength(c.text), span_sha256: h } };
}
/** Stand-in for a release store. withdraw() acts like a revocation notice. */
export function memoryStore(passages, { noEmbedding = [], otherAudience = [] } = {}) {
  const gone = new Set();
  const release = { generation: 1, manifest_sha256: digest(passages.map((p) => p.digest)) };
  return {
    withdraw: (...ids) => ids.forEach((id) => gone.add(id)),
    view: ({ use = "rag" } = {}) => {
      const hidden = (p) => (gone.has(p.id) ? "revoked" : use === "embedding" && noEmbedding.includes(p.id) ? "right_not_granted" : otherAudience.includes(p.id) ? "audience_not_granted" : null);
      return { use, hidden: passages.filter(hidden).map((p) => ({ id: p.id, reason: hidden(p), valid_from: p.valid_from, supersedes: p.supersedes, claim: p.claim, stance: p.stance })), release, notice: { sequence: gone.size + 1, sha256: digest([...gone].sort()) }, passages: passages.filter((p) => !hidden(p)), excluded: passages.filter(hidden).map((p) => ({ id: p.id, reason: hidden(p) })) };
    },
    recheck: (_view, ids) => ({ live: ids.filter((id) => !gone.has(id)) }),
  };
}
export const devPools = () => ({
  documents: { store: memoryStore(DEV.documents.map(documentOf)), purpose: "engineering", audience: "programme" },
  code: { revision: REVISION, chunks: () => DEV.code.map((c) => chunkOf(c)) }, exclusion: exclusionList({ version: "dev" }),
});
