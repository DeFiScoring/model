// Evidence for `dsi ask` (#13): exact spans of pinned Git objects, and their verification.
//
// The assistant takes evidence through a port, so the repository index (#9) and research retrieval
// (#12) can replace the simple word search below:
//   search({ question, revision, release, as_of }) -> { items, gaps }
//   item: { evidence: Evidence v1, text, proposal: null | { ref }, conflicts_with: [evidence id] }
import { gitRead, listTree, readBlobs, resolveCommit } from "../git/objects.mjs";
import { assertContract, inScope } from "../contracts/index.mjs";
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { evaluationPath } from "../intake/kit.mjs";
import { excluded } from "../knowledge/release/exclusion.mjs";

const TOOL = Object.freeze({ id: "tool.git-evidence", role: "repository-analyst", kind: "tool" });
const TEXT_FILE = /\.(?:m?js|cjs|ts|json|md|sql|toml|ya?ml|txt|sh|css|html)$/;
const STOP = new Set("a an and are as at be by can do does for from has how in is it its of on or that the this to was what when where which who why will with".split(" "));
const words = (s) => s.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().match(/[a-z]{2,}|\d+/g)?.filter((w) => !STOP.has(w)) ?? [];

/**
 * Paths that may hold evaluation cases or answers. This is wider than evaluationPath(), because the assistant shows text to a
 * reader and a model. Leaving out one harmless file costs less than showing one answer.
 */
const HELD_OUT = [
  /(?:^|[/._-])(?:held[-_]?outs?|hold[-_]?outs?|goldens?)(?=$|[/._-])/i,
  /(?:^|\/)(?:[^/]*[-_.])?eval(?:uation)?s?[-_]?(?:sets?|data(?:sets?)?|cases?|answers?|tasks?)(?=$|[/._-])/i,
  /(?:^|\/)[^/]*[-_]eval(?:uation)?s?\//i,
  /(?:^|\/)(?:[^/]*[-_.])?answers?(?:[-_.][^/]*)?\.(?:jsonl?|csv|tsv|ya?ml|md|txt)$/i,
  /(?:^|\/)fixtures\/(?:.*\/)?tasks\.jsonl?$/i,
];
export const heldOutPath = (p) => evaluationPath(p) || HELD_OUT.some((re) => re.test(p));

/** Byte offset at which each line starts. */
function lineStarts(bytes) {
  const at = [0];
  for (let i = bytes.indexOf(10); i >= 0 && i + 1 < bytes.length; i = bytes.indexOf(10, i + 1)) at.push(i + 1);
  return at;
}

export function gitCitation({ repo, commit, path, blob, bytes, start_line, end_line }) {
  const at = lineStarts(bytes), start_byte = at[start_line - 1], end_byte = at[end_line] ?? bytes.length;
  if (start_byte === undefined || end_line > at.length) fail("usage", "bad_line_range");
  return assertContract("citation", { schema: "dsi.citation.v1", kind: "git", repo, commit, path, blob, start_line, end_line, start_byte, end_byte, span_sha256: sha256(bytes.subarray(start_byte, end_byte)) });
}

/** Re-reads the cited span from Git. Returns null when it holds, or the reason when it does not. */
export function citationProblem(clone, c, text) {
  try {
    const row = gitRead(clone, ["ls-tree", "-z", "--full-tree", c.commit, "--", c.path]).stdout.toString("utf8").split("\0")[0];
    if (row.split(/[ \t]/)[2] !== c.blob) return "blob_not_at_path";
    const bytes = readBlobs(clone, [c.blob]).get(c.blob);
    const { start_byte, end_byte } = gitCitation({ ...c, bytes });
    if (start_byte !== c.start_byte || end_byte !== c.end_byte) return "span_mismatch";
    const span = bytes.subarray(start_byte, end_byte);
    if (sha256(span) !== c.span_sha256) return "span_digest_mismatch";
    return span.toString("utf8") === text ? null : "text_differs_from_source";
  } catch (e) {
    if (e instanceof DsiError) return "citation_unreadable";
    throw e;
  }
}

/** Word search over named paths of one pinned commit. exclusion: the list of #4, which `dsi ask` always passes. proposals: [{ ref, commit }] are searched too and stay labelled. */
export function createGitEvidence({ clone, repo, scope, proposals = [], now, exclusion = null, limit = 6, window = 24, max_file_bytes = 400_000 }) {
  if (!scope?.length) fail("usage", "path_scope_required");
  return {
    verify: (citation, text) => (citation.kind === "git" ? citationProblem(clone, citation, text) : "document_not_verifiable"),
    search({ question, revision }) {
      const terms = [...new Set(words(question))], gaps = [], spans = [];
      for (const { ref, commit } of [{ ref: null, commit: revision }, ...proposals.map((p) => ({ ref: p.ref, commit: resolveCommit(clone, p.commit) }))]) {
        const tree = listTree(clone, commit).filter((f) => f.type === "blob" && f.validPath && f.mode !== "120000" && inScope(f.path, scope));
        if (!tree.length) gaps.push("scope_has_no_files");
        const files = tree.filter((f) => TEXT_FILE.test(f.path) && !heldOutPath(f.path) && f.bytes > 0 && f.bytes <= max_file_bytes);
        if (files.length < tree.length) gaps.push("files_skipped");
        const blobs = readBlobs(clone, files.map((f) => f.oid));
        for (const f of files) {
          const bytes = blobs.get(f.oid);
          if (exclusion && excluded(exclusion, { digest: sha256(bytes), citation: { path: f.path } })) { gaps.push("evaluation_material_left_out"); continue; }
          const at = lineStarts(bytes), path = new Set(words(f.path));
          for (let s = 1; s <= at.length; s += window) {
            const e = Math.min(at.length, s + window - 1);
            const text = bytes.subarray(at[s - 1], at[e] ?? bytes.length).toString("utf8");
            const have = new Set(words(text));
            const hits = terms.filter((t) => have.has(t) || path.has(t));
            if (hits.length && exclusion && excluded(exclusion, { digest: sha256(text) })) { gaps.push("evaluation_material_left_out"); continue; }
            if (hits.length && text.trim()) spans.push({ ref, commit, f, bytes, s, e, text, hits });
          }
        }
      }
      /* A word that occurs in few spans says more than a common one. */
      const seen = new Map();
      for (const x of spans) for (const t of x.hits) seen.set(t, (seen.get(t) ?? 0) + 1);
      for (const x of spans) x.score = x.hits.reduce((n, t) => n + Math.log(1 + spans.length / seen.get(t)), 0);
      spans.sort((a, b) => b.score - a.score || compare(a.f.path, b.f.path) || a.s - b.s || compare(a.commit, b.commit));
      const items = spans.slice(0, limit).map((x) => {
        const citation = gitCitation({ repo, commit: x.commit, path: x.f.path, blob: x.f.oid, bytes: x.bytes, start_line: x.s, end_line: x.e });
        return {
          evidence: assertContract("evidence", {
            schema: "dsi.evidence.v1", id: `evidence.${digest(citation).slice(0, 16)}`, kind: "source-code", trust: "deterministic", admission: "admitted", classification: "public",
            summary: `Lines ${x.s} to ${x.e} of a file at a pinned commit.`, content_digest: sha256(x.text), citations: [citation], produced_by: TOOL, produced_at: now, parents: [],
          }),
          text: x.text, proposal: x.ref ? { ref: x.ref } : null, conflicts_with: [],
        };
      });
      return { items, gaps: [...new Set(gaps)].sort() };
    },
  };
}
