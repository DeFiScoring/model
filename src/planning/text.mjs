// Reads issue and document text. The text is data written by anyone: these functions look for fixed forms and never act on it.
import { sanitize } from "../connectors/github/sanitize.mjs";

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const PATH = /^(?!.*(?:^|\/)\.{1,2}(?:\/|$))[\w@.-][\w@.+-]*(?:\/[\w@.+-]+)*\/?$/;
/** A repository path as a person writes it: with a slash, or a file name with a known extension. */
export const isPath = (s) => s.length <= 300 && PATH.test(s) && (s.includes("/") || /\.(?:mjs|cjs|js|ts|tsx|jsx|sql|md|json|jsonc|ya?ml|toml)$/.test(s));
export const isSymbol = (s) => /^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*(?:\(\))?$/.test(s) && (/[a-z][A-Z]|_|\(\)$/.test(s)) && s.length <= 120;

const NONE = /^\W*(?:none|nothing|no dependencies|n\/a)\b/i;
const NOT = /\b(?:not|never|no longer|isn't|unlike|nor)\b[^.\n]{0,24}$/i;
/** `#12` in this repository. `owner/other#12` and a link such as `[website #12](...)` belong to another one. */
function numbers(repo, s, at) {
  const own = esc(repo), out = [];
  for (const m of s.matchAll(new RegExp(`https://github\\.com/${own}/(?:issues|pull)/(\\d{1,9})\\b|${own}#(\\d{1,9})\\b|(?<![\\w/&-])#(\\d{1,9})\\b`, "gi"))) {
    if (m[3] && /\[[^\]\n]*[a-z][^\]\n]*$/i.test(s.slice(0, m.index)) && /^[^\]\n]*\]\(/.test(s.slice(m.index))) continue;
    out.push({ number: Number(m[1] ?? m[2] ?? m[3]), start: at + m.index, end: at + m.index + m[0].length });
  }
  return out;
}
const unique = (list, key) => [...new Map(list.map((x) => [key(x), x])).values()];

/** Headings and the text below each, up to the next heading of the same or a higher level. */
export function sections(text) {
  const heads = [...text.matchAll(/^(#{1,6})[ \t]+(.+?)[ \t]*#*$/gm)].map((m) => ({ level: m[1].length, name: m[2].replace(/[*_`]/g, "").trim(), from: m.index, start: m.index + m[0].length }));
  return heads.map((h, i) => ({ ...h, end: heads.slice(i + 1).find((x) => x.level <= h.level)?.from ?? text.length }));
}

/** @returns facts with character offsets into `text`, so that each one can be cited */
export function parseIssue(repo, title, source) {
  // Examples in code blocks and in comments are not statements. Blanks keep the offsets.
  const text = source.replace(/^(`{3,}|~{3,})[^\n]*\n[\s\S]*?^\1[^\n]*$|<!--[\s\S]*?-->/gm, (m) => m.replace(/[^\n]/g, " "));
  const all = sections(text);
  const tag = (re) => re.exec(title)?.[1] ?? null;
  const lines = (re) => [...text.matchAll(re)].map((m) => ({ value: m[1], at: m.index + m[0].length - m[1].length }));

  const dep = lines(/\b(?:depends on|blocked by|dependencies)\b[*_:\s·-]*([^|\n]*)/gi).filter((d) => (numbers(repo, d.value, 0).length || NONE.test(d.value)) && !NOT.test(text.slice(Math.max(0, d.at - 60), d.at).replace(/(?:depends on|blocked by|dependencies)[*_:\s·-]*$/i, "")));
  const depends_on = unique(dep.flatMap((d) => numbers(repo, d.value, d.at)), (x) => x.number);

  const owned = lines(/\b(?:proposed (?:\w+ )?(?:ownership|path)|owns|owned paths?|ownership)\b([^\n]*)/gi);
  const ticks = (s, at) => [...s.matchAll(/`([^`\n]{1,300})`/g)].map((m) => ({ value: m[1].trim(), start: at + m.index + 1, end: at + m.index + 1 + m[1].length }));
  const paths = unique(owned.flatMap((o) => ticks(o.value, o.at)).filter((t) => isPath(t.value)).map(({ value, ...x }) => ({ path: value, ...x })), (x) => x.path);

  const section = all.find((s) => /^acceptance criteria/i.test(s.name));
  const criteria = [];
  if (section) for (const m of text.slice(section.start, section.end).matchAll(/^[ \t]*(?:[-*+]|\d+[.)])[ \t]+(?:\[([ xX])\][ \t]+)?(\S[^\n]*)$/gm)) {
    const start = section.start + m.index + m[0].length - m[2].length;
    criteria.push({ text: m[2].trim(), checked: m[1] === undefined ? null : m[1] !== " ", start, end: start + m[2].length });
  }
  const marks = (re, kind) => [...text.matchAll(re)].filter((m) => !NOT.test(text.slice(Math.max(0, m.index - 60), m.index)))
    .flatMap((m) => numbers(repo, m[0], m.index).slice(0, 1).map((n) => ({ kind, ...n })));
  const cited = [...text.matchAll(/https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/blob\/([0-9a-f]{40})\/([^\s)#?\]]+)/g)]
    .map((m) => ({ repo: m[1], commit: m[2], path: m[3], start: m.index, end: m.index + m[0].length })).filter((c) => isPath(c.path));
  const names = ticks(text, 0);
  return {
    key: tag(/\[([A-Z]{2,10}-\d{1,4})\]/), milestone_tag: tag(/\[(M\d{1,2})\]/), priority: tag(/\[(P\d)\]/),
    dependencies_stated: dep.length > 0, depends_on, owned_paths: paths, criteria,
    objective: (() => { const s = all.find((x) => /objective|problem|summary/i.test(x.name)); return s ? { start: s.start, end: s.end } : null; })(),
    mentions: unique(names.filter((n) => isPath(n.value)).map(({ value, ...x }) => ({ path: value, ...x })), (x) => x.path),
    symbols: unique(names.filter((n) => !isPath(n.value) && isSymbol(n.value)).map(({ value, ...x }) => ({ name: value.replace(/\(\)$/, ""), ...x })), (x) => x.name),
    cited: unique(cited, (c) => `${c.repo}@${c.commit}:${c.path}`),
    relations: unique([
      ...marks(/\bduplicates?(?: of)?:?\s+\S*#\d{1,9}\b/gi, "duplicate_of"), ...marks(/\bsuperseded by:?\s+\S*#\d{1,9}\b/gi, "superseded_by"),
      ...marks(/\bsupersedes:?\s+\S*#\d{1,9}\b/gi, "supersedes"), ...marks(/\b(?:regression (?:of|from)|reopens|broke again after):?\s+\S*#\d{1,9}\b/gi, "regression_of"),
    ], (x) => `${x.kind}${x.number}`),
  };
}

export const clean = (value, max) => sanitize(value ?? "", max);

/** Text from a record, made safe inside Markdown: no mention, link, HTML or issue reference becomes live. */
export const safe = (s) => s.replace(/\s+/g, " ").replace(/[\\`*_[\]<>|]/g, "\\$&").replace(/@(?=\w)/g, "@\u2060").replace(/#(?=\d)/g, "#\u2060").replace(/https?:\/\//gi, (m) => `${m.slice(0, -2)}\u2060//`).trim();

const STOP = new Set("a an and are as at be but by can do does each every for from had has have if in into is it its may more must no not of on one only or our out so such than that the their them then there these they this those to under up use used uses using was we were when where which while who will with without you your should would could".split(" "));
/** Word tokens for comparison. Names are also split at case and underscores, and a plain plural or verb ending is dropped. */
export function words(text) {
  const out = [];
  for (const [w] of text.replace(/https?:\/\/\S+/g, " ").matchAll(/[A-Za-z][A-Za-z0-9_]*|\d+(?:\.\d+)*/g)) for (const p of w.replace(/([a-z0-9])([A-Z])/g, "$1 $2").split(/[ _]+/)) {
    const t = p.toLowerCase();
    if (t.length < 2 && !/\d/.test(t) || STOP.has(t)) continue;
    out.push(t.length > 5 ? t.replace(/(?:ing|ed|es|s)$/, "") : t.length > 3 ? t.replace(/(?<!s)s$/, "") : t);
  }
  return out;
}
