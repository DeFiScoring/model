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

/** Weighted terms of each item. Term numbers follow the sort order of the words, so every sum has one fixed order. */
export function vectors(items) {
  const df = new Map(), docs = items.map((x) => {
    const tf = new Map(), title = words(untag(x.title));
    for (const w of [...title, ...title, ...words(textOf(x))]) tf.set(w, (tf.get(w) ?? 0) + 1);
    for (const w of tf.keys()) df.set(w, (df.get(w) ?? 0) + 1);
    return tf;
  });
  const names = [...df.keys()].sort(compare), id = new Map(names.map((w, i) => [w, i])), n = items.length;
  return { df: Int32Array.from(names, (w) => df.get(w)), rows: docs.map((tf) => {
    const terms = Int32Array.from(tf.keys(), (w) => id.get(w)).sort(), weights = new Float64Array(terms.length); let norm = 0;
    terms.forEach((t, i) => { const w = names[t], s = (1 + Math.log(tf.get(w))) * Math.log(1 + n / df.get(w)); weights[i] = s; norm += s * s; });
    norm = Math.sqrt(norm) || 1;
    for (let i = 0; i < weights.length; i++) weights[i] /= norm;
    return { terms, weights };
  }) };
}
/** Adds in term order, so the result does not depend on which item comes first. */
function product(a, b) {
  let dot = 0;
  for (let i = 0, j = 0; i < a.terms.length && j < b.terms.length;) { const d = a.terms[i] - b.terms[j]; if (d === 0) dot += a.weights[i++] * b.weights[j++]; else if (d < 0) i++; else j++; }
  return dot;
}
function find(sorted, value) { let a = 0, z = sorted.length - 1; while (a < z) { const m = (a + z) >> 1; if (sorted[m] < value) a = m + 1; else z = m; } return a; }
const lists = (keys) => { const post = new Map(); keys.forEach((l, i) => { for (const k of l) (post.get(k) ?? post.set(k, []).get(k)).push(i); }); return post; };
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
  // Items that share a rare word are candidates. Words in more than a tenth of the items say little and cost most.
  const { df, rows } = vectors(items), n = items.length, cap = Math.max(20, n * 0.1), rare = (t) => df[t] > 1 && df[t] <= cap, post = lists(rows.map((r) => r.terms.filter(rare)));
  const common = rows.map((r) => Math.sqrt(r.terms.reduce((sum, t, k) => (rare(t) ? sum : sum + r.weights[k] ** 2), 0)));
  const structural = method === "structural", marks = structural ? items.map(distinct) : null, marked = structural ? lists(marks) : null, titles = structural ? items.map((x) => subjects(x.title)) : null, said = structural ? items.map(sentences) : null, out = [];
  const sum = new Float64Array(n), named = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const near = [], { terms, weights } = rows[i], together = [];
    terms.forEach((t, k) => {
      if (!rare(t)) return;
      const l = post.get(t);
      for (let q = l.length - 1; q >= 0 && l[q] > i; q--) { const j = l[q], r = rows[j]; if (sum[j] === 0) near.push(j); sum[j] += weights[k] * r.weights[find(r.terms, t)]; }
    });
    if (marks) for (const m of marks[i]) { const l = marked.get(m); for (let q = l.length - 1; q >= 0 && l[q] > i; q--) if (!named[l[q]]) { named[l[q]] = 1; together.push(l[q]); } }
    for (const j of near) {
      // The common words can add at most the product of their lengths. Most candidates end here.
      const most = sum[j] + common[i] * common[j] + 1e-9; sum[j] = 0;
      if (most < min && !named[j]) continue;
      const dot = product(rows[i], rows[j]), m = marks && overlap(marks[i], marks[j]);
      // Below the limit, only the same sentence about the same files can still count.
      if (dot < min && !(m >= 0.5)) continue;
      let score = dot;
      if (marks) { const t = overlap(titles[i], titles[j]) ?? 0; score = dot * (0.7 + 0.3 * t) * (m === null ? 1 : 0.6 + 0.4 * m); if (m >= 0.5 && said[i].intersection(said[j]).size) score = Math.max(score, 0.75); }
      if (score >= min) out.push({ a: items[i].number, b: items[j].number, score: Math.round(Math.min(1, score) * 1e4) / 1e4 });
    }
    for (const j of together) named[j] = 0;
  }
  return out.sort((x, y) => y.score - x.score || x.a - y.a || x.b - y.b);
}

/** at → how alike the words of that item are to every item, from 0 to 1, in the order of the items. */
export function likeness(items) { const { rows } = vectors(items); return (at) => rows.map((r) => product(rows[at], r)); }
