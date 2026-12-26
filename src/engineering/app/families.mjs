// Kinds of engineering work: what a request must say, where it may write, which cases its test must cover and what a finished
// patch must satisfy. A text pattern can miss a problem. It never replaces the tests or the reviewers.
import { readFileSync } from "node:fs";
import { isPath } from "../../planning/text.mjs";
import { compare } from "../../lib/canonical.mjs";
import { fail } from "../../lib/errors.mjs";
import { isVerifier } from "../patch.mjs";
import { referenceProblems } from "./documents.mjs";

const doc = JSON.parse(readFileSync(new URL("./families.v1.json", import.meta.url), "utf8"));
export const FAMILIES = Object.freeze(doc.families);
export const REQUEST = "dsi.engineering-request.v1";
export const family = (id) => (Object.hasOwn(FAMILIES, id ?? "") ? FAMILIES[id] : fail("abstained", "unsupported_family"));

const text = (v, max = 500) => typeof v === "string" && v.trim() !== "" && v.length <= max;
const TYPES = {
  text, version: (v) => typeof v === "string" && /^\d+\.\d+\.\d+$/.test(v), count: (v) => Number.isSafeInteger(v) && v > 0,
  list: (v) => Array.isArray(v) && v.length > 0 && v.length <= 20 && v.every((x) => text(x)), object: (v) => v !== null && typeof v === "object" && !Array.isArray(v),
};
const fits = (type, v) => (Object.hasOwn(TYPES, type) ? TYPES[type](v) : type.split("|").includes(v));
const KEYS = ["schema", "issue", "family", "base", "good", "targets", "write", "test", "cases", "inputs", "read_issues"];

/** Every reason why a request cannot be used. An empty list means that its shape is right, not that it is a good idea. */
export function requestProblems(r) {
  if (!r || typeof r !== "object" || r.schema !== REQUEST) return ["not_an_engineering_request"];
  const f = family(r.family), out = new Set();
  for (const k of Object.keys(r)) if (!KEYS.includes(k)) out.add("unknown_field");
  if (!Number.isSafeInteger(r.issue) || r.issue < 1) out.add("issue_required");
  for (const k of ["base", ...(r.good === undefined ? [] : ["good"])]) if (!/^[0-9a-f]{40}$/.test(r[k] ?? "")) out.add(`${k}_must_be_a_full_commit`);
  if (!Array.isArray(r.targets) || !r.targets.length || r.targets.length > 20 || !r.targets.every((t) => typeof t === "string" && isPath(t.split("#")[0]))) out.add("targets_required");
  if (!Array.isArray(r.write) || !r.write.length || r.write.length > 20 || !r.write.every((p) => typeof p === "string" && isPath(p.replace(/\/$/, "/x.y")))) out.add("write_scope_required");
  for (const [k, type] of Object.entries(f.inputs)) if (!fits(type, r.inputs?.[k])) out.add(`input_${k}`);
  for (const k of Object.keys(r.inputs ?? {})) if (!Object.hasOwn(f.inputs, k)) out.add("unknown_input");
  if (f.cases.length) {
    if (!r.test || !isPath(r.test.path ?? "") || !(r.test.content === null || typeof r.test.content === "string")) out.add("test_required");
    for (const c of f.cases) if (!text(r.cases?.[c], 300)) out.add(`case_${c}`);
  }
  return [...out].sort(compare);
}

/** Paths that this kind of work may not write. A new test next to the change is always allowed. */
export function scopeProblems(r) {
  const f = family(r.family), allowed = f.write.map((x) => new RegExp(x)), out = new Set();
  const example = (p) => (p.endsWith("/") ? [`${p}x.mjs`, `${p}x.ts`, `${p}x.md`, `${p}0001_x.sql`] : [p]);
  for (const p of r.write) if (!/(?:^|\/)tests?\//.test(p) && !example(p).some((x) => allowed.some((re) => re.test(x)))) out.add(`outside_family_scope:${p}`);
  for (const t of r.targets) if (!r.write.some((w) => (w.endsWith("/") ? t.split("#")[0].startsWith(w) : t.split("#")[0] === w))) out.add(`target_outside_write_scope:${t.split("#")[0]}`);
  return [...out].sort(compare);
}

const EXAMPLE = { text: "…", version: "0.0.0", count: 0, list: [], object: {} };
/** A request to fill in, with the start of its regression test. It is not valid until everything has been filled in. */
export function template(id) {
  const f = family(id), cases = Object.fromEntries(f.cases.map((c) => [c, c.replaceAll("_", " ")]));
  const content = ['import test from "node:test";', 'import assert from "node:assert/strict";', "", ...Object.values(cases).map((t) => `test(${JSON.stringify(t)}, () => assert.fail("not written"));`), ""].join("\n");
  return {
    request: { schema: REQUEST, issue: 0, family: id, base: "", targets: [], write: [], ...(f.cases.length ? { test: { path: "test/regression.test.mjs", content }, cases } : {}), inputs: Object.fromEntries(Object.entries(f.inputs).map(([k, t]) => [k, EXAMPLE[t] ?? t])) },
    may_write: f.write, checks: f.checks, limits: f.limits, person: f.person,
  };
}

const added = (f) => f.diff.split("\n").filter((l) => l.startsWith("+") && !l.startsWith("+++")).map((l) => l.slice(1)).join("\n");
const product = (p) => p.files.filter((f) => !isVerifier(f.path)), has = (re) => ({ patch }) => product(patch).some((f) => re.test(added(f)));
const SQL = /^migrations\/(\d{4})_[a-z0-9_]+\.sql$/;
// One pass from left to right, as SQLite reads it. A comment sign inside a text is text, and a quote inside a comment is a comment.
export const plain = (sql) => sql.replace(/'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|--[^\n]*|\/\*[\s\S]*?(?:\*\/|$)/g, (m) => (m[0] === "-" || m[0] === "/" ? " " : m[0] === "'" ? "''" : `"${m.slice(1, -1).replace(/\W/g, "_")}"`)).replace(/\s+/g, " ").toUpperCase();
/** UPDATE t SET a = value WHERE a IS NULL. It fills only what was empty. A second column would lose its old value. */
const fillsEmpty = (s) => {
  let flat = s; for (let was = ""; was !== flat;) { was = flat; flat = flat.replace(/\([^()]*\)/g, " "); }
  const m = /^UPDATE \S+ SET (\S+) ?= ?([^,]+) WHERE (\S+) IS NULL$/.exec(flat); return m !== null && m[1] === m[3];
};
/** Statements that lose data, or that fail on a table with rows. Anything not listed as safe counts as unsafe. */
export const unsafeStatements = (sql) => plain(sql).split(";").map((s) => s.trim()).filter(Boolean).filter((s) => !(/^CREATE (?:UNIQUE )?(?:TABLE|INDEX)\b/.test(s) && !/\bAS SELECT\b/.test(s)) && !(/^ALTER TABLE \S+ ADD (?:COLUMN )?/.test(s) && (!/\bNOT NULL\b/.test(s) || /\bDEFAULT (?!NULL\b)/.test(s))) && !fillsEmpty(s));

/** The text without comments and without what stands in quotes, with every character in its old place. */
const code = (s) => s.replace(/\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$)|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'/g, (m) => (m[0] === "/" ? m.replace(/[^\n]/g, " ") : m[0] + " ".repeat(m.length - 2) + m[0]));
/** The arguments of a call that opens just before `from`, split at the commas between them, and where it ends. */
const callAt = (s, from) => {
  const args = [""]; let depth = 1, at = from;
  for (; at < s.length; at++) { depth += "([{".includes(s[at]) ? 1 : ")]}".includes(s[at]) ? -1 : 0; if (!depth) break; if (s[at] === "," && depth === 1) args.push(""); else args[args.length - 1] += s[at]; }
  return { args, end: at };
};
/** Whether an added line is among those from one place to another. */
const addedBetween = (f, from, to) => { const lines = new Set(added(f).split("\n")); return f.after.slice(f.after.lastIndexOf("\n", from) + 1, to).split("\n").some((l) => l.trim() !== "" && [...lines].some((x) => x === l || x.startsWith(l))); };

/** Each check answers one question about the finished patch: true means that the patch fails it. */
const CHECKS = {
  no_type_escape: ({ patch }) => product(patch).some((f) => /@ts-(?:ignore|nocheck|expect-error)/.test(added(f)) || /\bas (?:any|never)\b|\bas unknown as\b|:\s*any\b|<any\b/.test(code(added(f)))),
  no_swallowed_error: ({ patch }) => product(patch).some((f) => /\bcatch\s*(?:\([^)]*\))?\s*\{\s*(?:(?:return|continue|break)?(?:\s+(?:null|undefined|false|true|0|\[\s*\]|\{\s*\}|""|''))?\s*;?\s*)?\}|\.catch\(\s*(?:async\s*)?(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(?:\{\s*(?:return\s*(?:null|undefined|false)?\s*;?\s*)?\}|null|undefined|false|\[\s*\]|\(\{\s*\}\)|""|'')\s*\)|\.catch\(\s*function\s*\w*\(\w*\)\s*\{\s*\}\s*\)/.test(code(added(f)))),
  no_state_between_requests: has(/^(?:export\s+)?(?:let|var)\s|^(?:export\s+)?const\s+\w+(?:\s*:[^=\n]+)?\s*=\s*(?:new (?:Map|Set|WeakMap|Array)(?:<[^\n]*>)?\(\s*\)|\{\s*\}|\[\s*\]|Object\.create\(null\))/m),
  no_binary_fractions: has(/\.toFixed\(|\bparseFloat\(|\*\s*100\b|\/\s*100\b|\*\s*\d*\.\d+/),
  no_raw_html: has(/\.(?:inner|outer)HTML\b|insertAdjacentHTML|document\.write|dangerouslySetInnerHTML/),
  // The whole call, also over several lines. An expiry that only sometimes applies is none.
  cache_entries_expire: ({ patch }) => product(patch).some((f) => { const text = code(f.after); return [...text.matchAll(/\.put\(/g)].some((m) => { const { args, end } = callAt(text, m.index + m[0].length), options = args[2] ?? ""; return addedBetween(f, m.index, end) && (!/\bexpiration(?:Ttl)?\b/.test(options) || /\?|&&|\|\|/.test(options.replace(/\{[^{}]*\}|\?\./g, ""))); }); }),
  manifest_is_unchanged: ({ patch }) => patch.files.some((f) => /(?:^|\/)package(?:-lock)?\.json$/.test(f.path)),
  only_documents: ({ patch, tree }) => patch.files.some((f) => !f.path.endsWith(".md") || referenceProblems(new Map([...tree.files, ...patch.files.map((x) => [x.path, x.after])]), f.path).length > 0),
  migration_is_new_and_next: ({ patch, tree }) => { const number = (p) => Number(SQL.exec(p)?.[1] ?? 0), old = [...tree.files.keys()].map(number), mine = patch.files.filter((f) => f.path.startsWith("migrations/")); return mine.length !== 1 || mine[0].before_blob !== null || number(mine[0].path) !== Math.max(0, ...old) + 1; },
  // Text alone cannot show that a rebuilt table keeps its rows. The run on rows can.
  migration_keeps_data: ({ patch, rows }) => rows?.status !== "passed" && patch.files.some((f) => f.path.endsWith(".sql") && unsafeStatements(f.after).length > 0),
};
/** [{ id, passed }] for every completion check of the family. */
export const completion = (id, context) => family(id).checks.map((c) => ({ id: c, passed: !CHECKS[c](context) }));
