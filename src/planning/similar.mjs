// Finds similar items without a model. Three methods share one interface, so their cost and quality can be compared.
import { compare, sha256 } from "../lib/canonical.mjs";
import { words } from "./text.mjs";

/** Tracking tags such as [ABC-12]. A tag such as [iOS] is part of the subject. */
const untag = (t) => t.replace(/\[(?:[A-Z]{1,10}-\d{1,6}|[MP]\d{1,2})\]/g, " ");
const textOf = (x) => `${untag(x.title)}\n${x.parsed?.objective ? x.body.slice(x.parsed.objective.start, x.parsed.objective.end) : x.body.slice(0, 3000)}`;
/** Equal after case, spacing, punctuation and tracking tags are ignored. Comparison signs change the meaning, so they stay. */
export const exactKey = (x) => sha256(`${untag(x.title)}\n${x.body}`.toLowerCase().replace(/[^\p{L}\p{N}<>=]+/gu, " ").trim());

/** Terms that differ make two items about different things, even when every other word is equal. */
const distinct = (x) => new Set([...(x.parsed?.symbols ?? []).map((s) => s.name), ...(x.parsed?.mentions ?? []).map((m) => m.path), ...(x.parsed?.owned_paths ?? []).map((m) => m.path)]);
/** Whole sentences of the problem text. The same sentence about the same files is a strong sign. */
const sentences = (x) => new Set(textOf(x).split("\n").slice(1).join("\n").split(/[.!?]\s|\n/).filter((s) => !/\b(?:own(?:s|ed|ership)?|depends|blocked)\b/i.test(s)).map((s) => words(s.replace(/\([^)]*\)/g, " ")).join(" ")).filter((s) => s.split(" ").length >= 5));
const subjects = (title) => new Set(words(untag(title)));

export function vectors(items) {
  const df = new Map(), docs = items.map((x) => {
    const tf = new Map(), title = words(untag(x.title));
    for (const w of [...title, ...title, ...words(textOf(x))]) tf.set(w, (tf.get(w) ?? 0) + 1);
    for (const w of tf.keys()) df.set(w, (df.get(w) ?? 0) + 1);
    return tf;
  });
  const n = items.length;
  return { df, rows: docs.map((tf) => {
    const v = new Map(); let norm = 0;
    for (const [w, c] of [...tf].sort((a, b) => compare(a[0], b[0]))) { const s = (1 + Math.log(c)) * Math.log(1 + n / df.get(w)); v.set(w, s); norm += s * s; }
    norm = Math.sqrt(norm) || 1;
    for (const [w, s] of v) v.set(w, s / norm);
    return v;
  }) };
}
const overlap = (a, b) => { if (!a.size && !b.size) return null; let n = 0; for (const x of a) if (b.has(x)) n++; return n / (a.size + b.size - n); };

/**
 * Pairs with a score from 0 to 1. method: "exact", "lexical" or "structural".
 * structural: the lexical score, lowered when the named files and symbols or the words of the titles differ,
 * and at least 0.75 when the same sentence is said about the same files.
 */
export function similarPairs(items, { method = "structural", min = 0.3 } = {}) {
  if (method === "exact") {
    const by = new Map(); items.forEach((x, i) => { const k = exactKey(x); (by.get(k) ?? by.set(k, []).get(k)).push(i); });
    return [...by.values()].flatMap((g) => g.flatMap((i, n) => g.slice(n + 1).map((j) => ({ a: items[i].number, b: items[j].number, score: 1 }))));
  }
  const { df, rows } = vectors(items), post = new Map(), cap = Math.max(20, items.length * 0.1);
  rows.forEach((v, i) => { for (const w of v.keys()) if (df.get(w) > 1 && df.get(w) <= cap) (post.get(w) ?? post.set(w, []).get(w)).push(i); });
  const marks = method === "structural" ? items.map(distinct) : null, titles = method === "structural" ? items.map((x) => subjects(x.title)) : null, said = method === "structural" ? items.map(sentences) : null, out = [];
  for (let i = 0; i < rows.length; i++) {
    const near = new Set();
    for (const w of rows[i].keys()) for (const j of post.get(w) ?? []) if (j > i) near.add(j);
    for (const j of near) {
      let dot = 0; const [s, l] = rows[i].size < rows[j].size ? [rows[i], rows[j]] : [rows[j], rows[i]];
      for (const [w, x] of s) dot += x * (l.get(w) ?? 0);
      const m = marks && overlap(marks[i], marks[j]);
      // Below the limit, only the same sentence about the same files can still count.
      if (dot < min && !(m >= 0.5)) continue;
      let score = dot;
      if (marks) { const t = overlap(titles[i], titles[j]) ?? 0; score = dot * (0.7 + 0.3 * t) * (m === null ? 1 : 0.6 + 0.4 * m); if (m >= 0.5 && said[i].intersection(said[j]).size) score = Math.max(score, 0.75); }
      if (score >= min) out.push({ a: items[i].number, b: items[j].number, score: Math.round(Math.min(1, score) * 1e4) / 1e4 });
    }
  }
  return out.sort((x, y) => y.score - x.score || x.a - y.a || x.b - y.b);
}
