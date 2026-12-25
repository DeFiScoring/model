// Ranks the product symbols that can explain a failure. Each suspect lists its reasons and a citation.
import { compare } from "../lib/canonical.mjs";
import { cite } from "../index/query.mjs";
import { extractFacts } from "../index/facts.mjs";
import { link } from "../index/link.mjs";
import { frames } from "./failure.mjs";

const named = (word, text) => new RegExp(`(?<![\\w$])${word.replace(/[$.]/g, "\\$&")}(?![\\w$])`).test(text);
const WEIGHT = Object.freeze({ in_stack: 0.35, changed_since_good: 0.3, reached_from_test: 0.2, names_the_difference: 0.15 });

/**
 * Edges of the base, with the test file read from `text` because no commit may hold it yet.
 * The failing test's own body is the best start, so symbols that only other tests name count less.
 */
export function edgesWith(built, path, text, title) {
  const own = extractFacts(path, "javascript", Buffer.from(text));
  let { edges } = built.index;
  if (!built.index.files[path]) {
    const facts = Object.fromEntries(Object.entries(built.facts).filter(([, f]) => !f.unreadable));
    edges = link({ facts: { ...facts, [path]: own }, excluded: new Map() }).edges;
  }
  const bodies = own.tests.filter((t) => t.title === title);
  if (bodies.length !== 1) return edges;
  const body = Buffer.from(text).subarray(bodies[0].span.start, bodies[0].span.end).toString();
  return edges.map((e) => (e.from.path === path && !(e.to.symbol && named(e.to.symbol, body)) ? { ...e, confidence: e.confidence * 0.4 } : e));
}

/** What a test can reach: Map "path#symbol" → confidence, through imports and calls. */
export function reach(edges, start, { minConfidence = 0.2 } = {}) {
  const out = new Map();
  for (const e of edges) if (e.type === "calls" || e.type === "imports") (out.get(e.from.path) ?? out.set(e.from.path, []).get(e.from.path)).push(e);
  const best = new Map([[start, 1]]);
  const queue = [[start, null, 1]];
  while (queue.length) {
    const [path, symbol, c] = queue.shift();
    for (const e of out.get(path) ?? []) {
      // From a symbol, follow what it calls, and what the module needs to load at all.
      if (symbol && e.from.symbol && e.from.symbol !== symbol) continue;
      const k = e.to.symbol ? `${e.to.path}#${e.to.symbol}` : e.to.path;
      const next = c * e.confidence * (symbol && !e.from.symbol ? 0.5 : 1);
      if (next < minConfidence || (best.get(k) ?? 0) >= next) continue;
      best.set(k, next);
      queue.push([e.to.path, e.to.symbol, next]);
    }
  }
  best.delete(start);
  return best;
}

/** Words on the lines that differ in an assertion message, such as property names. */
export function differenceWords(message) {
  const lines = (message ?? "").split("\n").filter((l) => /^\s*[+-]\s/.test(l) && !/actual|expected/.test(l));
  return new Set((lines.length ? lines.join(" ") : message ?? "").match(/[A-Za-z_$][\w$]{2,}/g) ?? []);
}

/**
 * @param changed Map path → [{ from, to }] base line ranges (0-based, half open) that differ from the last good commit
 */
export function localize({ repo, index, edges = index.edges, tree, failure, error, changed = new Map(), limit = 5 }) {
  const reached = reach(edges, failure.file);
  const stack = frames(error.stack);
  const words = differenceWords(error.message);
  const list = [];
  for (const s of index.symbols) {
    if (index.files[s.path].role !== "source" || s.name.includes(".") && index.symbols.some((o) => o.path === s.path && o.name === s.name && o !== s)) continue;
    const why = {};
    const depth = stack.findIndex((f) => f.path === s.path && f.line >= s.span.line && f.line <= s.span.end_line);
    if (depth >= 0) why.in_stack = 1 / (depth + 1);
    const r = Math.max(reached.get(`${s.path}#${s.name}`) ?? 0, (reached.get(s.path) ?? 0) * 0.3);
    if (r) why.reached_from_test = r;
    if ((changed.get(s.path) ?? []).some((h) => h.from < s.span.end_line && Math.max(h.to, h.from + 1) > s.span.line - 1)) why.changed_since_good = 1;
    const body = Buffer.from(tree.files.get(s.path)).subarray(s.span.start, s.span.end).toString();
    const hit = [...words].filter((w) => named(w, body)).length;
    if (hit && r) why.names_the_difference = hit / words.size;
    // A symbol that the test cannot reach and that is not in the stack cannot explain the failure.
    if (!r && depth < 0) continue;
    const score = Object.entries(why).reduce((n, [k, v]) => n + WEIGHT[k] * v, 0);
    list.push({ path: s.path, symbol: s.name, score: Math.round(score * 1e4) / 1e4, reasons: Object.fromEntries(Object.entries(why).map(([k, v]) => [k, Math.round(v * 1e4) / 1e4])), span: s.span });
  }
  list.sort((a, b) => b.score - a.score || compare(a.path, b.path) || compare(a.symbol, b.symbol));
  return list.slice(0, limit).map(({ span, ...x }) => ({ ...x, line: span.line, end_line: span.end_line, citation: cite(repo, index, x.path, span) }));
}
