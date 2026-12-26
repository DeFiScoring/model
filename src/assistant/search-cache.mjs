// A stored word index over the code passages of one revision, so that a question does not split the repository again (#13).
//
// It holds words, counts and positions. It holds no passage text. For each question it picks the passages that can reach
// the first ranks, and codePool() cuts exactly those again from Git. So the text, its digest and its citation always
// come from the pinned commit. A damaged file is found by its digest and built again. The digest is no signature: whoever can
// write to DSI_HOME can change the order of the passages or hide some, as with the code index itself, but cannot alter their text.
//
// The result is the same as that of the retriever over the whole pool. test/assistant/search-cache.test.mjs compares them.
import { mkdirSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { excluded } from "../knowledge/release/exclusion.mjs";
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { codePool } from "../retrieval/code-pool.mjs";
import { bounded, literals, searchable, words } from "../retrieval/rank.mjs";

const FORMAT = 1, ARMS = ["exact", "lexical"];
const COLUMNS = ["file", "start", "length", "at", "doc", "count"];
/** The rules that decide what a passage is and how it is split. Another version of any of them makes another index. */
const RULES = ["./search-cache.mjs", "../retrieval/rank.mjs", "../retrieval/code-pool.mjs", "../intake/kit.mjs", "../knowledge/release/exclusion.mjs", "../lib/canonical.mjs"];
/** An identifier that words() splits. */
const PARTS = /[_$]|[\p{Ll}\p{N}]\p{Lu}|\p{Lu}\p{Lu}\p{Ll}/u;
let rules = null;
const rulesDigest = () => rules ??= digest([process.versions.unicode, ...RULES.map((f) => sha256(readFileSync(new URL(f, import.meta.url))))]);

/** What the stored index depends on. The commit fixes every file. index_digest is the digest that came with the code index. */
export const cacheKey = ({ index, index_digest, exclusion }) => digest({ format: FORMAT, repo: index.repo, commit: index.commit, index: index_digest, exclusion: exclusion.digest, rules: rulesDigest() });

class Column {
  constructor() { this.a = new Uint32Array(1 << 16); this.n = 0; }
  push(v) { if (this.n === this.a.length) { const b = new Uint32Array(this.n * 2); b.set(this.a); this.a = b; } this.a[this.n++] = v; }
  done() { return this.a.slice(0, this.n); }
}

/** Splits every passage once. A passage of the evaluation is left out before anything is counted. */
export function buildCache({ index, chunks, exclusion }) {
  const terms = new Map(), files = new Map(), ids = [], odd = [], file = new Column(), start = new Column(), length = new Column(), T = new Column(), D = new Column(), C = new Column();
  let left_out = 0;
  for (const c of chunks) {
    if (excluded(exclusion, c)) { left_out++; continue; }
    const at = ids.length, bag = new Map(), text = searchable(c);
    let n = 0;
    for (const w of words(text)) { bag.set(w, (bag.get(w) ?? 0) + 1); n++; }
    for (const [w, count] of bag) { let t = terms.get(w); if (t === undefined) terms.set(w, t = terms.size); T.push(t); D.push(at); C.push(count); }
    if (!files.has(c.citation.path)) files.set(c.citation.path, files.size);
    ids.push(c.id); file.push(files.get(c.citation.path)); start.push(c.citation.start_byte); length.push(n);
    // Splitting works on normalized text and an exact match on the original, so these passages are always compared.
    if (text.normalize("NFKC") !== text) odd.push(at);
  }
  const names = [...terms.keys()], order = names.map((_, i) => i).sort((a, b) => compare(names[a], names[b])), place = new Uint32Array(names.length);
  order.forEach((t, i) => { place[t] = i; });
  const at = new Uint32Array(names.length + 1);
  for (let i = 0; i < T.n; i++) at[place[T.a[i]] + 1]++;
  for (let i = 0; i < names.length; i++) at[i + 1] += at[i];
  const next = at.slice(), doc = new Uint32Array(T.n), count = new Uint32Array(T.n);
  for (let i = 0; i < T.n; i++) { const p = next[place[T.a[i]]]++; doc[p] = D.a[i]; count[p] = C.a[i]; }
  return { head: { repo: index.repo, commit: index.commit, left_out, ids, odd, files: [...files.keys()], terms: order.map((t) => names[t]) }, columns: { file: file.done(), start: start.done(), length: length.done(), at, doc, count } };
}

const folder = (dir, index) => path.join(dir, `${index.repo.replace("/", "__")}.search`);
/** Written whole or not at all. An index of the same commit under another key is removed, for example after a change of the exclusions. */
export function saveCache(dir, key, built) {
  const where = folder(dir, built.head), head = Buffer.from(JSON.stringify({ ...built.head, key, columns: COLUMNS.map((c) => built.columns[c].length) }));
  const pad = Buffer.alloc((4 - (head.length % 4)) % 4, 32), size = Buffer.alloc(4); size.writeUInt32LE(head.length + pad.length);
  const body = Buffer.concat([size, head, pad, ...COLUMNS.map((c) => Buffer.from(built.columns[c].buffer, built.columns[c].byteOffset, built.columns[c].byteLength))]);
  mkdirSync(where, { recursive: true, mode: 0o700 });
  const file = path.join(where, `${built.head.commit}.${key.slice(0, 32)}.bin`), tmp = `${file}.${process.pid}.tmp`;
  try { writeFileSync(tmp, Buffer.concat([Buffer.from(sha256(body), "hex"), body]), { mode: 0o600, flag: "wx" }); renameSync(tmp, file); } finally { rmSync(tmp, { force: true }); }
  for (const f of readdirSync(where)) if (f.startsWith(`${built.head.commit}.`) && f.endsWith(".bin") && path.join(where, f) !== file) rmSync(path.join(where, f), { force: true });
  return file;
}
/** The stored index, or null when there is none for this key or when its bytes are not the ones that were written. */
export function loadCache(dir, key, index) {
  let raw;
  try { raw = readFileSync(path.join(folder(dir, index), `${index.commit}.${key.slice(0, 32)}.bin`)); } catch { return null; }
  try {
    const body = raw.subarray(32);
    if (sha256(body) !== raw.subarray(0, 32).toString("hex")) return null;
    const size = body.readUInt32LE(0), head = JSON.parse(body.toString("utf8", 4, 4 + size)), columns = {};
    if (head.key !== key || head.commit !== index.commit || head.repo !== index.repo) return null;
    let at = 4 + size;
    COLUMNS.forEach((c, i) => { const n = head.columns[i], copy = new Uint32Array(n); Buffer.from(copy.buffer).set(body.subarray(at, at + n * 4)); columns[c] = copy; at += n * 4; });
    return at === body.length ? { head, columns } : null;
  } catch { return null; }
}

/**
 * The code port of createRetriever() for one question: { revision, chunks(), ranker(docs) }. ranker replaces the two functions
 * of buildIndex() that use statistics of the whole pool.
 * read(paths) returns a Map from path to the bytes of that blob, as for codePool().
 */
export function questionPort({ cache, index, read, query, depth = 50 }) {
  const { ids, odd, files, terms } = cache.head, { file, start, length, at, doc, count } = cache.columns, N = ids.length;
  const find = (w) => { let lo = 0, hi = terms.length - 1; while (lo <= hi) { const m = (lo + hi) >> 1, c = compare(terms[m], w); if (c === 0) return m; if (c < 0) lo = m + 1; else hi = m - 1; } return -1; };
  const df = (t) => (t < 0 ? 0 : at[t + 1] - at[t]);
  let total = 0;
  for (const n of length) total += n;
  const mean = total / (N || 1) || 1, idfs = new Map();
  // The same formula as in buildIndex(), with the counts of the whole pool.
  const idf = (w) => { let x = idfs.get(w); if (x === undefined) { const d = df(find(w)); idfs.set(w, x = Math.log(1 + (N - d + 0.5) / (d + 0.5))); } return x; };
  const best = (scored) => scored.filter((x) => x.score > 0).sort((a, b) => b.score - a.score || compare(ids[a.i], ids[b.i]));

  const group = (list) => { const by = new Map(); for (const i of list) { const f = files[file[i]]; by.set(f, [...(by.get(f) ?? []), i]); } return by; };
  /** Cuts the files of these passages again and returns the passages themselves. */
  function cut(list) {
    const by = group(list), keep = Object.fromEntries([...by.keys()].map((p) => [p, index.files[p] ?? fail("drift", "search_cache_differs")]));
    const pool = codePool({ index: { schema: index.schema, repo: index.repo, commit: index.commit, files: keep, symbols: index.symbols.filter((s) => by.has(s.path)) }, read });
    const got = new Map(pool.chunks().map((c) => [c.id, c]));
    return list.map((i) => { const c = got.get(ids[i]); return c && c.citation.start_byte === start[i] ? c : fail("drift", "search_cache_differs"); });
  }

  function lexical(q) {
    const scores = new Float64Array(N);
    for (const w of new Set(words(q))) { const t = find(w); if (t < 0) continue; const x = idf(w); for (let p = at[t]; p < at[t + 1]; p++) { const f = count[p]; scores[doc[p]] += x * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * length[doc[p]] / mean)); } }
    const hits = []; scores.forEach((score, i) => { if (score > 0) hits.push({ i, score }); });
    return best(hits);
  }
  /** Passages that contain a literal as written. The word index only narrows down which files are read. */
  function exact(q) {
    const ls = literals(q);
    if (!ls.length) return [];
    const maybe = new Set(odd);
    for (const l of ls) {
      // The last words of an identifier are its parts. The first one is the whole name, which can be longer in the text.
      const tokens = l.normalize("NFKC").match(/[\p{L}\p{N}_$]+/gu) ?? [], need = [...new Set(tokens.flatMap((x) => { const p = words(x); return p.length > 1 ? p.slice(1) : PARTS.test(x) ? [] : p; }))].map(find);
      if (l.normalize("NFKC") !== l || !need.length) { for (let i = 0; i < N; i++) maybe.add(i); break; }
      if (need.some((t) => t < 0)) continue;
      need.sort((a, b) => df(a) - df(b));
      let hold = new Set(doc.subarray(at[need[0]], at[need[0] + 1]));
      for (const t of need.slice(1)) { const both = new Set(); for (let p = at[t]; p < at[t + 1]; p++) if (hold.has(doc[p])) both.add(doc[p]); hold = both; }
      for (const i of hold) maybe.add(i);
    }
    const list = [...maybe].sort((a, b) => a - b), texts = cut(list).map(searchable);
    return best(list.map((i, n) => ({ i, score: ls.filter((l) => bounded(texts[n], l)).length / ls.length })));
  }

  const chosen = new Set([...exact(query).slice(0, depth), ...lexical(query).slice(0, depth)].map((x) => x.i));
  // One passage stays, so that "nothing matches" is not mistaken for "there is no code".
  if (!chosen.size && N) chosen.add(0);
  const chunks = cut([...chosen].sort((a, b) => a - b));
  return {
    revision: index.commit, chunks: () => chunks,
    ranker(docs) {
      const bags = docs.map((d) => { const m = new Map(); let n = 0; for (const w of words(searchable(d))) { m.set(w, (m.get(w) ?? 0) + 1); n++; } return { m, n }; });
      return {
        lexical(q) { const qs = [...new Set(words(q))]; return docs.map((d, i) => ({ i, score: qs.reduce((s, w) => { const f = bags[i].m.get(w) ?? 0; return f ? s + idf(w) * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * bags[i].n / mean)) : s; }, 0) })).filter((x) => x.score > 0).sort((a, b) => b.score - a.score || compare(docs[a.i].id, docs[b.i].id)); },
        coverage(q, i, absent = 1) { const qs = [...new Set(words(q))], all = qs.reduce((s, w) => s + idf(w) * (find(w) < 0 ? absent : 1), 0); return all ? qs.reduce((s, w) => s + (bags[i].m.has(w) ? idf(w) : 0), 0) / all : 0; },
      };
    },
  };
}

/** Whether the stored index can serve these settings. Other arms need every passage. */
export const cacheServes = (config = {}) => (config.arms ?? ARMS).every((a) => ARMS.includes(a));
