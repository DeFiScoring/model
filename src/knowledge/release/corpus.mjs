// What a retrieval corpus consists of, for the evaluation owner (#4, #28), and what must leave it after a scan.
//
//   runtime side:   corpusManifest() and scanInput()   -> private file for the evaluator
//   evaluator side: corpusReport(scan, manifest)       -> IDs of corpus entries only
//   runtime side:   exclusionFrom(report, manifest)    -> exclusion port for release and retrieval
//
// No task, answer, canary or case ID crosses back. The manifest holds digests of private text, so it stays private too.
import { compare, digest, fail, hasExactly } from "../../intake/kit.mjs";
import { sealed } from "../../validation/kernel/canonical.mjs";
import { exclusionList } from "./exclusion.mjs";
import { USES } from "./record.mjs";

const tally = (xs) => { const n = {}; for (const x of xs) n[x] = (n[x] ?? 0) + 1; return n; };
/** The text as the scanner sees it: a title can give an answer away as well. */
const scanText = (p) => `${p.title ?? ""}\n${p.text}`;
const entry = (p, pool) => ({
  id: p.id, pool, digest: p.digest, scan_digest: digest(scanText(p)), family: p.family ?? null,
  ...(pool === "documents" ? { source_id: p.citation.source_id, revision: p.citation.revision, lineage: p.lineage ?? [p.citation.source_id], access_class: p.access_class ?? null, valid_from: p.valid_from, review_expires_at: p.review_expires_at, permitted_uses: p.grant ? USES.filter((u) => p.grant.rights[u] === true) : [] } : { source_id: `${p.citation.repo}:${p.citation.path}`, revision: p.citation.commit }),
});

/** view: a view() of the release store. chunks: the code pool, all at one revision. */
export function corpusManifest({ view = null, chunks = [] }) {
  const entries = [...(view?.passages ?? []).map((p) => entry(p, "documents")), ...chunks.map((c) => entry(c, "code"))].sort((a, b) => compare(a.id, b.id)), revisions = [...new Set(chunks.map((c) => c.citation.commit))];
  if (new Set(entries.map((e) => e.id)).size !== entries.length) fail("duplicate_passage_id");
  if (revisions.length > 1) fail("wrong_revision", "code of several revisions");
  const body = {
    schema: "dsi.corpus-manifest.v1", release: view?.release ?? null, notice: view?.notice ?? null, use: view?.use ?? null, purpose: view?.purpose ?? null, audience: view?.audience ?? null, code_revision: revisions[0] ?? null,
    counts: { entries: entries.length, pools: tally(entries.map((e) => e.pool)), left_out: tally((view?.excluded ?? []).map((x) => x.reason)) }, entries,
  };
  return { ...body, digest: digest(body) };
}
const checked = (m) => { const { digest: d, ...body } = m ?? {}; if (body.schema !== "dsi.corpus-manifest.v1" || digest(body) !== d) fail("corpus_manifest_changed"); return m; };

/** The corpora argument of scan() in evaluation/protocol/contamination.mjs. It holds text. Hand it over in private storage only. */
export const scanInput = ({ view = null, chunks = [] }) => [...(view?.passages ?? []), ...chunks].map((p) => ({ id: p.id, text: scanText(p) }));

/**
 * The formats of a scan that this code was written for. A later one can mean something else by the same fields, so it is
 * refused until somebody has compared them. "/4" also says which protected cases have no usable canary.
 */
const SCANS = Object.freeze(["dsi.contamination-scan/3", "dsi.contamination-scan/4"]);
/** How many protected cases have no usable canary: a paraphrase of them would not be found. null: the scan does not say. */
const withoutCanary = (scan) => (scan.schema === "dsi.contamination-scan/3" ? null : Array.isArray(scan.checked?.without_canary) ? scan.checked.without_canary.length : fail("scan_malformed"));

/**
 * Runs where the answers are. Turns a scan into a statement about corpus entries. A scan that did not read every
 * entry, that had unusable input or that did not look for every answer supports no statement at all.
 * parameters: PARAMETERS of the scanner. case_ids: every protected case. The evaluator knows both, and the scan cannot vouch for itself.
 */
export function corpusReport(scan, manifest, { parameters, case_ids }) {
  const { entries } = checked(manifest), read = new Map(scan?.checked?.corpora ?? []);
  if (!SCANS.includes(scan?.schema) || !Array.isArray(scan.findings) || !sealed(scan) || !parameters || digest(scan.parameters) !== digest(parameters)) fail("scan_malformed");
  if (!Array.isArray(case_ids) || !case_ids.length || !case_ids.every((id) => scan.checked.protected_ids.includes(id) && scan.checked.answer_ids.includes(id))) fail("scan_incomplete", "a protected case or its answer was not looked for");
  if (scan.findings.some((f) => f.code === "input_invalid") ) fail("scan_incomplete", "invalid input");
  if (entries.some((e) => read.get(e.id) !== e.scan_digest)) fail("scan_incomplete", "an entry was not read, or is another version");
  const known = new Set(entries.map((e) => e.id)), hits = [...new Set(scan.findings.filter((f) => ["answer_in_corpus", "canary_in_corpus", "task_in_corpus"].includes(f.code)).map((f) => f.b).filter((b) => known.has(b)))].sort(compare);
  const body = { schema: "dsi.corpus-report.v1", manifest_digest: manifest.digest, scan_digest: digest(scan), entries: entries.length, answers_too_short_to_find: scan.checked.answers_not_searchable_as_text, cases_without_canary: withoutCanary(scan), contaminated: hits };
  return { ...body, digest: digest(body) };
}

/**
 * The exclusion after a report: the entries themselves, everything else from the same source, and every record of the
 * same task family. previous is the `list` of the last call, or null. It keeps earlier exclusions, because a scan of a smaller corpus proves nothing about them.
 */
export function exclusionFrom(report, manifest, { version, previous = null }) {
  const { digest: d, ...body } = report ?? {};
  if (!hasExactly(body, ["schema", "manifest_digest", "scan_digest", "entries", "answers_too_short_to_find", "cases_without_canary", "contaminated"]) || body.schema !== "dsi.corpus-report.v1" || digest(body) !== d) fail("corpus_report_changed");
  if (previous !== null && !(hasExactly(previous, ["version", "ids", "digests", "families"]) && ["ids", "digests", "families"].every((k) => Array.isArray(previous[k])))) fail("exclusion_malformed", "previous has to be the list of the last exclusion");
  if (body.manifest_digest !== checked(manifest).digest) fail("corpus_report_for_other_corpus");
  const hit = manifest.entries.filter((e) => body.contaminated.includes(e.id)), uniq = (xs) => [...new Set(xs)].sort(compare);
  const list = {
    version, ids: uniq([...(previous?.ids ?? []), ...hit.flatMap((e) => (e.pool === "documents" ? [e.id, e.source_id] : [e.id]))]), digests: uniq([...(previous?.digests ?? []), ...hit.map((e) => e.digest)]), families: uniq([...(previous?.families ?? []), ...hit.map((e) => e.family).filter(Boolean)]),
  };
  return { list, port: exclusionList(list) };
}
