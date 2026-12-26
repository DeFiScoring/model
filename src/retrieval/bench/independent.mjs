// 90 questions on an invented corpus, written by an author who had not seen the retriever.
import { readFileSync } from "node:fs";
import { exclusionList } from "../../knowledge/release/exclusion.mjs";
import { chunkOf, documentOf, memoryStore, REVISION } from "./corpus.mjs";

export const INDEPENDENT = JSON.parse(readFileSync(new URL("./independent.v1.json", import.meta.url), "utf8"));
export const independentPools = () => ({
  documents: { store: memoryStore(INDEPENDENT.documents.map(documentOf)), purpose: "engineering", audience: "programme" },
  code: { revision: REVISION, chunks: () => INDEPENDENT.code.map((c) => ({ ...chunkOf(c), symbols: c.symbols })) },
  exclusion: exclusionList({ version: "independent" }),
});
