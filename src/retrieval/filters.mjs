// Filters that a question can set. They run before ranking and can only narrow what the reader may see anyway.
import { utcMs } from "../intake/kit.mjs";
import { inScope } from "../contracts/index.mjs";

const text = (x) => typeof x === "string" && x.length > 0 && x.length <= 200, many = (ok) => (x) => Array.isArray(x) && x.length > 0 && x.length <= 64 && x.every(ok), time = (x) => !Number.isNaN(utcMs(x));
const known = (p, key) => p[key] !== undefined && p[key] !== null;
/** name -> [check, test(passage, value)]. A passage without the field does not match, because its value is unknown. */
const FILTERS = Object.freeze({
  pool: [(x) => ["documents", "code"].includes(x), (p, v) => p.pool === v],
  topics: [many(text), (p, v) => v.includes(p.topic)],
  states: [many(text), (p, v) => v.includes(p.state)],
  confidence: [many(text), (p, v) => v.includes(p.confidence)],
  access_classes: [many(text), (p, v) => v.includes(p.access_class)],
  source_ids: [many(text), (p, v) => v.includes(p.citation.source_id) || (p.lineage ?? []).some((s) => v.includes(s))],
  /** The exact revision of a document, or the commit of a file. "The policy in revision 3" is then no other revision. */
  revisions: [many(text), (p, v) => v.includes(p.citation.revision ?? p.citation.commit)],
  /** Like a permission scope: "src/lib/" is a directory and "src/a.mjs" one file. */
  paths: [many(text), (p, v) => p.citation.kind === "git" && inScope(p.citation.path, v)],
  valid_from_after: [time, (p, v) => known(p, "valid_from") && utcMs(p.valid_from) >= utcMs(v)],
  valid_from_before: [time, (p, v) => known(p, "valid_from") && utcMs(p.valid_from) < utcMs(v)],
  /** Entity IDs of the protocol graph. The retriever looks up their records. */
  entities: [many(text), (p, _v, records) => p.pool === "documents" && records.has(p.id)],
});
export const FILTER_NAMES = Object.freeze(Object.keys(FILTERS));

/** Why these filters cannot be used, or null. An unknown name is refused, because ignoring it would answer another question. */
export function filterProblem(f) {
  if (f === null || typeof f !== "object" || Array.isArray(f)) return "invalid_filter";
  return Object.entries(f).every(([k, v]) => Object.hasOwn(FILTERS, k) && FILTERS[k][0](v)) ? null : "invalid_filter";
}
export const matches = (p, f, records) => Object.entries(f).every(([k, v]) => FILTERS[k][1](p, v, records));
