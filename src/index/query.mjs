// Queries over one index. Every answer names its revision, and every location can be turned into a citation.
import { canonical, compare, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { listTree, readBlobs, resolveCommit } from "../git/objects.mjs";
import { assertContract } from "../contracts/index.mjs";

/** Refuses an answer from an index of another revision. */
export function requireRevision(index, commit) {
  if (index.commit !== commit) fail("drift", "index_revision_mismatch", `index is at ${index.commit.slice(0, 12)}`);
  return index;
}

/** Definitions of a name. More than one means the caller must choose: this function never does. */
export const findSymbols = (index, name) => index.symbols.filter((s) => s.name === name || s.name.endsWith(`.${name}`));

const keyOf = (n) => (n.path ? `${n.path}#${n.symbol ?? ""}` : canonical(n));

/**
 * What a change to a file or symbol can affect. A symbol start follows only edges to that symbol, plus
 * file-level edges when the file is given. Confidence is the product along the best path. There is no depth
 * limit unless the caller sets one. `cut` says how many steps the depth left out, `cut_confidence` how many the confidence.
 */
export function impact(index, start, { minConfidence = 0.3, maxDepth = Infinity } = {}) {
  const targets = Array.isArray(start) ? start : [start];
  const back = new Map();
  const add = (to, e, node) => (back.get(to) ?? back.set(to, []).get(to)).push({ e, node });
  for (const e of index.edges) {
    if (e.type === "tested-by") { add(keyOf(e.from), e, e.to); continue; }
    add(keyOf(e.to), e, e.from);
    // The code that serves a route or creates a table affects whoever uses it.
    if (e.type === "implements-route" || e.type === "migrates") add(keyOf(e.from), e, e.to);
  }
  const symbolsOf = new Map();
  for (const s of index.symbols) (symbolsOf.get(s.path) ?? symbolsOf.set(s.path, new Set()).get(s.path)).add(s.name);
  const best = new Map();
  const queue = [];
  const cut = new Set(), weak = new Set();
  const visit = (node, confidence, depth, via) => {
    const k = keyOf(node);
    if (confidence >= minConfidence && depth > maxDepth && !best.has(k)) cut.add(k);
    if (confidence < minConfidence && !best.has(k)) weak.add(k);
    if (confidence < minConfidence || depth > maxDepth || (best.get(k)?.confidence ?? 0) >= confidence) return;
    best.set(k, { node, confidence, depth, via });
    queue.push(k);
  };
  for (const t of targets) {
    const [path, symbol = null] = t.split("#");
    if (!Object.hasOwn(index.files, path)) fail("usage", "path_not_indexed", path);
    if (symbol && !symbolsOf.get(path)?.has(symbol)) fail("usage", "symbol_not_indexed", t);
    visit({ path, symbol }, 1, 0, null);
    if (!symbol) for (const s of symbolsOf.get(path) ?? []) visit({ path, symbol: s }, 1, 0, null);
  }
  while (queue.length) {
    const k = queue.shift();
    const cur = best.get(k);
    for (const { e, node } of back.get(k) ?? []) visit(node, Math.round(cur.confidence * e.confidence * 1e4) / 1e4, cur.depth + 1, { type: e.type, basis: e.basis, from: k });
  }
  const reached = [...best.values()].filter((b) => b.depth > 0).sort((a, b) => b.confidence - a.confidence || compare(keyOf(a.node), keyOf(b.node)));
  const byRole = (role) => { const m = new Map(); for (const b of reached) if (b.node.path && index.files[b.node.path].role === role && !m.has(b.node.path)) m.set(b.node.path, b.confidence); return [...m].map(([path, confidence]) => ({ path, confidence })); };
  const scope = new Set([...targets.map((t) => t.split("#")[0])]);
  return {
    commit: index.commit, start: targets, reached, cut: [...cut].filter((k) => !best.has(k)).length, cut_confidence: [...weak].filter((k) => !best.has(k)).length,
    tests: byRole("test"), sources: byRole("source").filter((s) => !scope.has(s.path)), docs: [...byRole("doc"), ...byRole("decision")],
    routes: reached.filter((b) => b.node.route).map((b) => ({ ...b.node.route, confidence: b.confidence })),
    tables: reached.filter((b) => b.node.table).map((b) => ({ ...b.node, confidence: b.confidence })),
    // What this answer cannot see: edges that leave the affected files unresolved.
    unresolved: index.unresolved.filter((u) => scope.has(u.from.path) || targets.some((t) => t.split("#")[1] && u.target === t.split("#")[1])).length,
  };
}

/** A dsi.citation.v1 for a byte range of an indexed file. */
export function cite(repo, index, path, { start, end }) {
  const f = Object.hasOwn(index.files, path) ? index.files[path] : fail("usage", "path_not_indexed", path);
  const bytes = readBlobs(repo, [f.blob]).get(f.blob);
  if (start < 0 || end > bytes.length || end <= start) fail("usage", "bad_range");
  const line = (at) => { let n = 1; for (let i = bytes.indexOf(10); i >= 0 && i < at; i = bytes.indexOf(10, i + 1)) n++; return n; };
  return assertContract("citation", {
    schema: "dsi.citation.v1", kind: "git", repo: index.repo, commit: index.commit, path, blob: f.blob,
    start_line: line(start), end_line: line(end - 1), start_byte: start, end_byte: end, span_sha256: sha256(bytes.subarray(start, end)),
  });
}

/** Resolves a Git citation again from the repository alone. Returns the cited text or a refusal reason. */
export function resolveCitation(repo, name, citation) {
  assertContract("citation", citation);
  if (citation.kind !== "git") return { ok: false, reason: "not_a_git_citation" };
  if (citation.repo !== name) return { ok: false, reason: "other_repository" };
  const entry = listTree(repo, resolveCommit(repo, citation.commit)).find((e) => e.path === citation.path);
  if (!entry || entry.mode === "120000" || entry.oid !== citation.blob) return { ok: false, reason: "blob_mismatch" };
  const bytes = readBlobs(repo, [entry.oid]).get(entry.oid);
  const span = bytes.subarray(citation.start_byte, citation.end_byte);
  if (span.length !== citation.end_byte - citation.start_byte || sha256(span) !== citation.span_sha256) return { ok: false, reason: "span_mismatch" };
  const line = (at) => bytes.subarray(0, at).filter((b) => b === 10).length + 1;
  if (line(citation.start_byte) !== citation.start_line || line(citation.end_byte - 1) !== citation.end_line) return { ok: false, reason: "line_mismatch" };
  return { ok: true, text: span.toString("utf8") };
}
