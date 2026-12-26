// Per-file facts. A pure function of (path, bytes), so results can be cached by path and blob.
import { JS_PARSER, extractJs, pathMentions } from "./js.mjs";
import { migrationFacts } from "./sql.mjs";
import { roleOf } from "./policy.mjs";
import { readFileSync } from "node:fs";
import { digest, sha256 } from "../lib/canonical.mjs";

// The digest covers the code that shapes an index, so a changed rule can never reuse facts from an older one.
const SOURCES = ["facts.mjs", "js.mjs", "sql.mjs", "link.mjs", "index.mjs", "policy.mjs"];
export const EXTRACTOR = Object.freeze({ name: "dsi-index", version: "1", js: JS_PARSER, digest: digest([JS_PARSER, ...SOURCES.map((f) => sha256(readFileSync(new URL(f, import.meta.url))))]) });

const EMPTY = { module: null, symbols: [], imports: [], exports: [], calls: [], uses: [], unresolved_member_calls: 0, routes: [], route_refs: [], queries: [], paths: [], tests: [], schema: [], npm_runs: [], errors: [] };

function markdown(text) {
  const facts = { symbols: [], paths: pathMentions(text).map((m) => ({ value: m.value, basis: "text", s: m.index, e: m.index + m.value.length })) };
  let fence = null;
  for (let at = 0; at < text.length;) {
    const nl = text.indexOf("\n", at);
    const end = nl < 0 ? text.length : nl;
    const line = text.slice(at, end).replace(/\r$/, "");
    const f = /^ {0,3}(`{3,}|~{3,})/.exec(line)?.[1];
    if (f && (!fence || (f[0] === fence[0] && f.length >= fence.length))) fence = fence ? null : f;
    const h = !fence && /^ {0,3}#{1,6}\s+(.+?)\s*#*$/.exec(line);
    if (h) facts.symbols.push({ name: h[1], kind: "heading", exported: true, s: at, e: at + line.length });
    at = end + 1;
  }
  return facts;
}

/** Workflow and package scripts: files they name, and npm scripts they run. Comments are dropped. */
function commands(text, language) {
  const live = language === "workflow" ? text.replace(/(^|\s)#[^\n]*/g, (m) => m.replace(/[^\n]/g, " ")) : text;
  return {
    paths: pathMentions(live).map((m) => ({ value: m.value, basis: "command", s: m.index, e: m.index + m.value.length })),
    npm_runs: language === "workflow" ? [...live.matchAll(/\bnpm (?:run(?: -s| --silent)? )?([\w:-]+)/g)].filter((m) => !["ci", "install", "i", "exec", "run", "audit", "pack", "publish"].includes(m[1])).map((m) => ({ script: m[1], s: m.index, e: m.index + m[0].length })) : [],
    scripts: language === "manifest" ? scripts(text) : [],
  };
}
function scripts(text) {
  try { return Object.entries(JSON.parse(text).scripts ?? {}).filter(([, v]) => typeof v === "string").map(([name, v]) => ({ name, paths: pathMentions(v).map((m) => m.value) })); } catch { return []; }
}

/** Converts UTF-16 offsets to { start, end, line, end_line } in bytes and 1-based lines. */
function locator(text) {
  const lines = [0];
  for (let i = text.indexOf("\n"); i >= 0; i = text.indexOf("\n", i + 1)) lines.push(i + 1);
  let table = null;
  if (/[^\x00-\x7f]/.test(text)) {
    table = new Uint32Array(text.length + 1);
    let b = 0;
    for (let i = 0; i < text.length; i++) {
      table[i] = b;
      const c = text.charCodeAt(i);
      if (c >= 0xd800 && c < 0xdc00) { table[i + 1] = b; b += 4; i++; } else b += c < 0x80 ? 1 : c < 0x800 ? 2 : 3;
    }
    table[text.length] = b;
  }
  const lineAt = (o) => { let lo = 0; let hi = lines.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (lines[m] <= o) lo = m; else hi = m - 1; } return lo + 1; };
  const byte = (o) => (table ? table[o] : o);
  return ({ s, e, ...rest }) => ({ ...rest, span: { start: byte(s), end: byte(e), line: lineAt(s), end_line: lineAt(Math.max(s, e - 1)) } });
}

const POSITIONED = ["symbols", "imports", "calls", "uses", "routes", "route_refs", "queries", "paths", "tests", "schema", "npm_runs", "errors"];

/** @returns facts, or { unreadable: reason } when the bytes are not UTF-8 text. */
export function extractFacts(path, language, bytes) {
  if (bytes.includes(0)) return { unreadable: "binary" };
  let text;
  try { text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes); } catch { return { unreadable: "not-utf8" }; }
  let raw;
  if (["javascript", "typescript", "tsx"].includes(language)) raw = extractJs(text, language);
  else if (language === "sql") raw = { schema: migrationFacts(text) };
  else if (language === "markdown") raw = markdown(text);
  else raw = commands(text, language);
  const facts = { ...EMPTY, ...raw, role: roleOf(path), language };
  const locate = locator(text);
  for (const k of POSITIONED) facts[k] = facts[k].map(locate);
  return facts;
}
