// Development cases for protocol research, architecture, contradictions, time and engineering history.
import { readFileSync } from "node:fs";
import { syntheticGraph } from "../../domain/protocols/graph-synthetic.mjs";
import { graphEntities } from "../../domain/protocols/graph-view.mjs";
import { exclusionList } from "../../knowledge/release/exclusion.mjs";
import { chunkOf, documentOf, memoryStore, REVISION } from "./corpus.mjs";

export const SCENARIOS = JSON.parse(readFileSync(new URL("./scenarios.v1.json", import.meta.url), "utf8"));
/** Every setting sees the same passages, the same exclusions and the same graph. */
export const scenarioPools = () => ({
  documents: { store: memoryStore(SCENARIOS.documents.map((d) => ({ ...documentOf(d), family: d.family ?? null }))), purpose: "engineering", audience: "programme" },
  code: { revision: REVISION, chunks: () => SCENARIOS.code.map((c) => ({ ...chunkOf(c), symbols: c.symbols })) },
  exclusion: exclusionList({ version: "scenarios", families: SCENARIOS.excluded_families }), entities: graphEntities(syntheticGraph()),
});
