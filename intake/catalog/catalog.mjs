// Private, append-only history of what was captured. Pure: the caller stores
// it outside Git. Corrections append; nothing is rewritten.
import { digest, fail, isUtc } from "../../src/intake/kit.mjs";

export const createCatalog = () => ({ schema: "dsi.drive-catalog.v1", version: 1, log: [], });
const events = (c, key) => c.log.filter((e) => e.source_key === key);
export const historyOf = (c, key) => events(c, key).filter((e) => e.type === "revision");
export const currentOf = (c, key) => historyOf(c, key).at(-1) ?? null;

/** entry: { source_key, name, revision, digest, modified_at, captured_at, parent_key, lineage, access_class } */
export function recordCapture(c, entry) {
  for (const f of ["source_key", "digest", "captured_at"]) if (typeof entry[f] !== "string") fail("catalog_entry", f);
  if (!isUtc(entry.captured_at)) fail("catalog_entry", "captured_at");
  const hist = historyOf(c, entry.source_key), cur = hist.at(-1);
  // One revision token must name one content; two would make the citation ambiguous.
  if (entry.revision && hist.some((h) => h.revision === entry.revision && h.digest !== entry.digest)) return { status: "conflict", reason: "revision_content_conflict" };
  if (cur?.digest === entry.digest) return { status: "duplicate", seq: cur.seq };
  if (cur && Date.parse(entry.captured_at) < Date.parse(cur.captured_at)) return { status: "conflict", reason: "older_than_current" };
  const seq = c.log.length;
  c.log.push({ ...entry, type: "revision", seq, supersedes: cur?.seq ?? null });
  const twins = [...new Set(c.log.filter((e) => e.type === "revision" && e.digest === entry.digest && e.source_key !== entry.source_key).map((e) => e.source_key))];
  for (const other of twins) c.log.push({ type: "alias_candidate", seq: c.log.length, source_key: entry.source_key, other, reason: "same_content", decision: null });
  return { status: cur ? "corrected" : "added", seq, same_content_as: twins };
}
/** A reviewer decides whether two keys are one source, or splits a name into several. History stays. */
export function decideAlias(c, { source_key, others, decision, reviewer, at, proposer = null }) {
  if (!["same", "distinct", "split"].includes(decision) || !Array.isArray(others) || !others.length || !reviewer || !isUtc(at)) fail("alias_decision");
  if (reviewer === proposer) fail("alias_self_review");
  for (const k of [source_key, ...others]) if (!historyOf(c, k).length) fail("alias_unknown_source");
  c.log.push({ type: "alias", seq: c.log.length, source_key, others: [...others].sort(), decision, reviewer, at });
}
/** Every key a name now stands for. A split never resolves to one of its parts by guess. */
export function resolveKey(c, key) {
  const decided = c.log.filter((e) => e.type === "alias");
  const split = decided.filter((e) => e.source_key === key && e.decision === "split").at(-1);
  const same = new Set([key]);
  for (let grew = true; grew;) {
    grew = false;
    for (const e of decided) if (e.decision === "same") { const g = [e.source_key, ...e.others]; if (g.some((k) => same.has(k))) for (const k of g) if (!same.has(k)) { same.add(k); grew = true; } }
  }
  if (split && split.seq > Math.max(-1, ...decided.filter((e) => e.decision === "same" && [e.source_key, ...e.others].includes(key)).map((e) => e.seq))) return { status: "split", keys: split.others };
  return { status: "resolved", keys: [...same].sort() };
}
export const catalogDigest = (c) => digest(c);
