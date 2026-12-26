// Ranking arms over one pool. An arm sees only passages that already passed every filter, so a filtered
// passage cannot influence term statistics, neighbours or scores.
import { compare } from "../lib/canonical.mjs";

/** Words that carry the grammar of a question and not its subject. */
const STOP = new Set("a about am an and any are as at be been being but by can could did do does each either for from had has have having he her here his how i if in into is it its just me my no not now of on one or our out she should so some such than that the their them then there these they this those to today us was we were what when where whether which who whom whose why will with would you your".split(" "));
const FNV = (s) => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193); return h >>> 0; };

/** Drops a plural or verb ending, so that "reorganizations" meets "reorganization". It is deliberately small. */
const stem = (w) => (/^\p{Ll}{5,}$/u.test(w) ? w.replace(/(?:ies)$/, "y").replace(/(?:ing|ed|es|s)$/, (e, at) => (at >= 4 && !/ss$/.test(w) ? "" : e)).replace(/e$/, "") : w);
const SPLIT = new Map();
/** Lower-case words. An identifier also gives its parts: `reserveFactor_bps` -> reservefactor_bps, reserve, factor, bps. */
export function words(text) {
  const out = [];
  for (const w of text.normalize("NFKC").match(/[\p{L}\p{N}_$]+/gu) ?? []) {
    const known = SPLIT.get(w);
    if (known) { for (const p of known) out.push(p); continue; }
    const at = out.length, parts = w.replace(/(\p{Ll}|\p{N})(\p{Lu})/gu, "$1 $2").replace(/(\p{Lu})(\p{Lu}\p{Ll})/gu, "$1 $2").split(/[\s_$]+/).filter(Boolean).map((p) => p.toLowerCase());
    for (const p of parts.length > 1 ? [w.toLowerCase(), ...parts] : parts) if (!STOP.has(p) && (p.length > 1 || /\p{N}/u.test(p))) out.push(stem(p));
    // Source code repeats its names, so most words were split before. Long tokens are data, and the limit bounds the memory.
    if (w.length <= 64) { if (SPLIT.size >= 200_000) SPLIT.clear(); SPLIT.set(w, out.slice(at)); }
  }
  return out;
}
/** Words that must match as written: quoted text, and names or IDs with a digit, inner capital, underscore or hyphenated number. */
export function literals(query) {
  const quoted = [...query.matchAll(/["`]([^"`]{2,200})["`]/g)].map((m) => m[1]);
  const bare = (query.replace(/["`][^"`]{2,200}["`]/g, " ").match(/[\p{L}\p{N}_$]+(?:-[\p{L}\p{N}]+)*/gu) ?? []).filter((w) => w.length > 2 && (/\p{Ll}\p{Lu}|_|\$/u.test(w) || (/\p{N}/u.test(w) && /\p{L}/u.test(w))));
  return [...new Set([...quoted, ...bare])];
}
/** Words that ask where something is or what it says. They describe the question, so a passage does not have to contain them. */
const LOOKUP = new Set(["show", "say", "find", "defined", "definition", "function", "located", "implemented", "mention", "describe", "explain", "list", "tell", "happen", "current", "currently"].map(stem));
const order = (docs, scores) => scores.map((score, i) => ({ i, score })).filter((x) => x.score > 0).sort((a, b) => b.score - a.score || compare(docs[a.i].id, docs[b.i].id));
const searchable = (d) => `${d.title ?? ""}\n${d.topic ?? ""}\n${d.citation.path ?? ""}\n${(d.original_ids ?? []).join(" ")}\n${d.text}`;
const bounded = (hay, needle) => { for (let at = hay.indexOf(needle); at >= 0; at = hay.indexOf(needle, at + 1)) if (!/[\p{L}\p{N}_]/u.test(hay[at - 1] ?? " ") && !/[\p{L}\p{N}_]/u.test(hay[at + needle.length] ?? " ")) return true; return false; };

function trigrams(text, dim) {
  const v = new Float64Array(dim);
  for (const w of words(text)) { const s = `\u0002${w}\u0003`; for (let i = 0; i + 3 <= s.length; i++) v[FNV(s.slice(i, i + 3)) % dim]++; }
  return unit(v);
}
export function unit(v) { let n = 0; for (const x of v) n += x * x; n = Math.sqrt(n); return n > 0 ? v.map((x) => x / n) : v; }
export const dot = (a, b) => { let s = 0; for (let i = 0; i < a.length; i++) s += a[i] * b[i]; return s; };

function analyse(text) {
  const list = words(text), m = new Map();
  for (const w of list) m.set(w, (m.get(w) ?? 0) + 1);
  return { text, list, m, n: list.length, grams: null };
}
/**
 * Term statistics of one pool, for exactly these passages. previous is an index with the same settings. Its analysis is
 * reused for a passage whose searchable text did not change. Nothing else is taken over, so a passage that left the
 * pool leaves no trace in the statistics.
 */
export function buildIndex(docs, { dim = 1024, previous = null } = {}) {
  const old = previous?.dim === dim ? previous.analysed : new Map(), analysed = new Map(), bags = docs.map((d) => { const t = searchable(d), a = analysed.get(t) ?? old.get(t) ?? analyse(t); analysed.set(t, a); return a; }), texts = bags.map((b) => b.text), lists = bags.map((b) => b.list);
  const df = new Map();
  for (const b of bags) for (const w of b.m.keys()) df.set(w, (df.get(w) ?? 0) + 1);
  const mean = bags.reduce((s, b) => s + b.n, 0) / (bags.length || 1) || 1;
  const idf = (w) => Math.log(1 + (docs.length - (df.get(w) ?? 0) + 0.5) / ((df.get(w) ?? 0) + 0.5));
  return {
    docs, dim, analysed, reused: [...analysed.keys()].filter((t) => old.has(t)).length,
    exact(q) { const ls = literals(q); return ls.length ? order(docs, texts.map((t) => ls.filter((l) => bounded(t, l)).length / ls.length)) : []; },
    lexical(q) {
      const qs = [...new Set(words(q))];
      return order(docs, bags.map((b) => qs.reduce((s, w) => { const f = b.m.get(w) ?? 0; return f ? s + idf(w) * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * b.n / mean)) : s; }, 0)));
    },
    hashed(q) { const v = trigrams(q, dim); return order(docs, bags.map((b) => dot(b.grams ??= trigrams(b.text, dim), v))); },
    /** Code that defines a named symbol, and not only mentions it. */
    symbol(q) { const ls = literals(q), names = ls.length ? ls : (q.match(/[\p{L}_$][\p{L}\p{N}_$]{2,}/gu) ?? []); return names.length ? order(docs, docs.map((d) => (d.symbols ?? []).filter((s) => names.includes(s)).length)) : []; },
    /** Share of the query's informative words that the passage holds, weighted by rarity. A word absent from the pool counts as missing. absent lowers its weight, because a reader also uses words that no source has. */
    coverage(q, i, absent = 1) { const qs = [...new Set(words(q))], all = qs.reduce((s, w) => s + idf(w) * (df.has(w) ? 1 : absent), 0); return all ? qs.reduce((s, w) => s + (bags[i].m.has(w) ? idf(w) : 0), 0) / all : 0; },
    /** True when the passage uses every one of these names. The words of a name have to stand side by side. */
    holds: (names, i) => names.every((n) => { const ws = n.flatMap((w) => words(w).slice(0, 1)); return ws.length === 0 || lists[i].some((_, at, list) => ws.every((w, k) => list[at + k] === w)); }),
    /** The same share for the words next to the named identifiers. Naming a function is no evidence for a question about its audit. */
    about(q, i, absent = 1) {
      const names = new Set(literals(q).flatMap(words)), rest = names.size ? [...new Set(words(q))].filter((w) => !names.has(w) && !LOOKUP.has(w)) : [];
      return rest.length ? this.coverage(rest.join(" "), i, absent) : 1;
    },
    /** True when the passage uses every part of a named identifier, side by side and in order, in full or as the start of a word: "ray multiplication" for rayMul. */
    related: (q, i) => literals(q).some((l) => { const parts = words(l).slice(1); return parts.length > 1 && lists[i].some((_, at, list) => parts.every((w, n) => list[at + n] === w || (w.length > 2 && list[at + n]?.startsWith(w)))); }),
  };
}

/** Reciprocal rank fusion. Only ranks are combined, because the scores of two arms are not comparable. */
export function fuse(docs, lists, { constant = 60, depth = 50 } = {}) {
  const out = new Map();
  for (const [arm, list] of Object.entries(lists)) list.slice(0, depth).forEach(({ i }, r) => { const e = out.get(i) ?? { i, score: 0, ranks: {} }; e.score += 1 / (constant + r + 1); e.ranks[arm] = r + 1; out.set(i, e); });
  return [...out.values()].sort((a, b) => b.score - a.score || compare(docs[a.i].id, docs[b.i].id));
}
/** For a stored index, which has to split and match exactly as this file does. */
export { bounded, searchable };
