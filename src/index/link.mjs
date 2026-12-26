// Joins per-file facts into one graph. Pure: the result depends on facts and the path list only.
// An edge that cannot be resolved is kept in `unresolved` with a reason. It is never guessed.
import path from "node:path";
import { canonical, compare } from "../lib/canonical.mjs";

/** Fixed confidence per basis, so that a consumer can set a threshold. These are ranks, not measured probabilities. */
export const CONFIDENCE = Object.freeze({
  import_static: 1, import_dynamic: 0.95, import_probed: 0.9,
  call_local: 0.95, call_import: 0.95, call_member: 0.85, use_local: 0.9,
  route_table: 0.9, route_condition: 0.9, route_handler: 0.7, route_fetch: 0.9, route_literal: 0.6, route_prefix: 0.3,
  table_query: 0.95, table_partial_query: 0.8, table_many_schemas: 0.5,
  test_call: 0.9, test_import: 0.7, test_path: 0.5,
  path_command: 0.9, path_literal: 0.6, path_text: 0.6, path_comment: 0.5,
});

const EXTENSIONS = [".mjs", ".js", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts", ".json"];
const TS_FOR_JS = { ".js": [".ts", ".tsx"], ".mjs": [".mts"], ".cjs": [".cts"], ".jsx": [".tsx"] };
const own = (o, k) => (Object.prototype.hasOwnProperty.call(o, k) ? o[k] : undefined);

function resolveSpecifier(from, spec, present, excluded) {
  if (spec === null) return { reason: "computed-specifier" };
  if (!/^\.{1,2}(?:\/|$)/.test(spec)) return /^[a-z][\w+.-]*:(?!\/\/)|^[@\w]/i.test(spec) && !/^\//.test(spec) ? { external: spec } : { reason: "unsupported-specifier" };
  const base = path.posix.normalize(path.posix.join(path.posix.dirname(from), spec.replace(/[?#].*$/, "")));
  if (base.startsWith("../") || base === "..") return { reason: "outside-repository" };
  const ext = path.posix.extname(base);
  const list = [base, ...(TS_FOR_JS[ext] ?? []).map((e) => base.slice(0, -ext.length) + e), ...EXTENSIONS.map((e) => base + e), ...EXTENSIONS.map((e) => `${base}/index${e}`)];
  const hit = list.find((p) => present.has(p));
  if (hit) return { path: hit, probed: hit !== base };
  const out = list.find((p) => excluded.has(p));
  return { reason: out ? `excluded-${excluded.get(out)}` : "not-found" };
}

/** A path written in text, relative to the repository root or to the file that mentions it. */
function resolveMention(from, value, present) {
  const clean = value.replace(/^\.\//, "");
  if (!value.startsWith("../") && present.has(clean)) return clean;
  const rel = path.posix.normalize(path.posix.join(path.posix.dirname(from), value));
  return present.has(rel) ? rel : null;
}

const segments = (p) => p.replace(/\/+$/, "").split("/");
function routeMatches(route, ref) {
  if (route.match === "prefix") return `${ref}/`.startsWith(route.path) || ref.startsWith(route.path);
  const [a, b] = [segments(route.path), segments(ref)];
  return a.length === b.length && a.every((s, i) => s === b[i] || s === "{}" || b[i] === "{}");
}

export function link({ facts, excluded }) {
  const paths = Object.keys(facts).sort(compare);
  const present = new Set(paths);
  const edges = new Map();
  const unresolved = new Map();
  const put = (map, e) => { const { span, ...key } = e; const k = canonical(key); const old = map.get(k); if (!old) map.set(k, { ...e, count: 1 }); else { old.count++; if (span.start < old.span.start) old.span = span; } };
  const at = (p, symbol = null) => ({ path: p, symbol });
  // `source` is the file that holds the span. It differs from `from.path` when one file states a fact about another.
  const edge = (type, from, to, basis, span, source = from.path) => put(edges, { type, from, to, basis, confidence: CONFIDENCE[basis], source, span });
  const gap = (type, from, target, reason, span) => put(unresolved, { type, from, target, reason, span });

  // Imports
  const targets = new Map();
  for (const p of paths) {
    targets.set(p, facts[p].imports.map((i) => {
      const r = resolveSpecifier(p, i.specifier, present, excluded);
      if (r.reason) gap("imports", at(p), i.specifier, r.reason, i.span);
      return r;
    }));
  }

  // Exports, following re-exports. Two different star targets are ambiguous.
  const resolveExport = (p, name, seen = new Set()) => {
    const key = `${p}\0${name}`;
    if (seen.has(key)) return { reason: "export-cycle" };
    seen.add(key);
    const f = facts[p];
    const through = (index, imported) => {
      const t = targets.get(p)[index];
      if (!t.path) return { reason: t.external ? "external" : t.reason };
      return imported === "*" ? { path: t.path, symbol: null } : resolveExport(t.path, imported, seen);
    };
    const x = f.exports.find((e) => e.name === name);
    if (x) {
      if (x.from !== undefined) return through(x.from, x.imported);
      if (x.local) {
        for (const [i, imp] of f.imports.entries()) { const b = imp.bindings.find((y) => y.local === x.local); if (b) return through(i, b.imported); }
        const defs = f.symbols.filter((s) => s.name === x.local);
        if (defs.length > 1) return { reason: "duplicate-symbol" };
        return { path: p, symbol: defs.length ? x.local : null };
      }
      return { path: p, symbol: null };
    }
    if (name === "default" && (f.module === "cjs" || f.module === null)) return { path: p, symbol: null };
    const hits = new Map();
    if (name !== "default") for (const e of f.exports.filter((y) => y.name === "*")) { const r = through(e.from, name); if (r.path) hits.set(canonical(r), r); }
    if (hits.size === 1) return [...hits.values()][0];
    return { reason: hits.size ? "ambiguous-export" : f.module === "script" ? "not-a-module" : "no-such-export" };
  };

  const bindings = new Map();
  for (const p of paths) {
    const local = new Map();
    facts[p].imports.forEach((imp, i) => {
      const t = targets.get(p)[i];
      if (!t.path) { for (const b of imp.bindings) local.set(b.local, { external: t.external ?? null }); return; }
      const basis = t.probed ? "import_probed" : imp.kind === "dynamic" ? "import_dynamic" : "import_static";
      edge("imports", at(p), at(t.path), basis, imp.span);
      for (const b of imp.bindings) {
        const r = b.imported === "*" ? { path: t.path, symbol: null } : resolveExport(t.path, b.imported);
        if (r.path) { if (r.symbol) edge("imports", at(p), at(r.path, r.symbol), basis, imp.span); } else if (r.reason !== "external") gap("imports", at(p), `${t.path}#${b.imported}`, r.reason, imp.span);
        local.set(b.local, { ...r, module: t.path, namespace: b.imported === "*" });
      }
    });
    bindings.set(p, local);
  }

  // Calls. Returns the definition a name refers to in a file.
  const lookup = (p, callee) => {
    const [head, prop] = callee;
    const b = bindings.get(p).get(head);
    if (b) {
      if (b.external !== undefined) return { external: true };
      if (!prop) return b.symbol ? { path: b.path, symbol: b.symbol, basis: "call_import" } : { reason: b.reason ?? "export-is-not-a-symbol" };
      if (b.namespace) { const r = resolveExport(b.module, prop); return r.symbol ? { ...r, basis: "call_member" } : { reason: r.reason ?? "export-is-not-a-symbol" }; }
      return b.path && facts[b.path].symbols.some((s) => s.name === `${b.symbol}.${prop}`) ? { path: b.path, symbol: `${b.symbol}.${prop}`, basis: "call_member" } : { reason: "member-of-value" };
    }
    const name = prop ? `${head}.${prop}` : head;
    const defs = facts[p].symbols.filter((s) => s.name === name);
    if (defs.length > 1) return { reason: "duplicate-symbol" };
    if (defs.length === 1) return { path: p, symbol: name, basis: prop ? "call_member" : "call_local" };
    return { reason: prop ? "member-of-value" : "undeclared-name" };
  };
  for (const p of paths) for (const c of facts[p].calls) {
    const r = lookup(p, c.callee);
    if (r.path) edge("calls", at(p, c.from), at(r.path, r.symbol), r.basis, c.span);
    else if (r.reason && r.reason !== "member-of-value") gap("calls", at(p, c.from), c.callee.join("."), r.reason, c.span);
  }

  // Names that are read or passed instead of called. Only names of the same file: an imported name already has its import edge.
  for (const p of paths) for (const u of facts[p].uses) {
    const n = facts[p].symbols.filter((s) => s.name === u.name).length;
    if (n === 1) edge("uses", at(p, u.from), at(p, u.name), "use_local", u.span); else if (n) gap("uses", at(p, u.from), u.name, "duplicate-symbol", u.span);
  }

  // Tables. A migration directory is one schema. Fixtures never define product tables.
  const tables = new Map();
  for (const p of paths.filter((x) => facts[x].role === "migration")) {
    const dir = path.posix.dirname(p);
    for (const f of facts[p].schema) {
      if (f.op === "unreadable") { gap("migrates", at(p), null, "unreadable-statement", f.span); continue; }
      const key = `${dir}\0${f.table}`;
      const t = tables.get(key) ?? tables.set(key, { name: f.table, schema: dir, live: false, defined_by: [] }).get(key);
      if (f.op === "create" || f.op === "create-view") { t.live = true; t.defined_by.push(p); }
      if (f.op === "drop") t.live = false;
      if (f.op === "rename" && f.to) {
        const nk = `${dir}\0${f.to}`;
        const old = tables.get(nk);
        tables.set(nk, { name: f.to, schema: dir, live: t.live, defined_by: [...(old?.defined_by ?? []), ...t.defined_by, p] });
        t.live = false;
        edge("migrates", at(p), { table: f.to, schema: dir }, "table_query", f.span);
      }
      edge("migrates", at(p), { table: f.table, schema: dir }, "table_query", f.span);
    }
  }
  const byName = new Map();
  for (const t of tables.values()) if (t.defined_by.length) (byName.get(t.name) ?? byName.set(t.name, []).get(t.name)).push(t);
  for (const p of paths) for (const q of facts[p].queries) {
    const from = at(p, q.from);
    if (q.computed_table) gap("reads-table", from, null, "computed-table", q.span);
    for (const { mode, table } of q.tables) {
      const type = mode === "write" ? "writes-table" : "reads-table";
      const all = byName.get(table) ?? [];
      const live = all.filter((t) => t.live);
      if (!live.length) { gap(type, from, table, all.length ? "table-dropped" : "table-undefined", q.span); continue; }
      for (const t of live) edge(type, from, { table, schema: t.schema }, live.length > 1 ? "table_many_schemas" : q.partial ? "table_partial_query" : "table_query", q.span);
    }
  }

  // Routes
  const routes = new Map();
  const handled = new Set();
  for (const p of paths.filter((x) => facts[x].role === "source")) for (const r of facts[p].routes) {
    const route = { method: r.method, match: r.match, path: r.path };
    routes.set(canonical(route), route);
    const basis = r.basis === "table" ? "route_table" : "route_condition";
    edge("implements-route", at(p, r.from), { route }, basis, r.span);
    for (const h of r.handlers) {
      const d = lookup(p, [h]);
      if (d.path) edge("implements-route", at(d.path, d.symbol), { route }, basis === "route_table" ? "route_table" : "route_handler", r.span, p);
      else if (d.reason) gap("implements-route", at(p, r.from), h, d.reason, r.span);
    }
    if (r.handlers.length) handled.add(canonical(route));
  }
  const unique = [...routes.values()];
  for (const p of paths) for (const r of facts[p].route_refs) {
    const hits = unique.filter((d) => routeMatches(d, r.path));
    const strict = hits.filter((d) => d.match !== "prefix");
    const exact = strict.filter((d) => d.path === r.path);
    const from = at(p, r.from);
    if (strict.length) { for (const route of exact.length ? exact : strict) edge("references-route", from, { route }, r.in_fetch ? "route_fetch" : "route_literal", r.span); continue; }
    // Only a prefix matches. It is a real target when it has a handler and nothing more specific is declared under it.
    const longest = Math.max(0, ...hits.map((d) => d.path.length));
    const prefix = hits.filter((d) => d.path.length === longest);
    const target = prefix.filter((d) => handled.has(canonical(d)) && !unique.some((o) => o.path !== d.path && o.path.startsWith(d.path)));
    for (const route of prefix) edge("references-route", from, { route }, target.includes(route) ? (r.in_fetch ? "route_fetch" : "route_literal") : "route_prefix", r.span);
    if (!target.length) gap("references-route", from, r.path, !unique.length ? "no-routes-indexed" : prefix.length ? "only-a-broad-prefix" : "no-such-route", r.span);
  }

  // Path mentions, workflow commands and npm scripts
  const missing = (p, value) => {
    const hit = [value.replace(/^\.\//, ""), path.posix.normalize(path.posix.join(path.posix.dirname(p), value))].find((x) => excluded.has(x));
    return hit ? `excluded-${excluded.get(hit)}` : "no-such-file";
  };
  const scripts = new Map((facts["package.json"]?.scripts ?? []).map((s) => [s.name, s]));
  for (const p of paths) {
    const f = facts[p];
    for (const m of f.paths) {
      const target = resolveMention(p, m.value, present);
      // A command or a decision record that names a missing file is broken. Other prose, comments and strings name many things that are not files.
      if (!target && (m.basis === "command" || f.role === "decision")) gap(m.basis === "command" ? "runs" : "cites", at(p), m.value, missing(p, m.value), m.span);
      if (!target || target === p) continue;
      edge(m.basis === "command" ? "runs" : "cites", at(p), at(target), `path_${m.basis}`, m.span);
    }
    for (const r of f.npm_runs) {
      const s = scripts.get(r.script);
      if (!s) gap("runs", at(p), `npm run ${r.script}`, "no-such-script", r.span);
      else for (const v of s.paths) { const target = resolveMention("package.json", v, present); if (target) edge("runs", at(p), at(target), "path_command", r.span); else gap("runs", at(p), v, missing("package.json", v), r.span); }
    }
  }

  // Tested-by: derived from the edges above, reversed.
  const isTest = (p) => own(facts, p)?.role === "test";
  const covered = (p) => p && !["test", "test-support", "fixture"].includes(facts[p].role);
  for (const e of [...edges.values()]) {
    if (!isTest(e.from.path ?? "") || !covered(e.to.path)) continue;
    const basis = e.type === "calls" ? "test_call" : e.type === "imports" ? "test_import" : e.type === "cites" && e.basis === "path_literal" ? "test_path" : null;
    if (basis) edge("tested-by", e.to, at(e.from.path), basis, e.span, e.source);
  }

  const list = (map) => [...map.entries()].sort((a, b) => compare(a[0], b[0])).map(([, v]) => v);
  return {
    edges: list(edges), unresolved: list(unresolved), routes: list(routes),
    tables: [...tables.entries()].sort((a, b) => compare(a[0], b[0])).map(([, t]) => ({ ...t, defined_by: [...new Set(t.defined_by)] })),
  };
}
