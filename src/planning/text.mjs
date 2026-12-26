// Reads issue and document text. The text is data written by anyone: these functions look for fixed forms and never act on it.
// Each pattern here works on one line or on a bounded window, so that hostile text cannot take more than linear time.
import { links } from "../connectors/github/snapshot.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const blank = (s) => " ".repeat(s.length);
const PATH = /^[\w@.-][\w@.+-]*(?:\/[\w@.+-]+)*\/?$/;
const FILE = /\.(?:mjs|cjs|js|ts|tsx|jsx|sql|md|json|jsonc|ya?ml|toml|html|css)$/;
/** A repository path as a person writes it: with a slash, or a file name with a known extension. */
export const isPath = (s) => s.length <= 300 && PATH.test(s) && !s.split("/").some((x) => x === "." || x === "..") && (s.includes("/") || FILE.test(s));
export const isSymbol = (s) => s.length <= 120 && /^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*(?:\(\))?$/.test(s) && /[a-z][A-Z]|_|\(\)$/.test(s);
/** Whether a named path covers another one. A name without a final slash can be a file or a directory. */
export const covers = (scope, path) => scope === path || path.startsWith(scope.endsWith("/") ? scope : `${scope}/`) || `${path}/` === scope;

const eachLine = (text, f) => { for (let at = 0, n = 0; at <= text.length; n++) { const nl = text.indexOf("\n", at), end = nl < 0 ? text.length : nl; f(text.slice(at, end), at, n); at = end + 1; } };

/** Code blocks and comments become blanks, so offsets stay valid. An open block runs to the end of the text. */
export function mask(text) {
  let out = "", fence = null;
  eachLine(text, (line, at) => {
    const m = /^[ \t>]{0,12}(?:[-*+][ \t]+)?(`{3,}|~{3,})/.exec(line), open = fence !== null;
    if (m && !open && !(m[1][0] === "`" && line.slice(m[0].length).includes("`"))) fence = m[1];
    else if (m && open && m[1][0] === fence[0] && m[1].length >= fence.length && !line.slice(m[0].length).trim()) { out += blank(line) + (at + line.length < text.length ? "\n" : ""); fence = null; return; }
    out += (fence !== null ? blank(line) : line) + (at + line.length < text.length ? "\n" : "");
  });
  for (let a = out.indexOf("<!--"); a >= 0; a = out.indexOf("<!--", a)) { const z = out.indexOf("-->", a), end = z < 0 ? out.length : z + 3; out = out.slice(0, a) + out.slice(a, end).replace(/[^\n]/g, " ") + out.slice(end); a = end; }
  return out;
}
/** Text in code marks becomes blanks too. */
const plainOnly = (text) => text.replace(/`[^`\n]{0,300}`/g, blank);

const REF = (repo) => new RegExp(`(?:(?:issues?|prs?|pull requests?|tasks?)[ \\t]+)?(?:https://github\\.com/${esc(repo)}/(?:issues|pull)/(\\d{1,9})\\b|${esc(repo)}#(\\d{1,9})\\b|(?<![\\w/&-])(?:#|GH-)(\\d{1,9})\\b)`, "gi");
/** `#12` in this repository. `owner/other#12` and a link such as `[website #12](...)` belong to another one. */
function numbers(repo, s, at) {
  const out = [];
  for (const m of s.matchAll(REF(repo))) {
    if (m[3]) {
      const from = Math.max(0, m.index - 200), open = s.lastIndexOf("[", m.index), close = s.indexOf("]", m.index);
      if (open >= from && !s.slice(open, m.index).includes("]") && close >= 0 && s[close + 1] === "(" && /[a-z]/i.test(s.slice(open, m.index))) continue;
    }
    const lead = m[0].search(/#\d|GH-\d|https:|[\w.-]+\/[\w.-]+#/i);
    out.push({ number: Number(m[1] ?? m[2] ?? m[3]), start: at + m.index + Math.max(0, lead), end: at + m.index + m[0].length, from: m.index, to: m.index + m[0].length });
  }
  return out;
}
/** The unbroken list of references at the start of a text. "#4, #5 and #6 (notes)" is one. "#4; see #5" ends at 4. */
function listAt(repo, s, at) {
  const all = numbers(repo, s, at), out = [];
  let pos = 0;
  for (const r of all) {
    const gap = s.slice(pos, r.from);
    if (!(out.length ? /^\s*(?:\([^()]{0,200}\)\s*)?(?:[,/&+]|and|\]\([^)\s]{0,300}\))?[\s[*_]*(?:and\s+)?$/i : /^[\s*_:·[-]*$/).test(gap)) break;
    out.push(r); pos = r.to;
  }
  return out.map(({ number, start, end }) => ({ number, start, end }));
}
const unique = (list, key) => [...new Map(list.map((x) => [key(x), x])).values()];

/** Sentences and table cells, with offsets. Code marks must be blank already. */
function clauses(text) {
  const out = [];
  eachLine(text, (line, at) => { let from = 0; for (const m of line.matchAll(/[.;!?](?=\s|$)|\|/g)) { out.push({ text: line.slice(from, m.index), at: at + from }); from = m.index + 1; } out.push({ text: line.slice(from), at: at + from }); });
  return out;
}
const NEGATED = /(?:\b(?:not|never|nor|no longer|cannot|without)|n['’]t)(?:[ \t]+[\w-]{1,30}){0,3}[ \t]*$/i;
/** Whether the words before a statement deny it, or say it about something else. */
const about = (before) => { const s = before.slice(-200); return NEGATED.test(s) ? "denied" : /#\d|\bGH-\d|\b(?:issue|task|pr) \d/i.test(s) ? "other" : "this"; };

/** Headings and the text below each, up to the next heading of the same or a higher level. */
export function sections(text) {
  const heads = [];
  eachLine(text, (line, at) => {
    const m = /^(#{1,6})[ \t]+(?=\S)/.exec(line); if (!m) return;
    let name = line.slice(m[0].length).trimEnd(), end = name.length; while (end && name[end - 1] === "#") end--;
    name = (end === name.length || !end || /\s/.test(name[end - 1]) ? name.slice(0, end) : name).replace(/[*_`]/g, "").trim();
    heads.push({ level: m[1].length, name, from: at, start: at + line.length });
  });
  // Each heading ends the open ones of the same or a deeper level.
  const open = [];
  for (const h of heads) { while (open.length && open.at(-1).level >= h.level) open.pop().end = h.from; open.push(h); }
  for (const h of open) h.end = text.length;
  return heads;
}

const ITEM = /^[ \t]*(?:[-*+]|\d{1,6}[.)])[ \t]+(?:\[([ xX])\][ \t]+)?(?=\S)/;
/** List items directly below an offset, after blank lines. Other text ends the list. */
function itemsBelow(text, from, to = text.length) {
  const out = []; let live = true;
  eachLine(text.slice(from, to), (line, at) => { if (!live || !line.trim()) return; const m = ITEM.exec(line); if (m) out.push({ checked: m[1] === undefined ? null : m[1] !== " ", text: line.slice(m[0].length).trimEnd(), start: from + at + m[0].length }); else if (!/^[ \t]{2,}/.test(line)) live = false; });
  return out;
}
const NONE = /^[\s*_:·-]*(?:none|nothing|n\/a|no (?:[a-z]{1,12} )?(?:issues?|dependenc(?:y|ies)|tasks?|work))\b/i;
const lineEnd = (text, at) => { const n = text.indexOf("\n", at); return n < 0 ? text.length : n; };

/** Statements about dependencies. `unclear` means that there is one which these rules cannot read. */
function dependencies(repo, bare, heads) {
  const found = []; let stated = false, unclear = false;
  const list = (items) => { for (const i of items) { const n = numbers(repo, i.text, i.start); if (NONE.test(i.text)) stated = true; else if (!n.length || NEGATED.test(i.text.slice(0, n[0].from))) unclear = true; else { stated = true; found.push(...n.map(({ number, start, end }) => ({ number, start, end }))); } } };
  const read = (text, at, below) => {
    const l = listAt(repo, text, at);
    if (l.length) { found.push(...l); stated = true; } else if (NONE.test(text)) stated = true;
    else if (!text.replace(/[*_:·\s-]/g, "") && below.length) list(below); else unclear = true;
  };
  for (const c of clauses(bare)) for (const m of c.text.matchAll(/\b(?:depends on|blocked by)\b|^[\s>*_-]{0,20}dependencies\b(?=[*_ \t]{0,6}[:·])/gi)) {
    const who = about(c.text.slice(0, m.index)); if (who === "other") continue;
    if (who === "denied") { unclear = true; continue; }
    const end = c.at + c.text.length;
    read(c.text.slice(m.index + m[0].length), c.at + m.index + m[0].length, end === lineEnd(bare, c.at) ? itemsBelow(bare, end) : []);
  }
  for (const h of heads.filter((x) => /^(?:dependencies|depends on|blocked by)\s*:?$/i.test(x.name))) {
    const items = itemsBelow(bare, h.start, h.end), rest = bare.slice(h.start, h.end), lead = rest.length - rest.trimStart().length;
    if (items.length) list(items); else if (rest.trim() && !/\b(?:depends on|blocked by)\b/i.test(rest)) read(rest.slice(lead, lead + 2000), h.start + lead, []); else if (!rest.trim()) unclear = true;
  }
  return { depends_on: unique(found, (x) => x.number), stated, unclear: unclear };
}

const ticks = (s, at) => [...s.matchAll(/`([^`\n]{1,300})`/g)].map((m) => ({ value: m[1].trim(), start: at + m.index + 1, end: at + m.index + 1 + m[1].length }));
/** Paths that the issue says it owns. `unclear` means that a name could not be read, so the list can be too short. */
function ownership(text, bare, heads) {
  const found = []; let unclear = false;
  const take = (s, at) => { const t = ticks(s, at); for (const x of t) if (isPath(x.value)) found.push({ path: x.value, start: x.start, end: x.end }); else if (!isSymbol(x.value) || /[/*]/.test(x.value)) unclear = true; return t.at(-1)?.start ?? -1; };
  // The first statement of a sentence reads all names after it. A later one only needs to know whether a name follows it.
  for (const c of clauses(bare)) { let last = null; for (const m of c.text.matchAll(/\b(?:proposed (?:\w{1,30} )?(?:ownership|path)|owns|owned paths?|ownership)\b/gi)) {
    const who = about(c.text.slice(0, m.index)); if (who !== "this") continue;
    const from = c.at + m.index + m[0].length, end = c.at + c.text.length;
    last ??= take(text.slice(from, end), from); if (last >= from) continue;
    const items = end === lineEnd(bare, c.at) && /^[*_:·\s-]*$/.test(bare.slice(from, end)) ? itemsBelow(text, end) : [];
    for (const i of items) if (take(i.text, i.start) < 0) unclear = true;
    if (!items.length && /^proposed|^owned/i.test(m[0])) unclear = true;
  } }
  for (const h of heads.filter((x) => /^(?:proposed )?(?:ownership|owned paths?)\s*:?$/i.test(x.name))) if (take(text.slice(h.start, h.end), h.start) < 0) unclear = true;
  return { owned_paths: unique(found, (x) => x.path), unclear };
}

// These words are also said about parts of the code. They count only when the sentence is about the issue itself.
// The words are looked for first, because looking back from every character takes quadratic time.
const OWN = (words) => new RegExp(`\\b(?=${words})(?<=^\\W*(?:status\\W{1,6})?(?:(?:(?:this|the) (?:issue|task|ticket|request|proposal) |this |it )?(?:is|was|has been) (?:(?:now|already|fully) )?|this (?:work|issue|task|ticket) (?:has )?|now |(?:closed|closing|dropped|abandoned),? (?:as )?)?)${words}\\b`, "gi");
const RELATIONS = [["duplicate_of", /\b(?:duplicates?|dupe?s?)(?: of)?\b/gi], ["duplicate_of", OWN("same as\\b(?!.{0,60}\\b(?:but|except)\\b)")],
  ["superseded_by", /\b(?:(?:superseded|obsoleted)(?: in part| partly)? by|superseded in favou?r of|(?:made|rendered) obsolete by)\b/gi], ["superseded_by", OWN("(?:(?:replaced|succeeded) by|(?:superseded|obsolete)[,;:]? (?:see|use)|superseded(?=:)|in favou?r of|(?:moved|continued) (?:to|in)|(?:folded|merged|consolidated) into|no longer needed because of)")], ["superseded_by", OWN("(?:(?:please )?(?:use|see)|tracked in)(?=[^\\n]{1,300}\\binstead\\b)")], ["supersedes", /\bsupersedes\b/gi], ["regression_of", /\b(?:regression (?:of|from)|reopens|broke again after)\b/gi]];

/** A condition, a guess, a question or a quote does not say what is so. */
const LINK = "(?:[ \\t,]+(?:this|it|that|the|a|an|issue|task|ticket|is|was|be|been|being|has|have|now|also|just|already|still|same|all))*[ \\t]*$";
const UNSURE = new RegExp(`\\b(?:if|unless|whether|when|once|until|(?<!\\b(?:in|since|last|early|late) )may|might|could|should|would|can|perhaps|maybe|possibly)\\b${LINK}`, "i");
const asserted = (text, c) => text[c.at + c.text.length] !== "?" && !/^[ \t]{0,12}>/.test(text.slice(text.lastIndexOf("\n", c.at - 1) + 1, c.at + 20));
/** Something else that the sentence is about: another document, or a part of the code. */
const OTHER = /\b[A-Z]{2,10}-\d{1,6}(?:[ \t]+(?:is|was|has been|now|already))*[ \t]*$|~~\s*$/;
const stated = (before) => { const s = before.slice(-200); return about(s) === "this" && !UNSURE.test(s) && !OTHER.test(s); };
function relationsOf(repo, bare) {
  const out = [];
  for (const c of clauses(bare)) {
    const found = [];
    for (const [kind, re] of RELATIONS) for (const m of c.text.matchAll(re)) {
      if (!stated(c.text.slice(0, m.index))) continue;
      const from = m.index + m[0].length; const rest = c.text.slice(from), all = listAt(repo, rest, c.at + from).slice(0, 1);
      // A part of the work can move. Only a sentence that ends there moves all of it.
      const after = all.length ? rest.slice(all[0].end - c.at - from).replace(/^\]?\([^)\s]*\)/, "") : "";
      if (/^(?:moved|continued|folded|merged|consolidated)/i.test(m[0]) && !/^[\s*_)\]]*$/.test(after)) continue;
      // "Use #2 instead" is about the whole issue. "Use #2 instead of the parser" is not.
      if (/^(?:(?:please )?(?:use|see)|tracked in)$/i.test(m[0]) && !/^[\s*_)\]]*instead[\s*_)\]]*$/i.test(after)) continue;
      for (const n of all) found.push({ kind, ...n });
    }
    // "#2 supersedes this issue" says it the other way round.
    for (const m of c.text.matchAll(/\b(?:supersedes|replaces|obsoletes) this(?: (?:issue|task|ticket|request|proposal))?\s*(?=$|[,:(])/gi)) {
      const lead = c.text.slice(0, m.index), all = numbers(repo, lead.slice(-400), c.at + Math.max(0, lead.length - 400)), n = all.at(-1);
      if (new Set(all.map((x) => x.number)).size === 1 && /^[\s*_)\]]*$/.test(lead.slice(-400).slice(n.to)) && !UNSURE.test(lead.slice(-200))) found.push({ kind: "superseded_by", number: n.number, start: n.start, end: n.end });
    }
    if (found.length && asserted(bare, c)) out.push(...found);
  }
  return out;
}

/** @returns facts with character offsets into `source`, so that each one can be cited */
export function parseIssue(repo, title, source) {
  const text = mask(source), bare = plainOnly(text), all = sections(text), tag = (re) => re.exec(title)?.[1] ?? null;
  const dep = dependencies(repo, bare, all), own = ownership(text, bare, all);
  const criteria = unique(all.filter((s) => /^acceptance criteria/i.test(s.name)).flatMap((s) => {
    const out = [];
    eachLine(text.slice(s.start, s.end), (line, at) => { const m = ITEM.exec(line); if (m) { const start = s.start + at + m[0].length, value = line.slice(m[0].length).trimEnd(); out.push({ text: value, checked: m[1] === undefined ? null : m[1] !== " ", start, end: start + value.length }); } });
    return out;
  }), (c) => c.start).sort((a, b) => a.start - b.start);
  const relations = relationsOf(repo, bare);
  const names = ticks(text, 0), objective = all.find((x) => /objective|problem|summary/i.test(x.name));
  const cited = [...text.matchAll(/https:\/\/github\.com\/([\w.-]{1,100}\/[\w.-]{1,100})\/blob\/([0-9a-f]{40})\/([^\s)#?\]`"'<>]{1,500})/g)].map((m) => { const path = m[3].replace(/[.,;:!*_]{1,10}$/, ""); return { repo: m[1], commit: m[2], path, start: m.index, end: m.index + m[0].length - (m[3].length - path.length) }; }).filter((c) => isPath(c.path) || PATH.test(c.path));
  return {
    key: tag(/\[([A-Z]{2,10}-\d{1,4})\]/), milestone_tag: tag(/\[(M\d{1,2})\]/), priority: tag(/\[(P\d)\]/),
    dependencies_stated: dep.stated, dependencies_unclear: dep.unclear, depends_on: dep.depends_on, owned_paths: own.owned_paths, ownership_unclear: own.unclear, criteria,
    criteria_unclear: !criteria.length && /^[\s>*_#-]{0,12}(?:acceptance (?:criteria|checks?|tests?)|definition of done)\b|^[ \t]{0,12}[-*+][ \t]+\[[ xX]\]/im.test(text),
    objective: objective ? { start: objective.start, end: objective.end } : null,
    mentions: unique(names.filter((n) => isPath(n.value)).map(({ value, ...x }) => ({ path: value, ...x })), (x) => x.path),
    symbols: unique(names.filter((n) => !isPath(n.value) && isSymbol(n.value)).map(({ value, ...x }) => ({ name: value.replace(/\(\)$/, ""), ...x })), (x) => x.name),
    cited: unique(cited, (c) => `${c.repo}@${c.commit}:${c.path}`),
    relations: unique(relations, (x) => `${x.kind}${x.number}`),
  };
}

/** Links of a pull request. A denied keyword still names the issue, but it no longer says that it closes it. */
export function statedLinks(repo, title, body) {
  let text = plainOnly(mask(`${title}\n${body}`)); const denied = new Set();
  for (const c of clauses(text)) for (const m of c.text.matchAll(/\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b/gi)) if (NEGATED.test(c.text.slice(Math.max(0, m.index - 200), m.index))) {
    for (const n of listAt(repo, c.text.slice(m.index + m[0].length), 0)) denied.add(n.number);
    const at = c.at + m.index; text = text.slice(0, at) + blank(m[0]) + text.slice(at + m[0].length);
  }
  const l = links(repo, text), refs = new Set([...l.refs, ...[...denied].filter((n) => !l.closes.includes(n))]);
  return { closes: l.closes, refs: [...refs].sort((a, b) => a - b) };
}

export const clean = (value, max) => sanitize(value ?? "", max);

/** Text from a record, made safe inside Markdown: no mention, link, HTML, entity or issue reference becomes live. */
export const safe = (s) => s.replace(/\s+/g, " ").trim().replace(/&/g, "&amp;").replace(/[\\`*_[\]<>|~]/g, "\\$&").replace(/@(?=\w)/g, "@\u2060").replace(/#(?=\d)/g, "#\u2060").replace(/\bGH-(?=\d)/gi, "$&\u2060").replace(/\bwww\./gi, "www\u2060.").replace(/:\/\//g, ":\u2060//");
/** A name from a repository in code marks. It cannot end them early. */
export const code = (s) => `\`${String(s).replace(/[`\s]+/g, " ").trim() || "?"}\``;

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
