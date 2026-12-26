// Overlap checks between evaluation splits, and between evaluation answers and
// any corpus used for retrieval or training. A finding always blocks; nothing
// is repaired. Input that cannot be checked is itself a finding.
//
// Not detectable: paraphrase, translation, edits spread through short text, or
// leakage through data that is not given to the scan. A clean scan is not
// proof of independence.
import { canonicalJson, compare, digest, seal, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { withoutNotes } from "./notes.mjs";

/** Fixed settings. A gate accepts only a scan that used exactly these. */
export const PARAMETERS = Object.freeze({ near_duplicate: 0.6, containment: 0.8, shingle: 5, min_contained_shingles: 8, min_prompt_shingles: 4, code_window: 14, code_overlap: 0.8, min_answer_chars: 16, protected_split: "heldout", tasks_in_corpus_block: true });
const P = PARAMETERS;
export const SCAN_SCHEMA = "dsi.contamination-scan/4";
export const CODES = Object.freeze(["canary_in_case", "exact_duplicate", "normalized_duplicate", "renamed_duplicate", "near_duplicate", "shared_prompt", "shared_family", "shared_root_cause", "shared_lineage", "temporal_order", "answer_in_corpus", "canary_in_corpus", "task_in_corpus", "input_invalid", "families_not_independent"]);

// Letters of other scripts that look like Latin ones.
const LOOKALIKE = new Map(Object.entries({ а: "a", е: "e", о: "o", р: "p", с: "c", у: "y", х: "x", і: "i", ј: "j", ѕ: "s", ԁ: "d", һ: "h", ӏ: "l", в: "b", к: "k", м: "m", н: "h", т: "t", α: "a", ο: "o", ε: "e", ι: "i", κ: "k", ν: "v", ρ: "p", τ: "t", υ: "u", χ: "x" }));
const fold = (s) => s.replace(/\p{Cf}/gu, "").normalize("NFKC").toLowerCase().replace(/[\u0370-\u03ff\u0400-\u052f]/g, (c) => LOOKALIKE.get(c) ?? c);
export const normalise = (s) => fold(s).replace(/[^\p{L}\p{N}]+/gu, " ").trim();

const KEYWORDS = new Set("as async await break case catch class const continue default delete do else export extends false finally for from function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while yield".split(" "));
/** Code tokens without comments and semicolons: kind-tagged so names can be renumbered later. */
function tokens(code) {
  const t = code.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, " ").match(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\d[\w.]*|[\p{L}_$][\p{L}\p{N}_$]*|[^\s\p{L}\p{N}_]/gu) ?? [];
  return t.filter((x) => x !== ";").map((x) => (/^["'`]/.test(x) ? "S" : /^\d/.test(x) ? "N" : /^[\p{L}_$]/u.test(x) && !KEYWORDS.has(x) ? `:${x}` : x));
}
function renumber(ts) {
  const names = new Map();
  return ts.map((t) => { if (!t.startsWith(":") || t === ":") return t; if (!names.has(t)) names.set(t, `v${names.size}`); return names.get(t); }).join(" ");
}
/** Names, strings and numbers replaced by position: a renamed copy has the same skeleton. */
export const skeleton = (code) => renumber(tokens(code));
/** The skeleton of every window of tokens, so a renamed copy is found inside a longer text too. */
export function codeWindows(code) {
  const t = tokens(code), out = new Set();
  for (let i = 0; i + P.code_window <= t.length; i++) out.add(renumber(t.slice(i, i + P.code_window)));
  return out;
}
export function shingles(text) {
  const w = normalise(text).split(" "), out = new Set();
  for (let i = 0; i + P.shingle <= w.length; i++) out.add(w.slice(i, i + P.shingle).join(" "));
  return out;
}
const common = (a, b) => { const [s, l] = a.size <= b.size ? [a, b] : [b, a]; let k = 0; for (const x of s) if (l.has(x)) k++; return k; };
export const jaccard = (a, b) => { if (!a.size || !b.size) return 0; const k = common(a, b); return k / (a.size + b.size - k); };
/** Share of `part` found in `whole`. */
const within = (part, whole) => (part.size ? common(part, whole) / part.size : 0);

/** The comparable view of a case. */
export function caseRecord(slot, task) {
  const files = task.input?.files, code = files ? Object.keys(files).sort(compare).map((k) => files[k]) : [];
  const prompt = withoutNotes(task.prompt);
  return { id: slot.id, split: slot.split, family: slot.family, root_cause: slot.root_cause, lineage: slot.lineage, as_of: slot.as_of, prompt, text: `${prompt}\n${files ? code.join("\n") : canonicalJson(task.input)}`, code };
}
/** The precomputed features used for every comparison. */
export function features(c) {
  const code = c.code ?? [];
  return { exact: digest(c.text), norm: normalise(c.text), sh: shingles(c.text), promptNorm: normalise(c.prompt ?? ""), promptSh: shingles(c.prompt ?? ""), skeletons: new Set(code.map(skeleton).filter(Boolean)), windows: new Set(code.flatMap((x) => [...codeWindows(x)])), labels: [c.family, c.root_cause, c.lineage].map(normalise) };
}
/** Why two cases must not sit in different splits, as [code, detail]. */
export function resemblance(a, b) {
  const out = [], put = (code, detail = null) => out.push([code, detail]);
  const j = jaccard(a.sh, b.sh), small = Math.min(a.sh.size, b.sh.size), inside = small >= P.min_contained_shingles ? common(a.sh, b.sh) / small : 0;
  const win = Math.min(a.windows.size, b.windows.size), code = win ? common(a.windows, b.windows) / win : 0;
  if (a.exact === b.exact) put("exact_duplicate");
  else if (a.norm === b.norm) put("normalized_duplicate");
  else if (common(a.skeletons, b.skeletons) || code >= P.code_overlap) put("renamed_duplicate");
  else if (j >= P.near_duplicate || inside >= P.containment) put("near_duplicate", Number(Math.max(j, inside).toFixed(3)));
  else if (a.promptNorm && (a.promptNorm === b.promptNorm || jaccard(a.promptSh, b.promptSh) >= P.near_duplicate)) put("shared_prompt");
  ["shared_family", "shared_root_cause", "shared_lineage"].forEach((c, i) => { if (a.labels[i] === b.labels[i]) put(c); });
  return out;
}

/** JSON values in a text: the whole text, each line, and each balanced {…} or […] part. */
function jsonValues(text) {
  const out = [], parse = (s) => { try { const v = JSON.parse(s); if (v && typeof v === "object") { out.push(v); return true; } } catch { /* not JSON */ } return false; };
  if (parse(text)) return out;
  for (let i = 0; i < text.length; i++) {
    if (text[i] !== "{" && text[i] !== "[") continue;
    let depth = 0, str = false;
    for (let k = i; k < text.length; k++) {
      const c = text[k];
      if (str) { if (c === "\\") k++; else if (c === '"') str = false; continue; }
      if (c === '"') str = true; else if (c === "{" || c === "[") depth++; else if ((c === "}" || c === "]") && --depth === 0) { if (parse(text.slice(i, k + 1))) i = k; break; }
    }
  }
  return out;
}
/** A canary is one long token. Blank or short text cannot be searched for. */
const isCanary = (c) => typeof c === "string" && /^[A-Za-z0-9_-]{16,}$/.test(c) && bare(c).length >= 16;
/** Letters and digits only, so that a line break or another dash does not hide a canary. */
const bare = (s) => fold(s.replace(/%2d/gi, "-")).replace(/[^a-z0-9]/g, "");
/** Everything readable in a corpus document: its text, unescaped text, and the strings and values inside JSON. */
function corpusView(text) {
  const strings = [text], values = new Set(), depthLimit = 200;
  const walk = (v, depth) => {
    if (depth > depthLimit) return;
    if (typeof v === "string") { strings.push(v); return; }
    // A value without a canonical form (1e400, or nested too deeply) equals no answer. Its parts still count.
    if (v && typeof v === "object") { try { values.add(digest(v)); } catch { /* no canonical form */ } for (const x of Object.values(v)) walk(x, depth + 1); }
  };
  for (const v of jsonValues(text)) walk(v, 0);
  // Quoted strings in prose or logs, and escaped text without its quotes.
  for (const m of text.match(/"(?:\\.|[^"\\])*"/g) ?? []) if (m.length > 40 && m.includes("\\")) try { strings.push(JSON.parse(m)); } catch { /* not a JSON string */ }
  if (/\\[nrt"]/.test(text)) strings.push(text.replace(/\\r|\\n|\\t/g, " ").replace(/\\"/g, '"'));
  return { sh: new Set(strings.flatMap((s) => [...shingles(s)])), raw: bare(strings.join("\n")), norm: ` ${strings.map(normalise).join(" | ")} `, code: new Set(strings.flatMap((s) => [...codeWindows(s)])), skeletons: new Set(strings.map(skeleton)), flat: strings.map((s) => tokens(s).join(" ")).join(" | "), values };
}
function answerIn(a, v) {
  if (a.type === "repair") return Object.values(a.reference).some((t) => { const w = codeWindows(t), s = skeleton(t); return v.flat.includes(tokens(t).join(" ")) || v.skeletons.has(s) || (w.size && within(w, v.code) >= P.code_overlap); });
  if (v.values.has(digest(a.expected))) return true;
  return [canonicalJson(a.expected), JSON.stringify(a.expected)].map(normalise).some((n) => n.length >= P.min_answer_chars && v.norm.includes(n));
}
/** NaN, undefined or a date has no canonical form, so it cannot be searched for. */
const isCanonical = (v) => { try { canonicalJson(v); return true; } catch { return false; } };
/** Answers too short to search for as text. They are found only through their canary, as a JSON value or with their task. */
const searchable = (a) => a.type === "repair" || normalise(canonicalJson(a.expected)).length >= P.min_answer_chars;

export function scan({ cases, answers = [], corpora = [], scanned_by = null }) {
  const findings = [], add = (code, a, b, detail = null) => findings.push({ code, a, b, detail });
  const okText = (v) => typeof v === "string" && v.trim().length > 0, good = [], list = (v, what) => { if (Array.isArray(v)) return v; add("input_invalid", null, null, what); return []; };
  if (!Array.isArray(cases) || !cases.length) add("input_invalid", null, null, "no cases");
  for (const c of Array.isArray(cases) ? cases : []) {
    const missing = ["id", "split", "family", "root_cause", "lineage", "text"].filter((k) => !okText(c?.[k]));
    if (utcMs(c?.as_of) === null) missing.push("as_of");
    if (c?.code !== undefined && !(Array.isArray(c.code) && c.code.every((x) => typeof x === "string"))) missing.push("code");
    if (c?.prompt !== undefined && typeof c.prompt !== "string") missing.push("prompt");
    if (missing.length) add("input_invalid", okText(c?.id) ? c.id : null, null, missing.join(",")); else good.push({ ...c, f: features(c) });
  }
  if (new Set(good.map((c) => c.id)).size !== good.length) add("input_invalid", null, null, "duplicate case ids");
  for (let i = 0; i < good.length; i++) for (let j = i + 1; j < good.length; j++) {
    const a = good[i], b = good[j];
    if (a.split === b.split) {
      // Two protected families that share a text, a cause or a lineage are one family. Counting them as two would fake the sample size.
      if (a.split === P.protected_split && a.family !== b.family) { const same = resemblance(a.f, b.f).map((x) => x[0]); if (same.length) add("families_not_independent", a.id, b.id, same.join(",")); }
      continue;
    }
    for (const [code, detail] of resemblance(a.f, b.f)) add(code, a.id, b.id, detail);
    // Protected cases must postdate everything a system could have been built on.
    const [h, d] = a.split === P.protected_split ? [a, b] : b.split === P.protected_split ? [b, a] : [null, null];
    if (h && utcMs(h.as_of) <= utcMs(d.as_of)) add("temporal_order", h.id, d.id, `${h.as_of} <= ${d.as_of}`);
  }
  const goodAnswers = [], ids = new Set(good.map((c) => c.id));
  for (const a of list(answers, "answers")) {
    const ok = okText(a?.id) && ids.has(a.id) && ((a.type === "repair" && a.reference && Object.values(a.reference).length > 0 && Object.values(a.reference).every((t) => typeof t === "string")) || (a.type === "json" && a.expected && typeof a.expected === "object" && isCanonical(a.expected)));
    if (ok) goodAnswers.push(a); else add("input_invalid", okText(a?.id) ? a.id : null, null, "answer");
  }
  // A private canary in any other case shows that the case was made from it.
  const plain = good.map((c) => [c.id, bare(c.text)]); for (const a of goodAnswers) if (isCanary(a.canary)) for (const [id, text] of plain) if (id !== a.id && text.includes(bare(a.canary))) add("canary_in_case", a.id, id);
  const docs = list(corpora, "corpora");
  for (const c of docs) {
    if (!okText(c?.id) || !okText(c.text)) { add("input_invalid", okText(c?.id) ? c.id : null, null, "corpus"); continue; }
    const v = corpusView(c.text);
    for (const a of goodAnswers) {
      if (isCanary(a.canary) && v.raw.includes(bare(a.canary))) add("canary_in_corpus", a.id, c.id);
      if (answerIn(a, v)) add("answer_in_corpus", a.id, c.id);
    }
    for (const k of good) if (v.norm.includes(k.f.norm) || (k.f.promptNorm.length >= 40 && v.norm.includes(k.f.promptNorm)) || [[k.f.sh, P.min_contained_shingles], [k.f.promptSh, P.min_prompt_shingles]].some(([s, min]) => s.size >= min && within(s, v.sh) >= P.containment)) add("task_in_corpus", k.id, c.id);
  }
  const key = (f) => `${f.code}|${f.a}|${f.b}`;
  findings.sort((x, y) => compare(key(x), key(y)));
  const ofSplit = (s) => good.filter((c) => c.split === s);
  return seal({
    schema: SCAN_SCHEMA, clean: findings.length === 0, findings, scanned_by,
    checked: {
      case_count: good.length, protected_ids: ofSplit(P.protected_split).map((c) => c.id).sort(compare), protected_digest: setDigest(ofSplit(P.protected_split)), development_digest: setDigest(ofSplit("development")),
      protected_families: new Set(ofSplit(P.protected_split).map((c) => c.family)).size, protected_partition: partitionDigest(ofSplit(P.protected_split)), development_texts: ofSplit("development").map((c) => [c.id, digest(c.text)]).sort((a, b) => compare(a[0], b[0])), answer_ids: [...new Set(goodAnswers.map((a) => a.id))].sort(compare),
      corpora: docs.map((c) => [String(c?.id), digest(String(c?.text))]).sort((a, b) => compare(a[0], b[0])), corpus_count: docs.length, answer_count: new Set(goodAnswers.map((a) => a.id)).size, without_canary: withoutCanary(ofSplit(P.protected_split), goodAnswers), answers_not_searchable_as_text: goodAnswers.filter((a) => !searchable(a)).length,
    },
    parameters: { ...PARAMETERS },
  });
}
/** True when the scan looked for the answer of every one of these cases. A count alone could hide which were left out. */
export const answersCovered = (scan, ids) => Array.isArray(scan?.checked?.answer_ids) && ids.every((id) => scan.checked.answer_ids.includes(id));
/** Which cases belong together, without the names of the families. records: [{ id, family }] */
export const partitionDigest = (records) => { const m = new Map(); for (const r of records) m.set(r.family, [...(m.get(r.family) ?? []), r.id]); return digest([...m.values()].map((ids) => ids.sort(compare)).sort((a, b) => compare(a[0], b[0]))); };
/** A paraphrase shares no text with its case. Only a canary that was copied along gives it away, so every private case needs its own, in its text and with its answer. */
const withoutCanary = (cases, answers) => { const uses = new Map(), of = new Map(answers.map((a) => [a.id, a.canary])); for (const a of answers) if (isCanary(a.canary)) uses.set(bare(a.canary), (uses.get(bare(a.canary)) ?? 0) + 1); return cases.filter(({ id, text }) => { const c = of.get(id); return !isCanary(c) || uses.get(bare(c)) > 1 || !bare(text).includes(bare(c)); }).map((c) => c.id).sort(compare); };
/** Identifies a set of case records by content. */
export const setDigest = (records) => digest(records.map((c) => [c.id, digest(c.text)]).sort((a, b) => compare(a[0], b[0])));
