// Cuts the files of a code index (#9) into passages with byte-exact Git citations.
// The index and the file reader are passed in, so this module does not depend on how the index was built.
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { assertContract } from "../contracts/index.mjs";
import { secretKind, shortId } from "../intake/kit.mjs";

const utf8 = new TextDecoder("utf-8", { fatal: true });
/** A comment block up to this size stays with the definition that follows it. */
const LEAD_BYTES = 1200;

/** Byte offsets at which lines start, with the end of the file as the last entry. */
function lineStarts(bytes) {
  const at = [0];
  for (let i = bytes.indexOf(10); i >= 0; i = bytes.indexOf(10, i + 1)) if (i + 1 < bytes.length) at.push(i + 1);
  at.push(bytes.length);
  return at;
}

/** Line ranges [from, to) that follow the outermost definitions and are at most max_bytes long, except for one longer line. */
function pieces(starts, symbols, max_bytes) {
  const lines = starts.length - 1, lineOf = (byte) => { let lo = 0, hi = lines - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (starts[m] <= byte) lo = m; else hi = m - 1; } return lo; };
  const cuts = new Set([0, lines]);
  let end = 0;
  for (const s of [...symbols].sort((a, b) => a.span.start - b.span.start || b.span.end - a.span.end)) {
    if (s.span.start < end) continue;
    const first = lineOf(s.span.start), previous = lineOf(Math.max(0, end - 1)) + (end ? 1 : 0);
    // Comments above a definition explain it. A longer stretch of other code becomes its own passage.
    if (starts[first] - starts[Math.min(previous, first)] > LEAD_BYTES) cuts.add(first);
    end = s.span.end;
    cuts.add(lineOf(end - 1) + 1);
  }
  const order = [...cuts].sort((a, b) => a - b), out = [];
  for (let i = 1; i < order.length; i++) {
    let from = order[i - 1];
    for (let to = from + 1; to <= order[i]; to++) if (to === order[i] || starts[to + 1] - starts[from] > max_bytes) { out.push([from, to]); from = to; }
  }
  return out;
}

/**
 * index: a dsi.code-index.v1 document. read(paths) returns a Map from path to the bytes of that blob.
 * Returns the code port of createRetriever(), plus the files and passages that were left out.
 */
export function codePool({ index, read, max_bytes = 4000, include = () => true }) {
  if (index?.schema !== "dsi.code-index.v1" || !/^[0-9a-f]{40}$/.test(index.commit)) fail("usage", "code_index_malformed");
  const paths = Object.keys(index.files).filter((p) => include(p, index.files[p])).sort(compare), bytesOf = read(paths), symbols = new Map(), chunks = [], skipped = [];
  for (const s of index.symbols) symbols.set(s.path, [...(symbols.get(s.path) ?? []), s]);
  for (const path of paths) {
    const bytes = bytesOf.get(path), own = symbols.get(path) ?? [];
    if (!bytes) fail("drift", "code_blob_missing", path);
    if (bytes.length !== index.files[path].bytes || own.some((s) => s.span.end > bytes.length)) fail("drift", "code_blob_changed", path);
    let text;
    try { text = utf8.decode(bytes); } catch { skipped.push({ path, reason: "not_text" }); continue; }
    if (text.includes("\0")) { skipped.push({ path, reason: "not_text" }); continue; }
    const starts = lineStarts(bytes);
    for (const [from, to] of pieces(starts, own, max_bytes)) {
      const start = starts[from], end = starts[to], span = bytes.subarray(start, end), body = Buffer.from(span).toString("utf8");
      if (!body.trim()) continue;
      if (secretKind(body)) { skipped.push({ path, start_line: from + 1, reason: "secret_like_value" }); continue; }
      const names = own.filter((s) => s.span.start >= start && s.span.start < end).map((s) => s.name), h = sha256(span);
      const citation = assertContract("citation", { schema: "dsi.citation.v1", kind: "git", repo: index.repo, commit: index.commit, path, blob: index.files[path].blob, start_line: from + 1, end_line: to, start_byte: start, end_byte: end, span_sha256: h });
      chunks.push(Object.freeze({ id: shortId("code", { path, start, h }), title: [path, ...names.slice(0, 8)].join(" "), symbols: Object.freeze([...new Set(names)]), text: body, digest: h, citation }));
    }
  }
  return { revision: index.commit, index_digest: digest(index), chunks: () => chunks, skipped };
}
