// Reads what a question asks for (#13). Fixed patterns only: a question that matches none goes to retrieval.
//
// The result names a workflow and the things in the question that the repository index knows. It never guesses a
// target: a name that is not in the index is reported, and a name with several definitions keeps all of them.
import { compare } from "../lib/canonical.mjs";

export const WORKFLOWS = Object.freeze(["definition", "callers", "dependencies", "impact", "tests", "route", "table", "history", "values"]);

/** Questions that no repository or research passage can settle. Asking how the code computes a score is not one of them. */
const UNSUPPORTED = [
  ["live_state", /\b(?:is|are|was|were|has|have)\b[^?,;]*\b(?:live|deployed|in production|launched|shipped|down|up and running)\b(?=\s*(?:[?.!]|$|(?:now|today|yet|currently|already|on|in|to|at|for)\b))|\b(?:which|what)\b[^?]*\b(?:deployed|running|live)\b[^?]*\b(?:production|now|today|currently)\b|\bcurrently (?:running|serving|deployed)\b/i],
  ["score_or_grade", /\b(?:what|which|give|tell|show)\b[^?]*\b(?:risk )?(?:score|grade|rating)\b (?:of|for|does)\b(?![^?]*\b(?:computed?|calculated?|defined|function|table|route|column|code)\b)|\b(?:rate|grade|score) (?:this|the|my|aave|compound|uniswap|lido|maker\w*)\b/i],
  ["safety_or_advice", /\b(?:is|are) [^?]*\b(?:safe|secure|risk-free|trustworthy)\b(?: to (?:use|deposit|invest|hold))?\s*\?*$|\bshould (?:i|we|users?) (?:buy|sell|invest|deposit|borrow|withdraw|hold)\b/i],
  ["prediction", /\b(?:will|going to)\b[^?]*\b(?:price|depeg|collapse|crash|default|be (?:hacked|exploited|liquidated))\b|\b(?:how likely|probability|odds|chance)\b/i],
];
export function unsupportedReason(question) {
  for (const [reason, re] of UNSUPPORTED) if (re.test(question)) return reason;
  return null;
}

const VERB = "(?:calls?|uses?|imports?|invokes?|references?|depends? on|relies on)";
/** In this order. The first match decides. */
const SHAPES = [
  ["values", /\b(?:contradict\w*|disagree\w*|inconsisten\w*|conflict\w*|mismatch\w*|differ\w* between|same (?:value|limit)|agree\w*)\b/i],
  ["tests", /\b(?:which|what|are there|any|list|show)\b[^?]*\btests?\b|\b(?:is|are)\b[^?]*\b(?:tested|covered by)\b|\bhow is\b[^?]*\btested\b/i],
  ["history", /\b(?:when|why)\b[^?]*\b(?:chang\w*|introduc\w*|add\w*|remov\w*|decid\w*|renam\w*)\b|\bhistory\b|\b(?:which|what) commits?\b|\bused to\b|\bevolv\w*\b/i],
  ["impact", /\bimpact\b|\b(?:what|which)\b[^?]*\b(?:break|affected|affects?)\b|\bblast radius\b/i],
  ["callers", new RegExp(`\\b(?:who|what|which)\\b(?!\\s+(?:does|do|did)\\b)[^?]*?\\b${VERB}\\b`, "i")],
  ["dependencies", new RegExp(`\\b(?:what|which)\\b[^?]*\\b(?:does|do)\\b[^?]*\\b${VERB}\\b|\\bdependenc(?:y|ies) of\\b`, "i")],
  ["definition", /\bwhere (?:is|are)\b|\b(?:find|locate)\b|\bwhich (?:file|module)\b|\bdefin(?:ed|ition)\b/i],
];

const PATH = /(?<![\w/.-])(?:[\w@.-]+\/)+[\w@.-]+\.[a-z]{1,6}\b/g;
const ROUTE = /(?<![\w.])\/(?:api|v\d+)\/[\w{}:/.-]*[\w}]/g;
const NAME = /[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*/g;
/** A word counts as a name when it is written as code, or when quoted. "cache" in prose is not a request for a symbol called cache. */
const codeLike = (w) => /[a-z][A-Z]|_|\$|\.[a-z]/.test(w) || /^[A-Z][A-Z0-9]{2,}$/.test(w);

/**
 * Returns null when no workflow fits, or { workflow, targets, unknown }.
 * target: { kind: "path" | "route" | "table" | "symbol", name, matches }
 */
export function interpret(question, index) {
  let rest = question;
  const targets = [], unknown = [], add = (t) => { if (!targets.some((x) => x.kind === t.kind && x.name === t.name)) targets.push(t); };
  const take = (re, use) => { rest = rest.replace(re, (m) => { use(m); return " "; }); };
  const hadRoute = ROUTE.test(rest); ROUTE.lastIndex = 0;
  take(PATH, (p) => { if (Object.hasOwn(index.files, p)) add({ kind: "path", name: p, matches: [{ path: p, symbol: null }] }); else unknown.push(p); });
  take(ROUTE, (p) => {
    const found = index.routes.filter((r) => r.path === p);
    if (found.length) add({ kind: "route", name: p, matches: found }); else unknown.push(p);
  });
  const quoted = new Set([...rest.matchAll(/`([^`]{1,120})`/g)].map((m) => m[1].replace(/\(\)$/, "")));
  const words = new Set([...quoted, ...(rest.replace(/`[^`]*`/g, " ").match(NAME) ?? []).filter(codeLike)]);
  const tables = new Map(index.tables.map((t) => [t.name, t])), aboutTable = /\b(?:tables?|columns?|schema|migrations?)\b/i.test(question);
  for (const w of [...words].sort(compare)) {
    const syms = index.symbols.filter((s) => s.kind !== "heading" && (s.name === w || s.name.endsWith(`.${w}`)));
    if (tables.has(w) && (aboutTable || !syms.length)) add({ kind: "table", name: w, matches: [tables.get(w)] });
    else if (syms.length) add({ kind: "symbol", name: w, matches: syms });
    else unknown.push(w);
  }
  if (aboutTable) for (const w of rest.match(/\b[a-z][a-z0-9_]*\b/g) ?? []) if (tables.has(w)) add({ kind: "table", name: w, matches: [tables.get(w)] });
  if (!targets.length && !unknown.length) return null;
  const shape = SHAPES.find(([, re]) => re.test(question))?.[0] ?? null;
  const kinds = new Set(targets.map((t) => t.kind));
  // A route or a table has its own answer, unless the question asks for tests or history of something else.
  const workflow = hadRoute && !["tests"].includes(shape) ? "route" : kinds.has("table") && !["history", "values"].includes(shape) ? "table" : shape;
  return workflow ? { workflow, targets, unknown: unknown.sort(compare) } : null;
}
