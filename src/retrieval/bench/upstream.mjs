// Runs the website's own retriever (tools/intel/code/retrieve.mjs) on the same pools, for comparison only.
// It loads the file from a website checkout that the person names. No website code is stored here.
import { pathToFileURL } from "node:url";
import path from "node:path";

export async function upstreamRetriever(website, { documents, code }) {
  const { createRetriever } = await import(pathToFileURL(path.resolve(website, "tools/intel/code/retrieve.mjs")));
  const all = [...documents.store.view().passages, ...code.chunks()], files = {}, byId = new Map(all.map((p) => [p.id, p]));
  // The website indexes code only. A document is given as a file named after its ID, which is a stand-in and not a citation.
  for (const p of all) files[p.citation.path ?? `notes/${p.id}`] = { blob: "0".repeat(40), chunks: [{ id: p.id, symbol: p.kind === "doc" ? null : p.title, start_line: 1, end_line: 1, digest: p.digest, text: p.kind === "doc" ? `${p.title}\n${p.original_ids.join(" ")}\n${p.text}` : p.text }] };
  const r = createRetriever({ index: { commit: code.revision, files, edges: [] }, rights: () => ({ permitted: true, reason: "synthetic" }), heldout: new Set() });
  return {
    async search({ query, k }) {
      const passages = r.search(query, { commit: code.revision, k }).hits.map((h) => { const p = byId.get(h.chunk_id); return { id: p.id, source: p.citation, digest: p.digest, text: p.text }; });
      return passages.length ? { status: "ok", passages } : { status: "refused", passages, unsupported: [] };
    },
    resolve: (source) => { const p = all.find((x) => x.citation === source); return p ? { ok: true, text: p.text } : { ok: false }; },
  };
}
