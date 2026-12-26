// JavaScript and TypeScript facts from Tree-sitter syntax trees. The output depends on the text only.
// Nothing is evaluated, imported or resolved here. Resolution happens in link.mjs.
import { createRequire } from "node:module";
import path from "node:path";
import { compare } from "../lib/canonical.mjs";
import { queryTables } from "./sql.mjs";

const require = createRequire(import.meta.url);
const pkg = "@vscode/tree-sitter-wasm";
export const JS_PARSER = Object.freeze({ name: "dsi-tree-sitter", version: `1+${require(`${pkg}/package.json`).version}` });

const wasmDir = path.dirname(require.resolve(`${pkg}/wasm/tree-sitter.js`));
const { Parser, Language } = require(pkg);
await Parser.init({ locateFile: (f) => path.join(wasmDir, f) });
const parsers = {};
for (const lang of ["javascript", "typescript", "tsx"]) {
  parsers[lang] = new Parser();
  parsers[lang].setLanguage(await Language.load(path.join(wasmDir, `tree-sitter-${lang}.wasm`)));
}

/** Calls read(root) with the syntax tree of a text and returns its result. The tree is gone afterwards. For checks that need more than the facts below. */
export function withSyntax(text, language, read) {
  if (!Object.hasOwn(parsers, language)) return null;
  const tree = parsers[language].parse(text);
  try { return read(tree.rootNode); } finally { tree.delete(); }
}

const FUNCTIONS = new Set(["function_declaration", "generator_function_declaration", "function_expression", "generator_function", "arrow_function", "method_definition"]);
const GLOBALS = new Set(("Array ArrayBuffer Atomics BigInt BigInt64Array Boolean DataView Date Error EvalError Float32Array Float64Array Function Infinity Int16Array Int32Array Int8Array Intl JSON Map Math NaN Number Object Promise Proxy RangeError ReferenceError Reflect RegExp Set SharedArrayBuffer String Symbol SyntaxError TypeError URIError Uint16Array Uint32Array Uint8Array Uint8ClampedArray WeakMap WeakRef WeakSet AggregateError FinalizationRegistry decodeURI decodeURIComponent encodeURI encodeURIComponent escape eval isFinite isNaN parseFloat parseInt unescape undefined globalThis "
  + "AbortController AbortSignal Blob BroadcastChannel Buffer Event EventTarget File FormData Headers IntersectionObserver MessageChannel MutationObserver Option Image Audio PerformanceObserver Request ResizeObserver Response TextDecoder TextEncoder URL URLSearchParams WebSocket Worker XMLHttpRequest DOMParser CustomEvent KeyboardEvent MouseEvent ReadableStream WritableStream TransformStream CompressionStream DecompressionStream HTMLRewriter WebSocketPair "
  + "alert atob btoa cancelAnimationFrame clearImmediate clearInterval clearTimeout confirm console crypto document fetch getComputedStyle history localStorage location matchMedia navigator performance process prompt queueMicrotask requestAnimationFrame requestIdleCallback require sessionStorage setImmediate setInterval setTimeout structuredClone window self super import").split(" "));

const PATHISH = /(?<![\w@/.-])(?:\.{1,2}\/)*[\w.-]+(?:\/[\w.[\]-]+)+\.[A-Za-z]\w{0,9}(?![\w/])/g;
/** Repository-like file paths written in text: { value, index }. */
export const pathMentions = (text) => [...text.matchAll(PATHISH)].map((m) => ({ value: m[0], index: m.index }));

const named = (n) => n.namedChildren.filter((c) => c.type !== "comment");
const field = (n, f) => n.childForFieldName(f);

/** Literal value of a string node, or of a template without substitutions. Otherwise null. */
function literal(n) {
  if (!n) return null;
  if (n.type === "string") return decode(n.text.slice(1, -1));
  if (n.type === "template_string" && !n.namedChildren.some((c) => c.type === "template_substitution")) return decode(n.text.slice(1, -1));
  return null;
}
const ESCAPES = new Map([["n", "\n"], ["t", "\t"], ["r", "\r"], ["\n", ""]]);
/** Decodes the escapes that can occur in a path, a route or a query. An invalid code point stays as written. */
function decode(raw) {
  let out = "";
  for (let i = 0; i < raw.length; i++) {
    if (raw[i] !== "\\") { out += raw[i]; continue; }
    const c = raw[++i] ?? "";
    let digits = "";
    let end = i;
    if (c === "x") { digits = raw.slice(i + 1, i + 3); end = i + 2; }
    else if (c === "u" && raw[i + 1] === "{") { end = raw.indexOf("}", i); digits = raw.slice(i + 2, end); }
    else if (c === "u") { digits = raw.slice(i + 1, i + 5); end = i + 4; }
    if (digits) {
      const point = /^[\da-f]+$/i.test(digits) ? Number.parseInt(digits, 16) : Infinity;
      out += point <= 0x10ffff ? String.fromCodePoint(point) : raw.slice(i - 1, end + 1);
      i = Math.max(i, end);
    } else out += ESCAPES.get(c) ?? c;
  }
  return out;
}

/** Text of a string, template or + chain with U+FFFC for each unknown part. Null when no part is text. */
function flatten(n) {
  if (n.type === "parenthesized_expression") return named(n).length === 1 ? flatten(named(n)[0]) : null;
  if (n.type === "string") return literal(n);
  if (n.type === "template_string") {
    let out = "";
    let at = n.startIndex + 1;
    for (const c of n.namedChildren) if (c.type === "template_substitution") {
      out += `${n.text.slice(at - n.startIndex, c.startIndex - n.startIndex)}\uFFFC`;
      at = c.endIndex;
    }
    return decode(out + n.text.slice(at - n.startIndex, -1));
  }
  if (n.type === "binary_expression" && field(n, "operator")?.type === "+") {
    const [a, b] = [flatten(field(n, "left")), flatten(field(n, "right"))];
    return a === null && b === null ? null : `${a ?? "\uFFFC"}${b ?? "\uFFFC"}`;
  }
  return null;
}

function boundNames(pattern, out = []) {
  if (!pattern) return out;
  switch (pattern.type) {
    case "identifier": case "shorthand_property_identifier_pattern": out.push({ name: pattern.text, node: pattern }); break;
    case "pair_pattern": boundNames(field(pattern, "value"), out); break;
    case "assignment_pattern": case "object_assignment_pattern": boundNames(field(pattern, "left"), out); break;
    case "required_parameter": case "optional_parameter": boundNames(field(pattern, "pattern"), out); break;
    case "object_pattern": case "array_pattern": case "rest_pattern": case "formal_parameters": for (const c of pattern.namedChildren) boundNames(c, out); break;
    default:
  }
  return out;
}

/** Names a function introduces: parameters, and everything declared in its body outside nested functions. */
function localNames(fn) {
  const names = new Set(boundNames(field(fn, "parameters") ?? field(fn, "parameter")).map((b) => b.name));
  if (fn.type.endsWith("expression") && field(fn, "name")) names.add(field(fn, "name").text);
  const walk = (n) => {
    if (n.type === "variable_declarator") boundNames(field(n, "name")).forEach((b) => names.add(b.name));
    if (n.type === "catch_clause") boundNames(field(n, "parameter")).forEach((b) => names.add(b.name));
    if (n.type === "for_in_statement" && field(n, "kind")) boundNames(field(n, "left")).forEach((b) => names.add(b.name));
    if (n.type === "class_declaration") { const c = field(n, "name"); if (c) names.add(c.text); }
    if (FUNCTIONS.has(n.type)) { if (n.type.endsWith("declaration")) names.add(field(n, "name").text); return; }
    for (const c of n.namedChildren) walk(c);
  };
  const body = field(fn, "body");
  if (body) walk(body);
  return names;
}

/** /^\/v2\/x\/([^/]+)$/ becomes /v2/x/{}. Null when the expression is less simple. */
function routeOfRegex(text) {
  const m = /^\/\^((?:\\\/|\\[.-]|[\w-]|\((?:\?:)?(?:\\.|\[(?:\\.|[^\]])*\]|[^()[\]])*\)|\[(?:\\.|[^\]])*\][+*])+)(\\\/\?)?\$\/[a-z]*$/.exec(text);
  if (!m) return null;
  return m[1].replace(/\((?:\?:)?(?:\\.|\[(?:\\.|[^\]])*\]|[^()[\]])*\)|\[(?:\\.|[^\]])*\][+*]/g, "{}").replace(/\\(.)/g, "$1");
}
const PATH_EXPR = /(?:^|\.)(?:pathname|path|p|route)$/;
const ROUTE = /^\/(?:api|v\d+|internal|admin|webhooks?|health|onchain)(?:[/?]|$)/;
const cleanRoute = (s) => s.replace(/[?#][\s\S]*$/, "").replace(/\uFFFC/g, "{}").replace(/\{[^}]*\}/g, "{}");

export function extractJs(text, language) {
  const tree = parsers[language].parse(text);
  const facts = { module: "script", symbols: [], imports: [], exports: [], calls: [], uses: [], unresolved_member_calls: 0, routes: [], route_refs: [], queries: [], paths: [], tests: [], errors: [] };
  const root = tree.rootNode;
  const span = (a, b = a) => ({ s: a.startIndex, e: b.endIndex });
  const imported = new Map();
  const topLevel = new Set();
  let cjs = false;

  // Pass 1: module-level structure. A function that wraps the whole file is module level too.
  const addSymbol = (name, kind, node, extra = {}) => { facts.symbols.push({ name, kind, exported: false, ...span(node), ...extra }); if (!name.includes(".")) topLevel.add(name); };
  const addImport = (kind, specifier, node, bindings = [], extra = {}) => {
    facts.imports.push({ kind, specifier, bindings, ...span(node), ...extra });
    for (const b of bindings) if (b.local) imported.set(b.local, { import: facts.imports.length - 1, imported: b.imported });
    return facts.imports.length - 1;
  };
  const requireCall = (n) => (n?.type === "call_expression" && field(n, "function")?.text === "require" ? n : null);

  function classMembers(cls, name) {
    for (const m of named(field(cls, "body") ?? cls)) {
      const key = field(m, "name") ?? field(m, "property");
      if (!key || key.type === "computed_property_name") continue;
      const value = field(m, "value");
      if (["method_definition", "abstract_method_signature", "method_signature"].includes(m.type) || (value && FUNCTIONS.has(value.type))) addSymbol(`${name}.${literal(key) ?? key.text}`, "method", m);
    }
  }
  /** Returns the names a declaration introduces, or null when the node is not a declaration. */
  function declaration(n, outer = n, scope = undefined) {
    const extra = scope ? { scope } : {};
    switch (n.type) {
      case "function_declaration": case "generator_function_declaration": case "function_signature": {
        const name = field(n, "name").text;
        addSymbol(name, "function", outer, extra);
        return [name];
      }
      case "class_declaration": case "abstract_class_declaration": case "class": {
        const name = field(n, "name")?.text;
        if (!name) return [];
        addSymbol(name, "class", outer, extra);
        classMembers(n, name);
        return [name];
      }
      case "interface_declaration": case "type_alias_declaration": case "enum_declaration": {
        const name = field(n, "name").text;
        addSymbol(name, n.type.split("_")[0], outer, { ...extra, type_only: n.type !== "enum_declaration" });
        return [name];
      }
      case "ambient_declaration": return named(n).flatMap((c) => declaration(c, outer, scope) ?? []);
      case "lexical_declaration": case "variable_declaration": {
        const list = named(n).filter((c) => c.type === "variable_declarator");
        const names = [];
        for (const d of list) {
          const value = field(d, "value");
          const req = requireCall(value);
          const target = field(d, "name");
          if (req) {
            const bindings = target.type === "identifier" ? [{ imported: "default", local: target.text }]
              : named(target).map((c) => (c.type === "pair_pattern" ? { imported: field(c, "key").text, local: boundNames(field(c, "value"))[0]?.name ?? null } : { imported: boundNames(c)[0]?.name ?? null, local: boundNames(c)[0]?.name ?? null })).filter((b) => b.local && b.imported);
            addImport("require", literal(named(field(req, "arguments"))[0]), req, bindings);
            cjs = true;
            continue;
          }
          const kind = value && FUNCTIONS.has(value.type) ? "function" : value?.type === "class" ? "class" : "variable";
          for (const b of boundNames(target)) {
            addSymbol(b.name, kind, list.length === 1 ? outer : d, extra);
            names.push(b.name);
            if (kind === "class") classMembers(value, b.name);
          }
        }
        return names;
      }
      default: return null;
    }
  }
  const clause = (n) => named(n).filter((c) => /^(?:import|export)_specifier$/.test(c.type)).map((c) => {
    const name = field(c, "name");
    const alias = field(c, "alias");
    return [literal(name) ?? name.text, alias ? literal(alias) ?? alias.text : literal(name) ?? name.text];
  });

  function statement(n, scope) {
    if (n.type === "import_statement") {
      facts.module = "esm";
      const source = field(n, "source");
      const req = named(n).find((c) => c.type === "import_require_clause");
      if (req) { addImport("require", literal(field(req, "source")), n, [{ imported: "default", local: named(req)[0].text }]); return; }
      const bindings = [];
      for (const c of named(n).find((x) => x.type === "import_clause")?.namedChildren ?? []) {
        if (c.type === "identifier") bindings.push({ imported: "default", local: c.text });
        if (c.type === "namespace_import") bindings.push({ imported: "*", local: named(c)[0].text });
        if (c.type === "named_imports") for (const [a, b] of clause(c)) bindings.push({ imported: a, local: b });
      }
      addImport("static", literal(source), n, bindings, n.children.some((c) => c.type === "type") ? { type_only: true } : {});
      return;
    }
    if (n.type === "export_statement") {
      facts.module = "esm";
      const source = field(n, "source");
      const isDefault = n.children.some((c) => c.type === "default");
      if (source) {
        const at = addImport("reexport", literal(source), n);
        const ns = named(n).find((c) => c.type === "namespace_export");
        const list = named(n).find((c) => c.type === "export_clause");
        if (ns) facts.exports.push({ name: literal(named(ns)[0]) ?? named(ns)[0].text, imported: "*", from: at });
        else if (list) for (const [a, b] of clause(list)) facts.exports.push({ name: b, imported: a, from: at });
        else facts.exports.push({ name: "*", imported: "*", from: at });
        return;
      }
      const list = named(n).find((c) => c.type === "export_clause");
      if (list) { for (const [a, b] of clause(list)) facts.exports.push({ name: b, local: a }); return; }
      const d = field(n, "declaration");
      if (d) {
        const names = declaration(d, n);
        if (isDefault) facts.exports.push({ name: "default", local: names?.[0] ?? "default" });
        else for (const name of names ?? []) facts.exports.push({ name, local: name });
        if (isDefault && !names?.length) addSymbol("default", "default", n);
        return;
      }
      const value = field(n, "value");
      if (value?.type === "identifier") facts.exports.push({ name: "default", local: value.text });
      else {
        const name = value && field(value, "name")?.text;
        if (name && (FUNCTIONS.has(value.type) || value.type === "class")) { addSymbol(name, value.type === "class" ? "class" : "function", n); if (value.type === "class") classMembers(value, name); }
        else addSymbol("default", "default", n);
        facts.exports.push({ name: "default", local: name && topLevel.has(name) ? name : "default" });
      }
      return;
    }
    if (declaration(n, n, scope)) return;
    if (n.type !== "expression_statement") return;
    const x = named(n)[0];
    if (x?.type === "assignment_expression") commonjs(x);
    // (function () { … })(), (() => { … })(), !function () { … }(), and UMD wrappers.
    const wrapper = iife(x);
    if (wrapper && !scope) for (const c of named(field(wrapper, "body"))) statement(c, "iife");
  }
  function iife(x) {
    while (x && ["parenthesized_expression", "unary_expression"].includes(x.type)) x = named(x)[0];
    if (x?.type !== "call_expression") return null;
    let f = field(x, "function");
    if (f?.type === "member_expression" && ["call", "apply"].includes(field(f, "property").text)) f = field(f, "object");
    while (f?.type === "parenthesized_expression") f = named(f)[0];
    return f && FUNCTIONS.has(f.type) && field(f, "body")?.type === "statement_block" ? f : null;
  }
  function commonjs(x) {
    const left = field(x, "left");
    const right = field(x, "right");
    const m = /^(?:module\.exports|exports)(?:\.([\w$]+))?$/.exec(left.text);
    if (!m || (left.text === "exports")) return;
    cjs = true;
    if (m[1]) { facts.exports.push({ name: m[1], local: right.type === "identifier" ? right.text : null }); return; }
    facts.exports.push({ name: "default", local: right.type === "identifier" ? right.text : null });
    if (right.type === "object") for (const p of named(right)) {
      if (p.type === "shorthand_property_identifier") facts.exports.push({ name: p.text, local: p.text });
      if (p.type === "pair") facts.exports.push({ name: literal(field(p, "key")) ?? field(p, "key").text, local: field(p, "value").type === "identifier" ? field(p, "value").text : null });
      if (p.type === "method_definition") facts.exports.push({ name: field(p, "name").text, local: null });
    }
  }
  for (const n of named(root)) statement(n, undefined);

  // Pass 2: everything inside, with lexical scopes.
  const symbolSpans = facts.symbols.filter((s) => s.name !== "default" || s.kind === "default").sort((a, b) => a.s - b.s || b.e - a.e);
  const enclosing = (at) => { let best = null; for (const s of symbolSpans) { if (s.s > at) break; if (at < s.e && (!best || s.e - s.s < best.e - best.s)) best = s; } return best?.name ?? null; };
  const calls = new Map();
  const addCall = (node, callee, status = "known") => {
    const from = enclosing(node.startIndex);
    const key = `${from}\0${callee.join(".")}\0${status}`;
    const old = calls.get(key);
    if (old) old.count++; else calls.set(key, { from, callee, status, count: 1, ...span(node) });
  };
  const seenImports = new Set(facts.imports.map((i) => i.s));
  // A module-level name that is read, passed or used as a type, but not called. Without it a changed constant would seem to affect nothing.
  const uses = new Map();
  const declared = new Set();
  const addUse = (n) => {
    const from = enclosing(n.startIndex);
    if (from === n.text || from?.startsWith(`${n.text}.`)) return;
    const key = `${from}\0${n.text}`;
    if (!uses.has(key)) uses.set(key, { from, name: n.text, ...span(n) });
  };

  /** The HTTP method and handlers that apply to a path condition, read from the boolean expression around it. */
  function method(n) {
    let top = n;
    let found = null;
    for (; top.parent; top = top.parent) {
      if (top.parent.type === "parenthesized_expression") continue;
      const op = top.parent.type === "binary_expression" ? field(top.parent, "operator")?.type : null;
      if (op !== "&&" && op !== "||") break;
      if (op === "&&") {
        const other = field(top.parent, "left").id === top.id ? field(top.parent, "right") : field(top.parent, "left");
        const m = other.text.includes("||") ? null : /\bmethod\s*===?\s*["'](\w+)["']|["'](\w+)["']\s*===?\s*[\w.]*\bmethod\b/.exec(other.text);
        if (m) found = (m[1] ?? m[2]).toUpperCase();
      }
    }
    // The branch this condition guards names the handler.
    const guard = top.parent?.type === "if_statement" && field(top.parent, "condition")?.id === top.id ? field(top.parent, "consequence") : null;
    const handlers = [];
    const collect = (c) => {
      if (c.type === "call_expression" && field(c, "function")?.type === "identifier") { const name = field(c, "function").text; if ((imported.has(name) || topLevel.has(name)) && !handlers.includes(name)) handlers.push(name); }
      if (!FUNCTIONS.has(c.type)) c.namedChildren.forEach(collect);
    };
    if (guard) collect(guard);
    return { method: found, handlers };
  }
  const addRoute = (match, value, node) => facts.routes.push({ match, path: cleanRoute(value), ...method(node), from: enclosing(node.startIndex), basis: "condition", ...span(node) });
  const consumed = new Set();

  function walk(n, scopes) {
    let inner = scopes;
    if (FUNCTIONS.has(n.type) && n.id !== undefined) {
      const top = scopes.length === 0 && facts.symbols.some((s) => s.scope === "iife" && s.s > n.startIndex && s.e <= n.endIndex);
      inner = [...scopes, top ? new Set(boundNames(field(n, "parameters")).map((b) => b.name)) : localNames(n)];
    }
    switch (n.type) {
      case "call_expression": case "new_expression": {
        const f = field(n, n.type === "new_expression" ? "constructor" : "function");
        const args = field(n, "arguments");
        const first = args && args.type === "arguments" ? named(args)[0] : null;
        if (!f) break;
        if (f.type === "identifier") declared.add(f.id);
        if ((f.type === "import" || (f.type === "identifier" && f.text === "require")) && first) consumed.add(first.id);
        if (f.type === "import") { if (!seenImports.has(n.startIndex)) addImport("dynamic", literal(first), n); break; }
        if (f.type === "identifier") {
          if (f.text === "require" && !scopes.some((s) => s.has("require"))) { if (!seenImports.has(n.startIndex)) { addImport("require", literal(first), n); cjs = true; } break; }
          if (scopes.some((s) => s.has(f.text))) break;
          if (imported.has(f.text) || topLevel.has(f.text)) addCall(n, [f.text]);
          else if (!GLOBALS.has(f.text)) addCall(n, [f.text], "undeclared");
          const title = first && literal(first);
          if (/^(?:test|it|check|describe)$/.test(f.text) && title) facts.tests.push({ title: title.slice(0, 300), ...span(n) });
        } else if (f.type === "member_expression") {
          const obj = field(f, "object");
          const prop = field(f, "property").text;
          if (obj.type === "this") { const owner = enclosing(n.startIndex)?.split(".")[0]; if (owner && facts.symbols.some((s) => s.name === `${owner}.${prop}`)) addCall(n, [owner, prop]); else facts.unresolved_member_calls++; }
          else if (obj.type === "identifier" && !scopes.some((s) => s.has(obj.text)) && (imported.has(obj.text) || topLevel.has(obj.text))) addCall(n, [obj.text, prop]);
          else if (!(obj.type === "identifier" && GLOBALS.has(obj.text))) facts.unresolved_member_calls++;
          // path.startsWith("/api/x/")
          const value = first && literal(first);
          if (prop === "startsWith" && value?.startsWith("/") && PATH_EXPR.test(obj.text)) { addRoute("prefix", value, n); consumed.add(first.id); }
          const re = obj.type === "regex" && first && PATH_EXPR.test(first.text) && /^(?:exec|test)$/.test(prop) ? obj : prop === "match" && PATH_EXPR.test(obj.text) && first?.type === "regex" ? first : null;
          const route = re && routeOfRegex(re.text);
          if (route) addRoute("template", route, n);
        }
        break;
      }
      case "binary_expression": {
        const op = field(n, "operator")?.type;
        if (op === "===" || op === "==") for (const [a, b] of [["left", "right"], ["right", "left"]]) {
          const value = literal(field(n, b));
          if (value?.startsWith("/") && PATH_EXPR.test(field(n, a).text)) { addRoute("exact", value, n); consumed.add(field(n, b).id); }
        }
        break;
      }
      case "object": {
        const pairs = Object.fromEntries(named(n).filter((c) => c.type === "pair").map((c) => [literal(field(c, "key")) ?? field(c, "key").text, field(c, "value")]));
        const at = pairs.path ?? pairs.pattern ?? pairs.route;
        const value = at && literal(at);
        // { method, path } handed to a function is a request. Only a handler makes it a route there.
        if (value?.startsWith("/") && (pairs.handler || (pairs.method && n.parent?.type !== "arguments"))) {
          const h = pairs.handler;
          facts.routes.push({ match: /\{|:\w/.test(value) ? "template" : "exact", path: cleanRoute(value.replace(/:\w+/g, "{}")), method: (pairs.method && literal(pairs.method)?.toUpperCase()) ?? null, handlers: h ? [literal(h) ?? h.text].filter((x) => /^[\w$]+$/.test(x)) : [], from: enclosing(n.startIndex), basis: "table", ...span(n) });
          consumed.add(at.id);
        }
        break;
      }
      case "comment": for (const m of pathMentions(n.text)) facts.paths.push({ value: m.value, basis: "comment", s: n.startIndex + m.index, e: n.startIndex + m.index + m.value.length }); break;
      case "variable_declarator": for (const b of boundNames(field(n, "name"))) declared.add(b.node.id); break;
      case "function_declaration": case "generator_function_declaration": case "function_signature": case "class_declaration": case "abstract_class_declaration": case "interface_declaration": case "type_alias_declaration": case "enum_declaration": declared.add(field(n, "name")?.id); break;
      case "identifier": case "shorthand_property_identifier": case "type_identifier":
        if (!declared.has(n.id) && !["export_statement", "export_specifier"].includes(n.parent?.type) && topLevel.has(n.text) && !imported.has(n.text) && !scopes.some((s) => s.has(n.text))) addUse(n);
        return;
      default:
    }
    const chain = n.type === "string" || n.type === "template_string" || (n.type === "binary_expression" && field(n, "operator")?.type === "+");
    if (chain && !consumed.has(n.id) && !(n.parent?.type === "binary_expression" && field(n.parent, "operator")?.type === "+" && flatten(n.parent) !== null)) {
      const value = flatten(n);
      if (value !== null) {
        const q = queryTables(value);
        if (q) facts.queries.push({ ...q, partial: value.includes("\uFFFC"), from: enclosing(n.startIndex), ...span(n) });
        else if (ROUTE.test(value) && !/\s/.test(value)) facts.route_refs.push({ path: cleanRoute(value), in_fetch: n.parent?.type === "arguments" && /(?:^|\.)fetch$/.test(field(n.parent.parent, "function")?.text ?? ""), from: enclosing(n.startIndex), ...span(n) });
        else if (value.length < 400 && !/\s/.test(value) && !["import_statement", "export_statement"].includes(n.parent?.type)) for (const m of pathMentions(value)) if (m.value === value || m.index === 0) facts.paths.push({ value: m.value, basis: "literal", ...span(n) });
      }
    }
    for (const c of n.namedChildren) walk(c, inner);
  }
  walk(root, []);

  const errors = [];
  const findErrors = (n) => { if (!n.hasError && !n.isMissing) return; if (n.type === "ERROR" || n.isMissing) { errors.push({ code: n.isMissing ? "missing-token" : "syntax-error", ...span(n) }); return; } n.children.forEach(findErrors); };
  if (root.hasError) findErrors(root);
  facts.errors = errors.slice(0, 20);
  tree.delete();

  const local = new Set(facts.exports.filter((x) => x.local).map((x) => x.local));
  for (const s of facts.symbols) s.exported = local.has(s.name);
  if (facts.module !== "esm" && cjs) facts.module = "cjs";
  facts.calls = [...calls.values()];
  facts.uses = [...uses.values()];
  // Imports are referenced by index, so keep that valid while sorting by position.
  const order = facts.imports.map((_, i) => i).sort((a, b) => facts.imports[a].s - facts.imports[b].s || facts.imports[a].e - facts.imports[b].e);
  const moved = new Map(order.map((old, now) => [old, now]));
  facts.imports = order.map((i) => facts.imports[i]);
  for (const x of facts.exports) if (x.from !== undefined) x.from = moved.get(x.from);
  for (const k of ["symbols", "calls", "routes", "route_refs", "queries", "paths", "tests"]) facts[k].sort((a, b) => a.s - b.s || a.e - b.e || compare(JSON.stringify(a), JSON.stringify(b)));
  return facts;
}
